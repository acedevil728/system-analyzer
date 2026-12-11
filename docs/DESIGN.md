# 시스템 탐색 Agent (sysexplorer) 설계문서

- 작성일: 2026-12-11
- 상태: v3 (승인됨, 구현 반영 — 구현 중 변경 사항은 §17)
- 구현 언어: Python 3.11+ / LangChain 1.6 · LangGraph 1.3 (향후 Spring AI 전환 고려)

---

## 1. 목적 (Why)

사내 시스템에 대한 질문(장애 원인, 데이터 처리 이력, 화면/기능 동작 방식 등)에 답하려면 지금은 사람이
**소스코드(GitHub) → DB 적재 이력(Oracle) → 시스템 로그(Splunk)** 를 오가며 직접 추적해야 한다.
sysexplorer는 이 추적을 LLM Agent가 대신 수행한다.

- LLM이 질문을 읽고 **어떤 근거가 필요한지 스스로 판단**하여 도구를 **필요한 만큼(N회)** 호출한다.
- 답변에는 근거(코드 위치·쿼리·로그 검색 조건)를 인용한다.
- 질문/답변/탐색 과정을 **지식 문서**로 남기고, 이후 질문에서 Agent가 재사용한다.

## 2. 목표 / 비목표 / 반목표

### 목표
1. 자연어 질문 → 도구 N회 호출 → 근거가 달린 한국어 답변.
2. 3종 데이터 소스 접근 도구: 소스코드 검색·읽기, 소스 내 SQL 실행(DB API 경유), Splunk 로그 검색.
3. 질문 이력의 구조화된 저장과 재사용 (Agent 중심, 사람·타 생성형 AI도 같은 포맷으로 추가 가능).
4. CLI + REST API 제공.
5. 여러 LLM(32K ~ 1M 컨텍스트) 중 선택하여 실행, 모델별 컨텍스트 예산 자동 조정.
6. 사내 반입 후 **설정·어댑터만 바꿔서** 실 연동 가능 (지금은 mock으로 검증).
7. Spring(Spring AI) 전환 시 서비스 계층을 그대로 옮길 수 있는 계층 구조.

### 비목표
- 소스 수정·배포·DB 변경 등 **쓰기 작업** (읽기 전용 탐색만).
- 임의 SQL 작성/실행 (소스에 존재하는 쿼리만 실행).
- 벡터 DB/임베딩 기반 검색 (1차 범위 아님. 필요 시 KnowledgeStore·CodeSearch 구현체 교체로 확장).
- 웹 채팅 UI.

### 반목표 (기술적으로 동작해도 실패로 간주)
- **강제된 탐색 순서** (예: 항상 코드→DB→로그). 도구 선택·순서·횟수는 LLM이 결정해야 한다.
- 근거 없이 그럴듯하게 지어낸 답변. 근거를 못 찾으면 "확인 못함"과 시도한 범위를 밝힌다.
- LLM이 설정된 범위 밖의 Splunk index/host/source를 조회하는 것.
- 도구 결과가 모델 컨텍스트를 초과해 실행이 깨지는 것.

## 3. 제약 사항

| 항목 | 내용 |
|---|---|
| 소스 | GitHub(사내). UI: C# WPF, C#+ASP.NET / 백엔드: Java·C# (사내 프레임워크, Spring 혼재) / 차기: Vue.js + Spring Boot. master 갱신 월 2회 미만 |
| 소스 접근 | 로컬 clone + 검색 (사용자 결정) |
| DB | Oracle 11g, 19c. 직접 접속 불가. **소스 내 쿼리만** API로 호출 가능. 쿼리는 **코드 내 SQL 문자열** 형태. DB API가 SELECT만 허용하도록 통제 중. **API 규격 미정** |
| 로그 | Splunk. index/host/source를 **시스템별 다중 매핑**으로 환경변수 제공 |
| LLM | OpenAI 호환 API(function calling). 여러 모델, 32K ~ 1M 컨텍스트 |
| 패키지 | 사내 PyPI 미러 사용 가능 |
| 시스템 매핑 | 설정 파일(`systems.yaml`)로 명시 (사용자 결정) |
| 검증 | 개발 환경에서는 사내 데이터 접근 불가 → mock/fixture로 검증, 실제 실행은 사내에서 |

## 4. 구현 방식 검토 (Approaches)

| 안 | 내용 | 장점 | 단점 |
|---|---|---|---|
| A | 직접 구현한 tool-calling 루프 | 의존성 최소, Spring AI 1:1 매핑 쉬움 | 압축·재시도 등 직접 구현 |
| **B (선택)** | **LangChain/LangGraph** (`create_agent` + middleware) | 요약·호출한도·재시도·체크포인트 등 기성 기능, 빠른 구현 | 의존성 무거움, 전환 시 Agent 배선부 재작성 |
| C | 상위 Agent + 영역별 하위 Agent | 소형 모델에서 컨텍스트 절약 | 호출 수·지연 증가, 사실상 흐름 고정에 가까움 |

**사용자 선택: B.**
B의 단점(Spring 전환)을 줄이기 위해 **LangChain 의존은 `agent/` 패키지에만 가두고**, 실제 기능은 프레임워크 독립
`services/` 계층에 둔다 (§12 전환 가이드).

## 5. 전체 구조

