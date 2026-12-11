# 사내 반입·검증 가이드

이 폴더를 사내 서버로 옮긴 뒤, 아래 순서대로 연결을 하나씩 확인합니다.
개발 환경에서는 사내 데이터에 접근할 수 없어 mock/fixture 로만 검증했습니다(테스트 137건, ripgrep 유무 양쪽). 실제 연동 검증은 이 문서의 단계로 진행합니다.

## 0. 요구 사항

- Python 3.11 이상 (개발 검증은 3.13)
- git CLI, GitHub 읽기 권한(서버 credential helper 또는 토큰)
- 선택: ripgrep(`rg`). 있으면 코드 검색이 빨라지고, 없어도 Python 스캔으로 동작합니다.
- 사내 PyPI 미러에서 받을 패키지(`pyproject.toml`): langchain, langchain-openai, langgraph, langgraph-checkpoint-sqlite, pydantic, PyYAML, httpx, fastapi, uvicorn, typer, (개발) pytest

## 1. 설치

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"            # 사내 미러: pip install -i https://pypi.company.com/simple -e ".[dev]"
pytest -q                          # 137 passed 확인 (rg 미설치 시 1 skipped) (사내 데이터 불필요)
python examples/demo_offline.py    # LLM 없이 전체 도구 체인 시연
```

## 2. 설정

1. `config/.env.example` 을 프로젝트 루트의 `.env` 로 복사한 뒤 값을 채웁니다. OS 환경변수가 있으면 그쪽이 우선합니다.
2. `config/systems.yaml`에 실제 시스템, repo URL, 기술스택, 로그 라우트 이름, DB 데이터소스를 적습니다.
   - `description`을 구체적으로 쓸수록 LLM이 대상 시스템을 정확히 고릅니다. 예: "주문 접수·상태 변경·출고, 주문 이력 화면 포함"
3. `config/settings.yaml`
   - `llm.profiles`: 사내 게이트웨이의 모델 이름과 `context_window`를 실제 값으로 맞춥니다. 사설 CA를 쓴다면 `verify_ssl: /path/ca.pem`을 지정합니다.
   - `db_api`: DB 조회 API 규격이 정해지면 `body`/`response` 템플릿만 수정합니다(아래 4장).
   - `splunk.relay`: 사내 중계 API를 쓰면 템플릿을 맞춥니다. Splunk REST를 직접 호출한다면 `SYSEXPLORER_SPLUNK_ADAPTER=native`로 둡니다.
4. `config/MASKING_RULES.md`: 자격증명(URL 토큰, 비밀번호 문자열, 연결문자열) 마스킹은 기본으로 켜져 있습니다. 개인정보 항목은 `사용` 열을 `Y`로 바꾸거나 행을 추가합니다.

## 3. 단계별 검증

| 단계 | 명령 | 확인할 것 |
|---|---|---|
| ① 인덱싱 | `sysexplorer sync --report` | repo별 심볼/화면/API/SQL 수, **동적 SQL·실행불가 SELECT·추적불확실 비율**, 실패 파일 |
| ② 연결 점검 | `sysexplorer doctor` | LLM 응답과 **도구 호출(function calling) 지원**, Splunk 라우트별 조회, DB API 설정, 인덱스 |
| ③ DB API | `sysexplorer doctor --skip-llm --db-query-id "<query_id>"` | 바인드 없는 SELECT 하나로 실제 응답 매핑 확인 (`query_id`는 ④에서 `find_sql` 결과로 확인) |
| ④ 단일 질문 | `sysexplorer ask "TB_XXX 테이블이 연관있는 모든 기능 찾아줘" -t` | `-t`로 도구 호출 과정을 실시간 확인 |
| ⑤ 대표 질문 5종 | 아래 표 | 탐색 경로가 사람의 추적 경로와 비슷한지 |
| ⑥ REST | `sysexplorer serve --port 8080` 후 `POST /v1/ask` | `/docs`(OpenAPI) 화면, `X-API-Key` 인증 |

대표 질문 체크리스트:

| 질문 | 기대하는 도구 사용 |
|---|---|
| "(로그 한 줄) 로그를 확인했는데 어떤 부분을 확인해봐야 해?" | `find_log_origin` 상위 후보가 실제 출력 위치인지 |
| "A 테이블이 연관있는 모든 기능 찾아줘" | `find_sql` → `find_usages` 반복 → API → 화면까지 추적하는지 |
| "B 기능에 대해 설명해줘" | `find_symbol`/`search_code`/`read_file` 근거 인용 |
| "~ 화면에 X 데이터가 안 나오는 이유가 뭐야?" | 화면 → API → SQL → `run_sql` 조건 재현 → 로그 |
| "C 기능의 이력 화면 있어? 없으면 확인, 안 되면 테이블명과 쿼리" | `find_tables(HIST)` → 화면 유무 → `run_sql` 또는 SQL 원문 제시 |

## 4. 규격이 정해지면 맞출 곳

### DB 조회 API (`settings.yaml` → `db_api`)

- 요청 본문의 placeholder: `{datasource}`, `{query_id}`, `{fragment_ids}`, `{sql_text}`, `{params}`, `{max_rows}`
  - 값 전체가 placeholder 하나(`"{params}"`)면 dict·list·int 같은 원래 타입 그대로 들어갑니다.
  - API가 서버 등록 ID 방식이면 `sqlId: "{query_id}"`만 보내고, SQL 원문 방식이면 `sql: "{sql_text}"`를 보냅니다.
- 응답 경로: `rows`(필수), `columns`(rows가 객체 목록이면 생략 가능), `error`. 경로 형식은 `$.data.rows`, `$.result[0].items`입니다.
- 템플릿으로 표현할 수 없는 규격(세션·비동기 job 등)이면 `services/db/client.py`에 `DbQueryClient`를 구현한 클래스를 추가하고 `app.build_services`에 등록합니다.

### Splunk 중계 API (`settings.yaml` → `splunk.relay`)

- 본문 placeholder: `{spl}`, `{earliest}`, `{latest}`, `{max_events}`, `{route}`, `{index}`, `{hosts}`, `{sources}`, `{sourcetype}`
- 응답: `events` 목록 경로와 이벤트 내부 키(`event_time`, `event_raw`, `event_host`, `event_source`), `error` 경로
- 중계 API가 SPL 대신 index, host, 검색어를 따로 받는다면 `{index}`, `{hosts}`, `{spl}`을 조합해 보냅니다. SPL은 항상 가드를 통과한 값입니다.

### Splunk 환경변수 이름이 다를 때

`settings.yaml`의 `splunk.route_env_pattern` 정규식을 바꿉니다. 이름 그룹 `name`과 `field`가 필요하고, `field` 값은 INDEX, HOST, SOURCE, SOURCETYPE, DESC 중 하나여야 합니다.

## 5. 추출 규칙 보정 (사내 코드 패턴)

`sync --report` 결과에서 아래 증상이 보이면 해당 파일을 조정합니다.

| 증상 | 조정할 곳 |
|---|---|
| SQL 수가 기대보다 적음 (DAO 래퍼·상수 클래스·XML에 SQL이 있음) | `services/code/sql_extractor.py` (`APPEND_METHODS`, `SQL_HEAD_RE`, 대상 확장자) |
| 사내 프레임워크 서비스 ID 애노테이션 누락/오탐 | `services/code/symbol_indexer.py` `NON_ROUTE_ANNOTATIONS`, `RE_JAVA_STR_ANNOTATION` |
| 로그 출처 찾기 정확도 낮음 (사내 로거 이름) | `services/code/code_search.py` `LOGGER_CALL_RE`, `_LOG_PREFIX_PATTERNS` |
| 특정 폴더(생성 코드, 외부 라이브러리) 제외 | `services/code/text_io.py` `SKIP_DIRS`, `SOURCE_EXTS` |

수정한 뒤에는 `sysexplorer sync --force --report`로 다시 인덱싱하고, `pytest -q`로 회귀가 없는지 확인합니다.

## 6. 운영

- **동기화 주기**: master 갱신이 월 2회 미만이므로 주 1회 스케줄(Windows 작업 스케줄러/cron) + 배포 직후 수동 실행 `sysexplorer sync`.
  커밋이 바뀐 repo 만 재인덱싱합니다. 동시 실행은 잠금 파일로 막습니다.
- **데이터 위치**: `data/` 아래에 인덱스(`index.db`), 지식 문서(`knowledge/`), 세션(`checkpoints.db`), 감사 로그(`audit/*.jsonl`)가 생깁니다. 지식 문서는 백업 대상입니다.
- **다중 서버 확장**: sync는 1대에서만 실행하고, `paths.index_db`와 `paths.knowledge_dir`를 공유 경로(NAS)로 지정합니다. 세션 저장소는 서버별로 두거나 Postgres 체크포인터로 교체합니다(설계 §11.1).
- **모델 선택**: `ask -p small|mid|large` 또는 REST `profile`. 도구 결과 예산과 대화 요약 기준은 프로필의 `context_window`로 자동 계산됩니다.
- **다이어그램 갱신**: 코드를 바꾼 뒤 `python scripts/gen_module_diagram.py`를 실행합니다.

## 7. 문제 해결

| 증상 | 확인 |
|---|---|
| `질문 처리 실패 ... Connection error` | `LLM_BASE_URL`(`/v1` 포함 여부), 프록시, `verify_ssl` |
| doctor 결과 "도구 호출 미확인" | 해당 모델/게이트웨이가 function calling(tools)을 지원하는지 확인. 지원하지 않으면 이 Agent를 쓸 수 없음 |
| REST 403 "다른 사용자의 세션" | 세션은 처음 만든 API 키 사용자만 이어 쓸 수 있음. session_id 없이 새로 질문 |
| 기동 시 "설정 파일 없음" | `--config` / `SYSEXPLORER_CONFIG` 경로 확인 (없는 경로를 조용히 무시하지 않음) |
| 답변 대신 "답변을 생성하지 못했습니다" | `agent.max_model_calls` 상향, 또는 모델이 도구를 제거한 뒤에도 tool_calls를 내는지 확인 |
| 도구 결과가 자주 잘림 | 큰 `context_window` 프로필 사용, 또는 `agent.tool_result_budget_ratio` 조정 |
| 한글이 깨져 검색되지 않음 | 해당 파일 인코딩 확인 (UTF-8/CP949 외 인코딩은 `text_io.ENCODINGS`에 추가) |
