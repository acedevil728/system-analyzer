# sysexplorer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 소스코드·DB(소스 내 SQL)·Splunk 로그를 LLM이 필요할 때 호출해 사내 시스템 질문에 답하는 탐색 Agent.

**Architecture:** 프레임워크 독립 `services/`(코드 인덱스·SQL 추출·DB/Splunk 어댑터·지식 저장소·마스킹) 위에 LangChain `create_agent` + 미들웨어로 구성된 `agent/`, 그 위에 CLI/FastAPI `interfaces/`. 조립은 `app.py` 한 곳.

**Tech Stack:** Python 3.11+, langchain 1.6, langchain-openai, langgraph 1.3 (+checkpoint-sqlite), pydantic 2, PyYAML, httpx, FastAPI/uvicorn, typer, pytest.

**Spec:** `docs/DESIGN.md`

## Global Constraints

- `src/sysexplorer/services/**`, `domain/**`, `config.py`는 `langchain`, `langgraph`, `fastapi`를 import 금지 (아키텍처 테스트로 강제).
- 도구 반환은 항상 `str`; 실패는 예외 대신 `"ERROR: ..."` 문자열.
- 소스 파일 읽기는 `text_io.read_text()` (UTF-8/BOM → CP949 폴백) 단일 경로.
- `run_sql`은 소스 리터럴 조각 조합만 실행; `unsafe` 조각 선택 시 거부.
- Splunk SPL: index/host/source는 라우트 값 강제, `terms`/`filter_spl`에 `index=|host=|source=|sourcetype=` 포함 시 거부, 화이트리스트 외 명령·서브서치 거부.
- 기본값: `max_model_calls=30`, `tool_result_budget_ratio=0.08`, min 2000 / max 60000자, `summarize_trigger_ratio=0.70`, Splunk 최대 7일, `max_rows=100`.
- 비밀값은 환경변수만. 마스킹 규칙은 `config/MASKING_RULES.md` 표.

## Review Focus

1. CP949로 저장된 C# 파일 → 검색·읽기·SQL 추출이 깨지지 않아야 함 (fixture에 CP949 파일 포함, Task 2 테스트).
2. 도구 결과가 예산 초과 → 잘린 결과 + 재조회 안내, 실행은 계속 (Task 8 테스트).
3. LLM이 한도까지 도구만 계속 호출 → 마지막 호출에서 도구 제거, 반드시 답변 생성 (Task 8 테스트).
4. LLM이 SPL에 `index=other` 또는 `| delete`를 넣음 → 거부 메시지 (Task 5 테스트).
5. 바인드 변수 누락·존재하지 않는 query_id/fragment → 실행하지 않고 필요한 정보 안내 (Task 4 테스트).

---

### Task 1: 프로젝트 골격 · 설정 · 도메인 모델

**Files:** `pyproject.toml`, `config/settings.yaml`, `config/systems.yaml`, `config/.env.example`, `config/MASKING_RULES.md`, `src/sysexplorer/config.py`, `src/sysexplorer/domain/models.py`, `tests/test_config.py`, `tests/test_architecture.py`

**Produces:**
- `load_settings(path: Path | None = None) -> Settings` (pydantic; `${ENV}` 치환), `load_systems(path) -> list[SystemConfig]`
- `Settings.llm.profiles: dict[str, LlmProfile(model, base_url_env, api_key_env, context_window, max_output_tokens, temperature)]`
- 도메인: `RepoConfig, SystemConfig, CodeHit, Symbol, SqlFragment, SqlQuery, DbQueryRequest, DbQueryResult, LogEvent, LogSearchResult, KnowledgeEntry, Evidence, ToolTrace`

- [ ] 테스트: `test_settings_env_substitution` (`${DB_API_URL}` 치환), `test_systems_yaml_loads_repos_and_routes`, `test_services_do_not_import_frameworks` (ast로 import 검사)
- [ ] 구현 후 `pytest tests/test_config.py tests/test_architecture.py` PASS

### Task 2: 코드 인덱스 (text_io · RepoManager · SymbolIndexer · CodeSearcher · CodeIndexStore)

**Files:** `services/code/{text_io,repo_manager,symbol_indexer,code_search,index_store}.py`, `tests/fixtures/repos/{order-wpf,order-web,order-api,order-svc,order-vue}/...`, `tests/test_code_index.py`