```
사용자 ─┬─ CLI (sysexplorer ask / chat / sync)
        └─ REST API (FastAPI: POST /v1/ask, ...)
                 │
           AgentRunner ── KnowledgeRecorder(실행 종료 후 이력 저장)
                 │
        LangGraph Agent (create_agent)
          ├─ LLM: ChatOpenAI(base_url=사내 게이트웨이, 프로필별)
          ├─ Middleware: 호출한도 → 결과 예산 절단 → 요약 → 재시도 → 감사 로그
          ├─ Checkpointer: SQLite (세션 = thread_id, 후속 질문 지원)
          └─ Tools (LLM이 자유롭게 선택)
               ├─ list_systems
               ├─ search_code / find_symbol / read_file
               ├─ find_sql / run_sql
               ├─ search_logs
               ├─ find_tables / find_usages / find_log_origin
               └─ search_knowledge / save_knowledge_note
                 │
        services/ (프레임워크 독립, Spring 전환 대상)
          ├─ code:  RepoManager, CodeSearcher, SymbolIndexer, SqlExtractor, CodeIndexStore(SQLite)
          ├─ db:    DbQueryClient(Protocol) ← HttpDbQueryClient | MockDbQueryClient
          ├─ logs:  SplunkRouteRegistry, SplunkClient(Protocol) ← HttpSplunkClient | MockSplunkClient
          └─ knowledge: KnowledgeStore (Markdown + YAML front matter)
```

### 디렉터리

```
some-agent/
├─ pyproject.toml
├─ config/
│  ├─ settings.yaml          # LLM 프로필, 한도, 경로, 어댑터 선택
│  ├─ systems.yaml           # 시스템 ↔ repo ↔ Splunk 라우트 ↔ DB 데이터소스
│  └─ .env.example           # 비밀값·Splunk 라우트 환경변수 예시
├─ src/sysexplorer/
│  ├─ config.py              # 설정 로드/검증 (pydantic)
│  ├─ domain/models.py       # 순수 데이터 모델 (dataclass/pydantic)
│  ├─ services/
│  │  ├─ code/  repo_manager.py, code_search.py, symbol_indexer.py, sql_extractor.py, index_store.py, text_io.py
│  │  ├─ db/    client.py (Protocol, Http, Mock)
│  │  ├─ logs/  routes.py, splunk_client.py (Protocol, Http, Mock), spl_guard.py
│  │  └─ knowledge/ store.py, search.py
│  ├─ agent/
│  │  ├─ llm.py              # 프로필 → ChatOpenAI, 컨텍스트 예산 계산
│  │  ├─ tools.py            # LangChain @tool 래퍼 (얇은 계층)
│  │  ├─ middleware.py       # 결과 예산 절단, 최종답변 강제, 감사 로그
│  │  ├─ prompts.py
│  │  ├─ builder.py          # create_agent 배선
│  │  └─ runner.py           # 질문 실행 → 결과·트레이스 → 지식 저장
│  ├─ app.py                 # 의존성 조립 (Composition Root)
│  └─ interfaces/ cli.py, api.py
├─ tests/  (fixtures: 가짜 repo 5종, mock Splunk/DB 데이터, 스크립트형 가짜 LLM)
└─ docs/   DESIGN.md, MODULE_DIAGRAM.md, KNOWLEDGE_FORMAT.md, DEPLOY_GUIDE.md
```

## 6. 설정

### 6.1 `systems.yaml` (사람이 관리)

```yaml
systems:
  - name: order                       # LLM이 참조하는 시스템 키
    description: 주문 접수/출고 처리 시스템
    db_datasource: ORDER_19C          # DB API에 전달할 데이터소스 이름
    db_version: "19c"                 # 11g | 19c (LLM에 SQL 방언 힌트로 제공)
    log_routes: [ORDER_API_PRD, ORDER_BATCH_PRD]   # Splunk 라우트 이름 (환경변수 참조)
    repos:
      - name: order-wpf
        url: https://github.company.com/order/order-wpf.git
        branch: master
        stack: csharp-wpf             # csharp-wpf | csharp-aspnet | csharp-backend | java-inhouse | java-spring | vue | springboot
        role: ui                      # ui | backend | batch | next-ui | next-backend
      - name: order-api
        url: https://github.company.com/order/order-api.git
        branch: master
        stack: java-inhouse
        role: backend
```

### 6.2 Splunk 라우트 환경변수 (시스템별 다중 매핑)

```
SPLUNK_BASE_URL=https://splunk.company.com:8089
SPLUNK_TOKEN=...                       # Bearer 토큰 (또는 SPLUNK_USERNAME/SPLUNK_PASSWORD)
SPLUNK_VERIFY_SSL=true | false | /path/to/ca.pem

SPLUNK_ROUTE_ORDER_API_PRD_INDEX=order_prd
SPLUNK_ROUTE_ORDER_API_PRD_HOST=ordapi0*           # 와일드카드 허용, 쉼표로 여러 개
SPLUNK_ROUTE_ORDER_API_PRD_SOURCE=/app/logs/order-api.log
SPLUNK_ROUTE_ORDER_API_PRD_SOURCETYPE=log4j        # 선택
SPLUNK_ROUTE_ORDER_API_PRD_DESC=주문 API 운영 로그  # 선택, LLM에 노출
```

`SplunkRouteRegistry`는 `SPLUNK_ROUTE_<NAME>_<FIELD>` 패턴을 스캔해 라우트를 구성한다. 사내 환경변수 이름이 다르면
`settings.yaml`의 `splunk.route_env_pattern`만 바꾼다.

### 6.3 `settings.yaml`

```yaml
llm:
  default_profile: mid
  profiles:
    small: { model: qwen2.5-14b-instruct, base_url_env: LLM_BASE_URL, api_key_env: LLM_API_KEY, context_window: 32768,  max_output_tokens: 4096 }
    mid:   { model: gpt-4o,              base_url_env: LLM_BASE_URL, api_key_env: LLM_API_KEY, context_window: 131072, max_output_tokens: 8192 }
    large: { model: gemini-1m,           base_url_env: LLM_BASE_URL, api_key_env: LLM_API_KEY, context_window: 1000000, max_output_tokens: 16384 }
  summarizer_profile: null            # null이면 실행 중인 프로필로 요약
agent:
  max_model_calls: 30                 # 질문당 LLM 호출 상한 (= 최대 탐색 스텝)
  tool_result_budget_ratio: 0.08      # 도구 결과 1건이 차지할 수 있는 컨텍스트 비율
  tool_result_min_chars: 2000
  tool_result_max_chars: 60000
  summarize_trigger_ratio: 0.70       # 누적 토큰이 컨텍스트의 70% 넘으면 오래된 대화 요약
paths:
  repos_dir: ./data/repos
  index_db: ./data/index.db
  knowledge_dir: ./data/knowledge
  checkpoint_db: ./data/checkpoints.db
adapters:
  db: mock                            # mock | http
  splunk: mock                        # mock | relay | native
storage:                              # 1대 서버는 기본값, 다중 서버 확장 시 교체 (§11.1)
  index: sqlite                       # sqlite | (확장) shared-db
  checkpoint: sqlite                  # sqlite | (확장) postgres
  knowledge: filesystem               # filesystem (공유 NAS 경로 지정 가능)
masking:
  rules_file: ./config/MASKING_RULES.md
db_api:                               # 규격 미정 → 템플릿으로 맞춤 (§8.5)
  url: ${DB_API_URL}
  ...
```

## 7. Agent 동작

### 7.1 실행 루프 (LangGraph `create_agent`)

1. `AgentRunner.ask(question, profile, session_id)` 호출.
2. 시스템 프롬프트에 **시스템 카탈로그 요약**(시스템명·설명·스택·라우트명)과 **현재 시각(KST)**, 답변 규칙을 넣는다.
3. 그래프: `model → (tool_calls 있으면) tools → model → … → 최종 답변`. 순서·횟수는 LLM이 결정.
4. 종료 후 `KnowledgeRecorder`가 질문/답변/근거/도구 호출 트레이스를 지식 문서로 저장.

강제 흐름은 없다. 다만 프롬프트에 **권장 행동**만 둔다:
- 과거 유사 질문이 있을 수 있으면 `search_knowledge`를 먼저 고려 (강제 아님).
- 근거 없는 추측 금지, 인용 형식 준수, 시간 범위가 불명확하면 가정을 명시.

### 7.2 미들웨어 (적용 순서)

| 미들웨어 | 역할 | 구현 |
|---|---|---|
| `ToolBudgetMiddleware` | 도구 결과를 모델 컨텍스트 예산에 맞춰 절단 + "잘렸음, 범위를 좁혀 재조회하라" 안내 부착 | 자체 (`wrap_tool_call`) |
| `FinalAnswerGuardMiddleware` | 모델 호출이 `max_model_calls-1`에 도달하면 도구 목록을 비우고 "지금까지 근거로 답하라" 지시 → 한도 도달 시에도 반드시 답변 생성 | 자체 (`wrap_model_call`) |
| `SummarizationMiddleware` | 누적 토큰이 `context_window × 0.7` 초과 시 오래된 메시지 요약 | 기성 |
| `ModelCallLimitMiddleware` | 안전망 (run_limit = max_model_calls + 1) | 기성 |
| `ToolRetryMiddleware` / `ModelRetryMiddleware` | 일시 오류 재시도 (네트워크) | 기성 |
| `AuditTraceMiddleware` | 도구 호출명·인자·소요시간·결과 크기를 트레이스로 기록 (지식 문서·API 응답에 포함) | 자체 |

도구 결과 예산: `chars = clamp(context_window × chars_per_token(기본 3.0) × ratio, min, max)`
→ 32K 모델: 약 7.8K자, 128K: 약 31K자, 1M: 60K자(상한). (한글·코드 혼합이라 토큰당 3자로 보수적 환산)

### 7.3 세션

- `session_id` = LangGraph `thread_id`. SQLite 체크포인터에 저장 → 후속 질문("그럼 그 쿼리 결과는?") 가능.
- 세션 없이 호출하면 새 세션 생성.

## 8. 도구 명세 (LLM 노출)

모든 도구는 **문자열(LLM이 읽기 좋은 텍스트)** 을 반환하고, 오류도 예외 대신 `ERROR: ...` 텍스트로 반환하여
LLM이 스스로 경로를 수정하게 한다.