**Produces:**
- `read_text(path) -> str`
- `RepoManager(repos_dir).sync(repo: RepoConfig) -> SyncResult(repo, commit, changed)`; `local_path(repo_name) -> Path`; `head_commit(repo_name) -> str|None`
- `SymbolIndexer.extract(rel_path, text, stack) -> list[Symbol]` (class/interface/method/property/xaml_handler/api_route/vue_method, start_line, end_line)
- `CodeIndexStore(db_path)`: `replace_repo(repo, commit, symbols, sql_queries)`, `find_symbols(name, kind, repos)`, `find_sql(keyword, repos, limit)`, `get_sql(query_id)`, `repo_commit(repo)`
- `CodeSearcher(repo_paths: dict[str, Path]).search(pattern, repos, path_glob, regex, max_results) -> list[CodeHit]` (rg 있으면 rg, 없으면 Python)

- `CodeSearcher.find_usages(name, repos, max_results) -> list[CodeHit]` (정의 줄 제외), `CodeSearcher.find_log_origin(log_text, repos) -> list[CodeHit]` + `log_fragments(log_text) -> list[str]`
- [ ] 테스트: CP949 파일 읽기; C# 메서드·XAML 핸들러·screen(XAML/aspx/vue)·Java `@GetMapping` 경로·Vue 메서드 심볼 추출 및 end_line; 검색 결과 `repo:path:line`; path_glob 필터; find_usages 정의 제외; 로그 원문 → 로거 호출 줄 우선
- [ ] 구현 후 PASS

### Task 3: SQL 추출 (SqlExtractor)

**Files:** `services/code/sql_extractor.py`, `tests/test_sql_extractor.py`

**Produces:** `SqlExtractor.extract(repo, rel_path, text, symbols) -> list[SqlQuery]`; `SqlQuery(query_id, repo, path, line, method, fragments: list[SqlFragment], binds, dynamic, executable)`; `SqlFragment(id, kind: base|always|conditional|unsafe, text, condition, line)`; `assemble(query, fragment_ids) -> str`

- `CodeIndexStore.find_tables(keyword, repos) -> list[(table, select_cnt, dml_cnt)]`; `SqlQuery.tables: list[(table, op)]`, `SqlQuery.statement: select|insert|update|delete|merge`
- [ ] 테스트: UPDATE/INSERT 추출 → executable=False, 테이블 op 기록; JOIN 다중 테이블 추출; Java `+` 연결 정적 SQL → 단일 base; C# `@"..."` verbatim; Java text block; C# `sql +=` 조건부 → base/conditional(조건 원문)/always tail; `StringBuilder.Append` 체인; `"...='" + v + "'"` → unsafe; 바인드 `:status`, `@id`, `?`; query_id 해시가 줄 이동에도 동일 SQL이면 같은 접미사
- [ ] 구현 후 PASS

### Task 4: DB 어댑터

**Files:** `services/db/client.py`, `services/db/sql_service.py`, `tests/fixtures/db/results.json`, `tests/test_db.py`

**Produces:** `DbQueryClient` Protocol; `MockDbQueryClient(fixture_path)`; `HttpDbQueryClient(DbApiSettings, http: httpx.Client|None)` (body 템플릿 `{placeholder}` 치환, 응답 `$.a.b` 경로 추출); `SqlService(index_store, db_client, systems).run(query_id, fragment_ids, params, max_rows) -> str`

- [ ] 테스트: 템플릿 치환·응답 경로 추출(httpx MockTransport); 누락 바인드 → 실행 안 함 + 목록; unsafe fragment → 거부; 없는 query_id → ERROR; max_rows 초과 행 절단 표시
- [ ] 구현 후 PASS

### Task 5: Splunk (라우트 · SplGuard · 클라이언트 · LogService)

**Files:** `services/logs/{routes,spl_guard,splunk_client,log_service}.py`, `tests/fixtures/splunk/events.jsonl`, `tests/test_logs.py`

**Produces:** `SplunkRouteRegistry.from_env(env, pattern) -> registry`, `.get(name)`, `.all()`; `build_spl(route, terms, filter_spl, max_events) -> str` (raises `SplGuardError`); `SplunkClient` Protocol `search(spl, earliest, latest, max_events) -> LogSearchResult`; `MockSplunkClient`, `RelaySplunkClient`, `NativeSplunkClient`; `LogService.search(route, terms, earliest, latest, filter_spl, max_events) -> str`