| 도구 | 인자 | 반환 | 비고 |
|---|---|---|---|
| `list_systems` | – | 시스템별 설명·repo(스택/역할)·Splunk 라우트(설명)·DB 데이터소스/버전·인덱스 기준 커밋 | |
| `search_code` | `pattern`, `system?`, `repo?`, `path_glob?`, `regex=false`, `max_results=30` | `repo:path:line: 내용` 목록 | ripgrep 있으면 사용, 없으면 Python 스캔 |
| `find_symbol` | `name`, `kind?`(class/method/…), `system?`, `repo?` | 정의 위치·시그니처·소속 클래스 | 정규식 기반 심볼 인덱스 |
| `read_file` | `repo`, `path`, `start_line=1`, `end_line?` | 줄 번호 포함 원문 (최대 400줄/회) | 인코딩 자동 판별 (UTF-8 → CP949) |
| `find_sql` | `keyword`, `system?`, `repo?`, `max_results=20` | query_id, 위치, 소속 메서드, 바인드 변수, 동적 여부, SQL 원문 | 테이블명·컬럼명·메서드명으로 검색 |
| `run_sql` | `query_id`, `fragments[]?`, `params{}`, `max_rows=100` | 실행된 SQL, 컬럼·행(표 형식), 잘림 여부 | 소스 리터럴 조각의 조합만 실행 가능 (§8.2) |
| `search_logs` | `route`, `terms`, `earliest`, `latest`, `filter_spl?`, `max_events=50` | 이벤트(시간·host·source·원문) 또는 통계 결과 | index/host/source는 라우트에서 강제 주입 |
| `find_tables` | `keyword`, `system?` | 소스 SQL에 등장하는 테이블명, 사용 쿼리 수(SELECT/DML 구분) | 예: `HIST` → 이력 테이블 후보 |
| `find_usages` | `name`, `system?`, `repo?`, `max_results=30` | 메서드/클래스/API 경로의 호출·참조 위치 (정의 제외) | 테이블→쿼리→메서드→API→화면 역추적용 |
| `find_log_origin` | `log_text`, `system?` | 로그 문장의 고정 문구로 찾은 로그 출력 위치(로거 호출), 소속 메서드 | 날짜·숫자·ID 등 가변부 자동 제거 |
| `search_knowledge` | `query`, `system?`, `max_results=5` | 과거 Q&A/사실 노트 요약 + 근거 최신성 경고 | |
| `save_knowledge_note` | `title`, `content`, `systems[]`, `tags[]`, `evidence[]` | 저장된 id | 재사용 가치 있는 사실 저장 (예: 상태코드 의미) |

### 8.1 소스코드 (RepoManager / CodeSearcher / SymbolIndexer)

- **동기화**: `sysexplorer sync` → repo별 `git clone --depth 1 -b master` 또는 `git fetch && reset --hard origin/master`.
  HEAD 커밋이 바뀐 repo만 재인덱싱. master 갱신 빈도가 낮으므로 **주 1회 스케줄 + 수동 실행**을 권장.
- **인코딩**: 레거시 C# 소스의 CP949(EUC-KR) 가능성 → `text_io.read_text()`가 UTF-8(BOM 포함) 실패 시 CP949로 재시도.
- **심볼 인덱스** (SQLite `symbols` 테이블): 언어별 정규식으로 클래스/인터페이스/메서드/프로퍼티 정의, 시작·끝 줄을 추출.
  - C#: `.cs`, `.xaml`(x:Class, 이벤트 핸들러/Command 바인딩), `.aspx/.ascx`(CodeBehind)
  - Java: 클래스/메서드, Spring 애노테이션(`@RestController`, `@RequestMapping`/`@GetMapping`…, `@Service`)
  - Vue/TS/JS: `.vue` SFC의 `methods`/`setup` 함수, API 호출 URL(`axios.get('/api/...')`)
  - **화면(screen) 심볼**: XAML `Window/UserControl/Page`(x:Class, Title), `.aspx/.ascx` 페이지(Title, CodeBehind),
    `.vue` 파일(컴포넌트명, 라우터 path가 있으면 함께). "~ 화면" 질문의 진입점.
  - 메서드 끝 줄은 중괄호 균형으로 추정 (정확한 파서가 아니므로 "추정" 명시).
- **로그 출처 찾기** (`find_log_origin`): 로그 원문에서 타임스탬프·레벨·스레드·숫자·UUID·따옴표 값 등을 제거하고 남은
  고정 문구 조각(4자 이상) 중 긴 순서로 코드를 검색, 로거 호출(`log.`, `logger.`, `_log.`, `Log.Write`, `Trace`, `Console.Write` 등)이
  있는 줄을 우선 정렬. 예외 메시지(`throw new ...("...")`)도 대상.

### 8.0 대표 질문과 도구 사용 예 (사용자 제공, 강제 흐름 아님 — 프롬프트 예시로만 제공)

| 질문 유형 | LLM이 주로 쓸 도구 |
|---|---|
| "~한 로그를 확인했는데 어떤 부분을 확인해봐야 해?" | `find_log_origin` → `read_file` → (필요 시) `search_logs`로 전후 로그, `find_sql`/`run_sql`로 데이터 확인 |
| "A 테이블이 연관 있는 모든 기능 찾아줘" | `find_sql(A)` → `find_usages`(메서드) 반복 → API 경로 → 화면 |
| "B 기능에 대해 설명해줘" | `search_knowledge` → `find_symbol`/`search_code` → `read_file` |
| "~ 화면에 X 데이터가 안 나오는 이유가 뭐야?" | `find_symbol(kind=screen)` → 바인딩/API 호출 → 서버 메서드 → `find_sql` → `run_sql`(조건 재현) → `search_logs` |
| "C 기능의 이력을 볼 수 있는 화면이 있어? 없으면 확인해주고, 안 되면 테이블명과 쿼리를 알려줘" | `find_tables(HIST/LOG/이력)` → `find_sql` → `find_usages` → 화면 존재 여부 → `run_sql` → 실패 시 테이블명·SQL 원문 제시 |
- **화면 → API → 쿼리 추적**은 별도 고정 흐름이 아니라 LLM이 `search_code`/`find_symbol`/`find_sql`을 조합해 수행.

### 8.2 SQL 추출 (SqlExtractor)

코드 내 SQL 문자열을 정적 추출하여 `sql_catalog` 테이블에 저장한다.

- 대상 리터럴: C# 일반/verbatim(`@"..."`)/raw(`"""..."""`)/보간(`$"..."`), Java 일반/text block(`"""`).
- 같은 문장 안에서 `+` 로 이어지는 리터럴, `+=` 누적, 연속된 `StringBuilder.Append("...")`/`sb.append("...")` 리터럴을 결합.
- SQL 판별: 결합 문자열이 `SELECT|WITH|INSERT|UPDATE|DELETE|MERGE`로 시작하거나 `SELECT … FROM` 패턴을 포함.
  - DML(INSERT/UPDATE/DELETE/MERGE)은 **테이블 연관 기능 파악용으로만 인덱싱**하고 `executable=false` (DB API는 SELECT만 허용).
- 테이블 추출: `FROM/JOIN/INTO/UPDATE/MERGE INTO` 뒤 식별자(스키마 접두어 포함)를 `sql_tables`(query_id, table, op)로 저장 → `find_tables`, `find_sql(keyword=테이블명)`.
- 바인드 변수: `:name`(Oracle), `@name`, `?`(위치) 추출.
- 소속 메서드: 심볼 인덱스의 줄 범위로 매핑.
- `query_id` = `{repo}:{path}:{line}` + SQL 정규화 해시(8자). 커밋이 바뀌어도 SQL이 같으면 해시 동일.

#### 동적 SQL: **분기 조합만 허용** (사용자 결정)

한 메서드 안에서 같은 SQL 변수(`sql`, `sb` 등)에 조건부로 이어 붙는 경우를 **조각(fragment) 목록**으로 저장한다.

```csharp
var sql = "SELECT ORDER_NO, STATUS FROM TB_ORDER WHERE 1=1 ";   // base (항상)
if (!string.IsNullOrEmpty(status)) sql += " AND STATUS = :status ";   // f1 (조건: !IsNullOrEmpty(status))
if (from != null) sql += " AND ORDER_DT >= :fromDt ";                 // f2 (조건: from != null)
sql += " ORDER BY ORDER_DT DESC";                                    // tail (항상)
```

- 조각 종류: `base`/`always`(무조건), `conditional`(감싼 `if` 조건 원문 기록), `unsafe`(리터럴이 아닌 변수 값 연결,
  예: `" AND STATUS='" + status + "'"`).
- `run_sql(query_id, fragments=[f1, f2], params={...})` → **소스에 있는 리터럴만 원래 순서대로 조합**. 새 SQL 텍스트를 만들지 않는다.
- `unsafe` 조각은 선택 불가 (값이 SQL에 직접 들어가므로). 해당 조각 없이도 실행 가능한 조합만 허용.
  `unsafe` 조각이 `always` 위치에 있으면 쿼리 자체가 실행 불가로 표시되며, LLM은 코드 설명 근거로만 사용.
- 분기 추적은 정규식/중괄호 기반 휴리스틱(같은 메서드 내, 같은 변수명). 추적 실패 시 전체 리터럴을 연결한 단일 조각 +
  `dynamic_uncertain=true`로 표시하고 LLM에 주의 문구 제공.

### 8.3 DB 조회 (DbQueryClient) — **규격 미정 대응**

```python
class DbQueryClient(Protocol):
    def execute(self, req: DbQueryRequest) -> DbQueryResult: ...

DbQueryRequest:  datasource, query_id, fragment_ids, sql_text(조합 완료), params: dict, max_rows
DbQueryResult:   columns: list[str], rows: list[list], truncated: bool, elapsed_ms, error: str|None
```

- 요청에 **`query_id`와 `sql_text`를 모두** 담는다 → API가 서버 등록 ID 방식이든 SQL 원문 방식이든 템플릿에서 골라 쓸 수 있다.
- 행 수 제한은 SQL을 수정(ROWNUM 감싸기)하지 않고, API가 지원하면 템플릿으로 전달, 아니면 응답을 Agent에서 `max_rows`로 절단.
- 파라미터 값은 문자열로 전달(날짜는 `YYYY-MM-DD` 또는 `YYYY-MM-DD HH24:MI:SS`). 형 변환이 필요하면 템플릿의 `param_format`으로 지정.

- `MockDbQueryClient`: fixture JSON(쿼리 해시 → 결과)로 응답. 개발·테스트용.
- `HttpDbQueryClient`: `settings.yaml`의 **요청/응답 매핑 템플릿**으로 동작 → API 규격이 확정되면 코드 수정 없이 설정으로 맞춤.
  ```yaml
  db_api:
    url: ${DB_API_URL}/query
    method: POST
    headers: { Authorization: "Bearer ${DB_API_TOKEN}" }
    body:  { datasource: "{datasource}", sqlId: "{query_id}", sql: "{sql_text}", params: "{params}", maxRows: "{max_rows}" }
    response: { columns: "$.data.columns", rows: "$.data.rows", error: "$.error.message" }
  ```
  템플릿으로 감당이 안 되는 규격이면 `DbQueryClient`를 구현한 클래스를 추가하고 `adapters.db`에 이름을 등록.
- SELECT 통제는 DB API가 담당(사용자 확인). Agent는 `max_rows` 상한과 결과 크기 예산만 적용.
- 실행 전 `run_sql`은 바인드 변수 누락을 검사하고 누락 시 실행하지 않고 필요한 변수 목록을 반환.

### 8.4 Splunk 로그 (SplunkRouteRegistry / SplunkClient / SplGuard)

- 실행 SPL 구성: `search index=<route.index> (host=<h1> OR host=<h2>) source=<route.source> [sourcetype=..] <terms> | <filter_spl> | head <max_events>`
  - index/host/source는 **라우트 값으로 강제**. LLM이 `terms`/`filter_spl`에 `index=`, `host=`, `source=`를 넣으면 거부.
  - `filter_spl` 허용 명령 화이트리스트: `search, where, eval, rex, stats, timechart, table, fields, sort, dedup, head, tail, rename, top, rare, transaction`.
    `delete, collect, outputlookup, sendemail, script, map, rest` 등은 거부. 서브서치(`[...]`)도 거부.