- [ ] 테스트: 환경변수 다중 라우트 파싱(host 쉼표); `index=other` 거부; `| delete`·`[search ...]` 거부; `| stats count by host` 허용; 7일 초과 범위 거부; mock 키워드·시간 필터; relay 템플릿 / native export JSON 라인 파싱(MockTransport)
- [ ] 구현 후 PASS

### Task 6: 지식 저장소 · 마스킹

**Files:** `services/knowledge/{store,search}.py`, `services/masking.py`, `docs/KNOWLEDGE_FORMAT.md`, `tests/test_knowledge.py`, `tests/test_masking.py`

**Produces:** `KnowledgeStore(root)`: `save(entry) -> str(id)`, `get(id)`, `search(query, systems, limit) -> list[(KnowledgeEntry, score)]`, `validate_all() -> list[str]`; `MaskingRules.from_markdown(path)`, `.apply(text) -> str`

- [ ] 테스트: save→파일(front matter)→get 라운드트립; 한글 질문 2-gram 검색 순위; 잘못된 front matter 검증 오류; 마스킹 표 파싱(사용 여부 N 무시, 잘못된 정규식 건너뜀) 및 치환
- [ ] 구현 후 PASS

### Task 7: 조립 (app.py) · 인덱싱 파이프라인

**Files:** `src/sysexplorer/app.py`, `tests/test_app_sync.py`

**Produces:** `build_services(settings, systems, env) -> Services` (dataclass: index_store, searcher, sql_service, log_service, knowledge, masking, routes, repo_manager, systems); `sync_and_index(services, system=None, repo=None, report=False) -> list[RepoIndexReport]`

- [ ] 테스트: fixture repo(로컬 경로 `url: file:`/`local_path`)를 인덱싱해 심볼·SQL 저장, report 통계(sql 수, dynamic/unsafe 수, 실패 파일)
- [ ] 구현 후 PASS

### Task 8: Agent (llm · tools · middleware · prompts · builder · runner)

**Files:** `agent/{llm,tools,middleware,prompts,builder,runner}.py`, `tests/scripted_llm.py`, `tests/test_agent.py`

**Produces:** `make_chat_model(profile) -> BaseChatModel`; `result_budget_chars(profile, agent_settings) -> int`; `build_tools(services) -> list[BaseTool]` (12개 도구, 설계 §8); `ToolBudgetMiddleware`, `FinalAnswerGuardMiddleware`, `AuditTraceMiddleware`; `build_agent(services, model, profile, settings, checkpointer)`; `AgentRunner.ask(question, profile=None, session_id=None) -> AskResult(answer, evidence, tool_trace, knowledge_id, session_id, usage)`

- [ ] 테스트(스크립트형 가짜 LLM, 대표 질문 시나리오 §8.0 기반): 도구 2회 호출 후 답변 → trace 2건·지식 문서 저장; 예산 초과 결과 잘림 안내; 한도 도달 시 도구 제거 후 답변; 같은 session_id 후속 질문이 이전 메시지 유지; 도구 오류가 ERROR 문자열로 전달
- [ ] 구현 후 PASS

### Task 9: CLI · REST API

**Files:** `interfaces/{cli,api}.py`, `tests/test_api.py`, `tests/test_cli.py`

**Produces:** typer 앱 `sysexplorer` (sync, ask, chat, routes, knowledge validate/list/show, serve); FastAPI `create_api(runner, services, settings)` (§10 엔드포인트, `X-API-Key` 선택)

- [ ] 테스트: TestClient로 `/v1/ask`(가짜 runner), `/v1/knowledge`, API 키 설정 시 401; CLI `routes`/`knowledge validate` 출력
- [ ] 구현 후 PASS

### Task 10: 문서 · 다이어그램 · 데모

**Files:** `docs/MODULE_DIAGRAM.md`, `docs/DEPLOY_GUIDE.md`, `README.md`, `examples/demo_offline.py`

- [ ] method 레벨 클래스 다이어그램(Mermaid, 실제 코드 시그니처와 일치), 시퀀스 다이어그램, 사내 반입·검증 체크리스트
- [ ] `pytest -q` 전체 PASS, 오프라인 데모 실행 확인