- 호출 방식 (사용자 답변: 토큰 기반, Splunk 기본 REST 직접 호출인지 사내 중계 API인지 불분명 → **둘 다 구현**, 설정으로 선택):
  - `RelaySplunkClient` (**기본값**, `adapters.splunk: relay`): 사내 중계 API를 토큰으로 호출. DB API와 같은 **요청/응답 매핑 템플릿**
    (`splunk_api.url/method/headers/body/response`)으로 규격을 맞춘다. 본문에 `spl`, `earliest`, `latest`, `max_events`, 라우트 필드를 넣을 수 있다.
  - `NativeSplunkClient` (`adapters.splunk: native`): Splunk 기본 REST `POST /services/search/v2/jobs/export`
    (output_mode=json, `Authorization: Bearer <token>`)로 결과를 `max_events`까지 수집.
  - 두 구현 모두 SPL은 아래 `SplGuard`를 통과한 문자열만 사용.
- 시간: `earliest`/`latest`는 Splunk 상대시간(`-1h`, `-24h@h`) 또는 ISO8601 허용. 기본 `-24h`~`now`, 최대 범위 `splunk.max_range_days`(기본 7일).
- `MockSplunkClient`: fixture JSONL 이벤트를 라우트·시간·키워드로 필터 (개발·테스트용).

### 8.5 지식 저장소 (KnowledgeStore)

- 위치: `data/knowledge/YYYY/MM/<id>.md` — Markdown 본문 + YAML front matter. 상세 포맷은 `docs/KNOWLEDGE_FORMAT.md`.
- 종류: `qa`(질문 1건 실행 결과, 자동 저장), `note`(Agent/사람이 저장한 재사용 사실).
- 사람·다른 생성형 AI는 포맷 명세에 맞춰 파일을 추가하면 됨 (`sysexplorer knowledge validate`로 검증).
- 검색: front matter(제목·질문·태그·시스템) + 본문에 대한 BM25 (한글은 문자 2-gram 토큰화). 별도 인덱스 없이 시작 시 메모리 로드,
  파일 변경 시각 기준 재로드.
- **최신성 경고**: 근거(evidence)에 기록된 코드 커밋과 현재 인덱스 커밋이 다르면 검색 결과에 `⚠ 근거 코드가 변경됨(재검증 필요)` 표기.

## 9. 답변 형식

```
## 답변
<결론 2~5문장>

## 근거
- [code] order-api:src/main/java/.../OrderService.java:142 — 상태 30 전이 조건
- [sql] order-api:.../OrderDao.java:88#a1b2c3d4 (params: ORDER_NO=...) — 3건 조회
- [log] ORDER_API_PRD, 2026-12-10 09:00~10:00, "ORA-00001" — 12건

## 확인하지 못한 것 / 가정
- ...
```

REST 응답에는 위 Markdown과 함께 구조화된 `evidence[]`, `tool_trace[]`, `knowledge_id`, `usage`를 포함한다.

## 10. 인터페이스

### CLI
```
sysexplorer sync [--system order] [--repo order-api]        # clone/pull + 인덱싱
sysexplorer ask "질문" [--profile small|mid|large] [--session ID] [--show-trace]
sysexplorer chat [--profile mid]                             # 대화형
sysexplorer knowledge validate | list | show <id>
sysexplorer routes                                           # 인식된 Splunk 라우트 확인
sysexplorer systems                                          # 시스템·repo·인덱스 상태
sysexplorer doctor [--profile p] [--db-query-id ID]          # LLM(도구 호출 지원)·Splunk·DB API·인덱스 연결 점검
sysexplorer serve [--host 0.0.0.0 --port 8080]
```

### REST (FastAPI, OpenAPI 자동 생성 → Spring 전환 시 계약 기준)
| Method | Path | 설명 |
|---|---|---|
| POST | `/v1/ask` | `{question, profile?, session_id?}` → `{answer, evidence[], tool_trace[], knowledge_id, session_id, usage}` |
| GET | `/v1/sessions/{id}` | 세션 메시지 이력 |
| GET | `/v1/knowledge?query=` | 지식 검색 |
| GET | `/v1/knowledge/{id}` | 지식 문서 |
| POST | `/v1/admin/sync` | 저장소 동기화·재인덱싱 (비동기 시작) |
| GET | `/v1/health` | LLM/Splunk/DB API 연결 상태 |

인증: 1차는 사내망 전제로 정적 API 키 헤더(`X-API-Key`, 설정 시에만 활성). SSO 연동은 범위 밖.

## 11. 보안·운영

- 비밀값(LLM 키, Splunk 토큰, DB API 토큰)은 환경변수만. 설정 파일·지식 문서·로그에 기록하지 않음.
- **데이터 정책 (사용자 결정)**: DB 결과·로그 원문은 LLM 전송과 지식 문서 저장 모두 허용. **단, 마스킹 대상은 Markdown 파일로 관리**한다.
  - `config/MASKING_RULES.md`의 표(`| 이름 | 정규식 | 치환 | 사용 여부 |`)를 `MaskingRules`가 파싱.
    사람이 문서처럼 편집하고, 다른 생성형 AI에 표 형식을 지켜 추가하도록 요청할 수 있다.
  - 적용 위치: 도구 결과가 LLM에 전달되기 전(`ToolBudgetMiddleware`), 지식 문서 저장 직전, 감사 로그 기록 직전.
  - 파일 변경 시 재로드(수정 시각 비교). 정규식 오류 행은 건너뛰고 경고 로그.
- 감사 로그: 질문자(API 키 이름 또는 OS 사용자), 질문, 도구 호출 트레이스를 `data/audit/*.jsonl`에 저장.
- Splunk 조회 시간 범위 상한, DB `max_rows` 상한, 도구 결과 크기 상한으로 비용·부하 제한.

### 11.1 배포·확장 (사용자 결정: 1대 서버로 구현, 다중 서버 확장 고려)

- 1차: 공용 서버 1대. clone·인덱스·지식·세션을 로컬 디스크(SQLite/파일)에 둔다. 여러 사용자가 REST/CLI로 공유.
- 확장 대비 원칙:
  - 저장소는 모두 인터페이스 뒤에 둔다: `CodeIndexStore`, `KnowledgeStore`, 체크포인터, `AuditSink`. 구현 교체로 공유 DB/NAS 이전.
  - **API 서버는 무상태**: 요청 처리에 필요한 상태는 위 저장소에서만 읽는다 (프로세스 메모리 캐시는 재구성 가능한 것만).
  - **sync는 별도 작업**: `sysexplorer sync`를 스케줄러(cron/작업 스케줄러)로 1곳에서 실행, 파일 잠금으로 중복 실행 방지.
    다중 서버 시 sync 서버 1대가 인덱스를 만들고 나머지는 공유 경로(읽기 전용)를 사용.
  - 지식 문서는 파일 단위(append 위주)라 NAS 공유로 확장 가능. id는 UUID 기반으로 충돌 없음.

## 12. Spring 전환 가이드

| Python | Spring (Spring AI) |
|---|---|
| `services/*` (프레임워크 독립) | `@Service` 클래스로 1:1 이식 (로직 동일) |
| `domain/models.py` (pydantic) | Java `record` |
| `agent/tools.py` (`@tool`) | `@Tool` 메서드 (Spring AI ToolCallback) |
| `agent/llm.py` ChatOpenAI | `OpenAiChatModel` (base-url 설정) |
| `create_agent` 루프 | `ChatClient` + 내장 tool calling 루프 |
| 미들웨어 | `Advisor` (예산 절단·감사·한도) |
| SQLite 체크포인터 | `ChatMemory` + JDBC 저장소 |
| `KnowledgeStore` 파일 포맷 | 동일 포맷 재사용 (파일 그대로 이관) |
| FastAPI 계약 | 동일 경로/스키마로 `@RestController` 구현 |

규칙: `services/`는 `langchain*`/`langgraph`/`fastapi`를 import하지 않는다 (테스트로 강제).

## 13. 테스트 전략 (사내 데이터 없이)

- **Fixture repo 5종**: C# WPF(XAML+코드비하인드), ASP.NET(WebForms), Java 사내 프레임워크 스타일, Spring Boot, Vue — 실제 패턴의 SQL 문자열(연결, verbatim, StringBuilder, text block, CP949 파일) 포함.
- **단위 테스트**: SQL 추출, 심볼 인덱스, 코드 검색, SPL 가드, 라우트 레지스트리, 지식 저장/검색, 예산 절단.
- **Agent 통합 테스트**: 스크립트형 가짜 LLM(도구 호출 시퀀스를 미리 정의)으로 루프·미들웨어·지식 저장 검증
  (예: 도구 한도 도달 시 최종 답변 강제, 잘림 안내, 세션 후속 질문).
- **아키텍처 테스트**: `services/`의 프레임워크 import 금지.
- **사내 검증 체크리스트**: `docs/DEPLOY_GUIDE.md` (연결 점검 → sync → 샘플 질문 → 로그 확인).

## 14. 사용자 결정 사항 요약

| 항목 | 결정 |
|---|---|
| 구현 언어 | Python (Spring 전환 고려) |
| 구현 방식 | LangChain/LangGraph |
| LLM | OpenAI 호환 API, 다중 모델(32K~1M) |
| 소스 접근 | 로컬 clone + 검색 |
| DB API | 미정 → 인터페이스+mock+설정 템플릿 |
| 쿼리 형태 | 코드 내 SQL 문자열 |
| SQL 통제 | DB API에서 SELECT만 허용 |
| 동적 SQL | 소스 리터럴 분기 조각의 조합만 허용 |
| Splunk | 시스템별 다중 매핑 (환경변수), 토큰 인증, 중계 API(기본)/기본 REST 둘 다 지원 |
| 사용 방식 | CLI + REST API |
| 이력 문서 | Agent 중심, 사람/타 AI는 포맷 맞춰 추가 |
| 시스템 매핑 | `systems.yaml` |
| 패키지 | 사내 PyPI 미러 |
| 배포 | 공용 서버 1대, 다중 서버 확장 고려한 저장소 추상화 |
| 데이터 정책 | 원문 LLM 전송·문서 저장 허용, 마스킹 규칙은 Markdown 파일로 관리 |

## 15. 구현자 재량 (설계자 판단, 변경 가능)

- 환경변수 이름 규칙(`SPLUNK_ROUTE_<NAME>_<FIELD>`), Splunk export 엔드포인트, SPL 화이트리스트.
- 기본 한도값(모델 호출 30회, 결과 예산 8%, Splunk 7일, max_rows 100).
- 지식 검색 BM25 + 한글 2-gram, 최신성 경고 방식.
- 심볼/SQL 추출을 정규식 기반으로 구현 (tree-sitter 미사용: 반입·빌드 부담 회피).
- 답변 형식(§9), `MASKING_RULES.md` 기본 예시 행(주민번호·휴대폰·카드번호)은 `사용 여부: N`으로 제공.
- 행 수 제한은 응답 절단, 파라미터는 문자열 전달.

## 16. 남은 위험 (사내 테스트에서 확인)

- **실제 코드 패턴 미확인**: SQL 추출·심볼 인덱스·동적 분기 추적은 일반적인 C#/Java 패턴 기반 fixture로만 검증된다.
  사내 프레임워크 고유의 DAO 래퍼(예: `Dao.Query(sqlId, ...)`, SQL을 상수 클래스에 모아두는 방식)가 있으면 추출 규칙 보완이 필요.
  → 사내에서 `sysexplorer sync --report`로 추출 통계(파일별 SQL 수, dynamic/unsafe 비율, 실패 파일)를 확인하고 규칙을 조정.
- **DB API·Splunk 중계 API 규격 미확정**: 템플릿으로 대부분 흡수하되, 대화형(세션/비동기 job) 규격이면 어댑터 클래스 추가 필요.
- **대표 질문**: 사용자 제공 5종(§8.0)을 기준으로 도구·프롬프트·통합 테스트 시나리오를 구성. 사내 실제 질문으로 추가 조정 권장.

## 17. 구현 중 변경·추가 사항

| 항목 | 내용 | 이유 |
|---|---|---|
| 도구 3종 추가 | `find_tables`, `find_usages`, `find_log_origin` (총 12개) | 사용자 대표 질문 5종(§8.0) 지원 |
| DML 인덱싱 | INSERT/UPDATE/DELETE/MERGE 도 추출(`executable=false`), 테이블·연산 기록 | "테이블 연관 기능 전부" 질문 |
| 화면 심볼 | XAML/ASPX/Vue 를 `screen` 으로, Vue 라우터를 `ui_route` 로 인덱싱 | "~ 화면" 질문의 진입점 |
| 예산 환산 | 토큰당 4자 → `chars_per_token` 설정(기본 3.0) | 한글 혼합 결과의 토큰 과소 추정 방지 |
| LLM 실패 처리 | 재시도 후 실패 시 `AgentRunError` (CLI 종료코드 1, REST 502), 지식 문서 미저장, 감사 로그는 기록 | 실패 문구가 답변으로 저장되는 문제 방지 |
| 한도 종료 방어 | 도구 제거 후에도 tool_calls 를 내는 모델로 하드 한도에 걸리면 "답변 생성 실패" 처리, 지식 미저장 | 비정상 모델 방어 |
| `doctor` 명령 | LLM function calling 지원 여부, Splunk 라우트별 조회, DB API, 인덱스, 마스킹 규칙 오류 점검 | 사내 반입 후 첫 검증 |
| LLM `verify_ssl` | 프로필별 사내 CA 지정 | 사설 인증서 게이트웨이 |
| 다이어그램 자동 생성 | `scripts/gen_module_diagram.py` 가 AST 로 시그니처 추출 | 코드 수정 후에도 문서 일치 |

### 17.1 독립 코드 리뷰 반영 (12건, 모두 재현 테스트 추가: `tests/test_review_fixes.py` 외)

| 영역 | 문제 | 조치 |
|---|---|---|
| SPL 가드 | 작은따옴표·`\"` 안에 숨긴 `\|` 로 `delete`/`outputlookup`/`map` 통과 | Splunk 인용 규칙(큰따옴표+백슬래시)으로 분할, 따옴표 짝 검사, **완성 SPL 전체를 재분할해 모든 명령 재검증**, 줄바꿈 거부 |
| SPL 가드 | `-1d@y` 등 스냅으로 7일 제한 우회 | 스냅은 `@s/@m/@h/@d` 만 허용·적용 |
| SPL 가드 | `daysago=`, `starttime=` 등 구식 시간 키워드 | 범위 필드 차단 목록에 추가 |
| SQL 추출 | if/else 각 분기에서 대입 후 분기 밖 `WHERE` 누락 → 무조건 조회 실행 가능 | 분기를 벗어난 빌더를 대기시켜 이후 이어붙이기 반영, `추적 불확실` 표시 |
| SQL 추출 | `sb.Clear()` 뒤 DELETE 가 SELECT 에 섞임, `AppendFormat`/`Replace` 무시 | Clear/Length=0/setLength → 새 쿼리, 해석 불가 변형 → unsafe 조각 |
| SQL 추출 | `FOR UPDATE`, `NEXTVAL`, `{0}`/`%s` 자리표시자 SELECT 가 실행 가능 | 실행 불가로 분류 (사유 표시) |
| SQL 추출 | else 조건이 다른 if 를 가리킴, 배타 분기 동시 선택 가능 | 블록 레벨별 if 체인 추적, 조각에 `group`(배타그룹) 부여, 같은 그룹 2개 이상 선택 시 거부 |
| SQL 조합 | 조각 사이에 공백을 추가해 소스에 없는 SQL 생성 | 코드와 동일하게 그대로 이어붙임 |
| 코드 검색 | ripgrep 사용 시 lookaround 정규식 오류로 `find_usages` 항상 0건 | rg 종료코드 2 → Python 스캔 폴백 |
| 보안 | `read_file` 로 `.git/config`(URL 토큰) 노출 | 숨김/빌드/.git 경로와 소스 외 확장자 거부 + URL 자격증명·비밀번호 기본 마스킹(Y) |
| 보안 | 다른 API 키 사용자가 세션 조회/이어쓰기 가능 | 세션 소유자 기록, 타 사용자 403 |
| 설정 | 어댑터 미설정 시 운영에서 mock(테스트 데이터)로 답변, 빈 환경변수 처리, 없는 설정 파일 무시 | 운영 기본값 http/relay, `${X:-d}` 빈 값도 기본값, 설정 파일 없으면 오류 |
| 설정 | `.env` 따옴표 값 안의 `#` 잘림 | 따옴표 값은 그대로 유지 |
