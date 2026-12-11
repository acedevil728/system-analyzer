# sysexplorer 모듈 다이어그램 (method level)

> 이 문서는 `python scripts/gen_module_diagram.py` 로 생성됩니다. 클래스·메서드 시그니처는 소스(AST)에서 자동 추출되어 코드와 일치합니다.
> 표기: `+` public, `-` private(`_` 접두), `$` static, `‹›` 제네릭 타입, `<<interface>>` Protocol, `<<data>>` dataclass/pydantic,
> `<<module>>` 모듈 수준 함수 묶음. 관계: `*--` 구성, `-->` 보유/사용, `..>` 의존(호출·생성), `<|--` 상속, `<|..` 구현.

## 0. 전체 구조

```mermaid
flowchart TB
  subgraph IF["interfaces (CLI · REST)"]
    CLI["cli.py<br/>sync · ask · chat · doctor · serve"]
    API["api.py<br/>POST /v1/ask · /v1/knowledge · /v1/admin/sync"]
  end
  subgraph AG["agent (LangChain/LangGraph 의존)"]
    RUN["runner.AgentRunner"]
    BLD["builder.build_agent<br/>create_agent + middleware"]
    MW["middleware<br/>Audit · Budget · FinalAnswerGuard<br/>+ Summarization · CallLimit · Retry"]
    TL["tools.build_tools (12개)"]
    LLM["llm.make_chat_model<br/>ChatOpenAI(base_url=사내 게이트웨이)"]
  end
  subgraph SV["services (프레임워크 독립 → Spring @Service 이식)"]
    CODE["code: RepoManager · SymbolIndexer · SqlExtractor<br/>CodeIndexStore · CodeSearcher"]
    DB["db: SqlService · DbQueryClient(Mock/Http)"]
    LOG["logs: LogService · SplunkRouteRegistry · spl_guard<br/>SplunkClient(Mock/Relay/Native)"]
    KN["knowledge: KnowledgeStore · Bm25"]
    MSK["masking.Masker"]
  end
  APP["app.py: build_services · sync_and_index"]
  EXT1[("GitHub repos<br/>(local clone)")]
  EXT2[("DB 조회 API<br/>Oracle 11g/19c")]
  EXT3[("Splunk / 중계 API")]
  EXT4[("OpenAI 호환 LLM")]
  FS[("data/: index.db · knowledge/*.md<br/>checkpoints.db · audit/*.jsonl")]
  CLI --> RUN
  API --> RUN
  CLI --> APP
  API --> APP
  RUN --> BLD --> MW
  BLD --> TL
  RUN --> LLM --> EXT4
  TL --> CODE & DB & LOG & KN
  MW --> MSK
  APP --> CODE
  CODE --> EXT1
  DB --> EXT2
  LOG --> EXT3
  CODE & KN --> FS
  RUN --> FS
```

## 1. 도메인 모델

모든 계층이 공유하는 순수 데이터 모델 (Spring 전환 시 Java record).

```mermaid
classDiagram
  direction LR
  class RepoConfig {
    <<data>>
    +name: str
    +url: str
    +branch: str
    +stack: Stack
    +role: str
    +local_path: str ∣ None
  }
  class SystemConfig {
    <<data>>
    +name: str
    +description: str
    +db_datasource: str ∣ None
    +db_version: str ∣ None
    +log_routes: list‹str›
    +repos: list‹RepoConfig›
  }
  class Symbol {
    <<data>>
    +repo: str
    +path: str
    +name: str
    +kind: str
    +line: int
    +end_line: int
    +container: str ∣ None
    +signature: str
    +extra: str
  }
  class CodeHit {
    <<data>>
    +repo: str
    +path: str
    +line: int
    +text: str
    +ref() str
  }
  class SqlFragment {
    <<data>>
    +id: str
    +kind: str
    +text: str
    +line: int
    +condition: str ∣ None
    +group: str ∣ None
  }
  class SqlQuery {
    <<data>>
    +query_id: str
    +repo: str
    +path: str
    +line: int
    +method: str ∣ None
    +fragments: list‹SqlFragment›
    +binds: list‹str›
    +statement: str
    +tables: list‹tuple‹str, str››
    +dynamic: bool
    +dynamic_uncertain: bool
    +executable: bool
    +not_executable_reason: str ∣ None
    +full_text: str
  }
  class DbQueryRequest {
    <<data>>
    +datasource: str ∣ None
    +query_id: str
    +fragment_ids: list‹str›
    +sql_text: str
    +params: dict‹str, Any›
    +max_rows: int
  }
  class DbQueryResult {
    <<data>>
    +columns: list‹str›
    +rows: list‹list‹Any››
    +truncated: bool
    +elapsed_ms: int
    +error: str ∣ None
  }
  class SplunkRoute {
    <<data>>
    +name: str
    +index: str
    +hosts: list‹str›
    +sources: list‹str›
    +sourcetype: str ∣ None
    +description: str
  }
  class LogEvent {
    <<data>>
    +time: str
    +host: str
    +source: str
    +raw: str
    +fields: dict‹str, Any›
  }
  class LogSearchResult {
    <<data>>
    +spl: str
    +events: list‹LogEvent›
    +truncated: bool
    +error: str ∣ None
  }
  class Evidence {
    <<data>>
    +kind: str
    +ref: str
    +commit: str ∣ None
    +detail: str
  }
  class ToolTrace {
    <<data>>
    +step: int
    +tool: str
    +args: dict‹str, Any›
    +elapsed_ms: int
    +result_chars: int
    +truncated: bool
    +error: bool
  }
  class KnowledgeEntry {
    <<data>>
    +id: str
    +type: Literal‹qa, note›
    +title: str
    +question: str ∣ None
    +systems: list‹str›
    +tags: list‹str›
    +created: datetime
    +author: str
    +model: str ∣ None
    +evidence: list‹Evidence›
    +tool_trace: list‹ToolTrace›
    +status: Literal‹active, stale, deprecated›
    +body: str
  }
  SqlQuery *-- SqlFragment : fragments
  KnowledgeEntry *-- Evidence : evidence
  KnowledgeEntry *-- ToolTrace : tool_trace
  SystemConfig *-- RepoConfig : repos
  LogSearchResult *-- LogEvent : events
```

## 2. 설정 · 조립 (config.py / app.py)

설정 로드와 Composition Root. Services 가 모든 서비스 인스턴스를 보유한다.

```mermaid
classDiagram
  direction LR
  class LlmProfile {
    <<data>>
    +model: str
    +base_url_env: str
    +api_key_env: str
    +context_window: int
    +max_output_tokens: int
    +temperature: float
    +timeout_sec: int
    +verify_ssl: bool ∣ str
  }
  class LlmSettings {
    <<data>>
    +default_profile: str
    +profiles: dict‹str, LlmProfile›
    +summarizer_profile: str ∣ None
  }
  class AgentSettings {
    <<data>>
    +max_model_calls: int
    +tool_result_budget_ratio: float
    +tool_result_min_chars: int
    +tool_result_max_chars: int
    +summarize_trigger_ratio: float
    +summarize_keep_ratio: float
    +chars_per_token: float
    +save_knowledge: bool
    +timezone: str
  }
  class PathSettings {
    <<data>>
    +repos_dir: Path
    +index_db: Path
    +knowledge_dir: Path
    +checkpoint_db: Path
    +audit_dir: Path
  }
  class AdapterSettings {
    <<data>>
    +db: str
    +splunk: str
  }
  class HttpTemplate {
    <<data>>
    +url: str
    +method: str
    +headers: dict‹str, str›
    +body: dict‹str, Any›
    +response: dict‹str, str›
    +timeout_sec: int
    +verify_ssl: bool ∣ str
  }
  class DbApiSettings {
    +max_rows: int
    +send_max_rows: bool
    +mock_fixture: Path ∣ None
  }
  class SplunkSettings {
    <<data>>
    +base_url: str
    +token_env: str
    +verify_ssl: bool ∣ str
    +route_env_pattern: str
    +max_range_days: int
    +default_earliest: str
    +default_latest: str
    +max_events: int
    +relay: HttpTemplate
    +mock_fixture: Path ∣ None
  }
  class StorageSettings {
    <<data>>
    +index: str
    +checkpoint: str
    +knowledge: str
  }
  class MaskingSettings {
    <<data>>
    +rules_file: Path ∣ None
  }
  class ApiSettings {
    <<data>>
    +api_keys_env: str
  }
  class Settings {
    <<data>>
    +llm: LlmSettings
    +agent: AgentSettings
    +paths: PathSettings
    +adapters: AdapterSettings
    +db_api: DbApiSettings
    +splunk: SplunkSettings
    +storage: StorageSettings
    +masking: MaskingSettings
    +api: ApiSettings
    +systems_file: Path
    +base_dir: Path
    +resolve(p: Path ∣ str ∣ None) Path ∣ None
    +profile(name: str ∣ None) tuple‹str, LlmProfile›
  }
  class config_py {
    <<module>>
    +substitute_env(value: Any, env: Mapping‹str, str› ∣ None) Any
    -_read_yaml(path: Path) dict
    +load_settings(path: Path ∣ str ∣ None, env: Mapping‹str, str› ∣ None) Settings
    +load_systems(path: Path ∣ str, env: Mapping‹str, str› ∣ None) list‹SystemConfig›
  }
  class Services {
    <<data>>
    +settings: Settings
    +systems: list‹SystemConfig›
    +masker: Masker
    +repo_manager: RepoManager
    +index: CodeIndexStore
    +searcher: CodeSearcher
    +sql: SqlService
    +logs: LogService
    +routes: SplunkRouteRegistry
    +knowledge: KnowledgeStore
    +db_client: DbQueryClient
    +splunk_client: SplunkClient
    +symbol_indexer: SymbolIndexer
    +sql_extractor: SqlExtractor
    +all_repos() list‹tuple‹SystemConfig, RepoConfig››
    +system(name: str) SystemConfig ∣ None
    +repos_for(system: str ∣ None, repo: str ∣ None) list‹str› ∣ None
    +close() None
  }
  class RepoIndexReport {
    <<data>>
    +repo: str
    +system: str
    +commit: str ∣ None
    +changed: bool
    +error: str ∣ None
    +files: int
    +failed_files: list‹str›
    +stats: dict
    +elapsed_sec: float
  }
  class _SyncLock {
    +__init__(path: Path, stale_sec: int)
  }
  class app_py {
    <<module>>
    +build_services(settings: Settings ∣ None, env: Mapping‹str, str› ∣ None, systems: list‹SystemConfig› ∣ None, db_client: DbQueryClient ∣ None, splunk_client: SplunkClient ∣ None) Services
    +sync_and_index(svc: Services, system: str ∣ None, repo: str ∣ None, force: bool, fetch: bool) list‹RepoIndexReport›
  }
  Settings *-- LlmSettings
  Settings *-- AgentSettings
  Settings *-- PathSettings
  Settings *-- AdapterSettings
  Settings *-- DbApiSettings
  Settings *-- SplunkSettings
  Settings *-- MaskingSettings
  Settings *-- ApiSettings
  LlmSettings *-- LlmProfile
  SplunkSettings *-- HttpTemplate : relay
  HttpTemplate <|-- DbApiSettings
  app_py ..> Services : build_services()
  app_py ..> RepoIndexReport : sync_and_index()
  app_py ..> _SyncLock
```

## 3. services/code — 소스 동기화 · 인덱싱 · 검색 · SQL 추출

Git clone/pull, 정규식 심볼 인덱스, SQL 문자열 추출, SQLite 카탈로그, 텍스트 검색.

```mermaid
classDiagram
  direction LR
  class SyncResult {
    <<data>>
    +repo: str
    +commit: str ∣ None
    +path: Path
    +error: str ∣ None
  }
  class RepoManager {
    +__init__(repos_dir: Path, base_dir: Path ∣ None, git: str, timeout_sec: int)
    +register(repos: list‹RepoConfig›) None
    +local_path(repo_name: str) Path
    +all_paths() dict‹str, Path›
    +head_commit(repo_name: str) str ∣ None
    +sync(repo: RepoConfig) SyncResult
    -_run(args: list‹str›, cwd: Path ∣ None, check: bool) subprocess.CompletedProcess
  }
  class text_io_py {
    <<module>>
    +decode_bytes(data: bytes) str
    +read_text(path: Path ∣ str) str
    +iter_source_files(root: Path)
  }
  class SymbolIndexer {
    +extract(repo: str, rel_path: str, text: str) list‹Symbol›
    -_csharp(repo: str, path: str, lines: list‹str›) list‹Symbol›
    -_xaml(repo: str, path: str, text: str) list‹Symbol›
    -_aspx(repo: str, path: str, text: str) list‹Symbol›
    -_java(repo: str, path: str, lines: list‹str›) list‹Symbol›
    -_vue(repo: str, path: str, text: str, lines: list‹str›) list‹Symbol›
    -_js(repo: str, path: str, text: str, lines: list‹str›) list‹Symbol›
  }
  class symbol_indexer_py {
    <<module>>
    +find_block_end(lines: list‹str›, start_idx: int, max_scan: int) int
    -_strip_strings_comments(line: str) str
    -_join_route(prefix: str, sub: str) str
    -_assign_containers(symbols: list‹Symbol›, types: list‹Symbol›) None
  }
  class Tok {
    <<data>>
    +kind: str
    +value: str
    +line: int
    +start: int
    +end: int
    +interp_holes: list‹str›
  }
  class _Part {
    <<data>>
    +literal: str ∣ None
    +code: str
    +holes: list‹str›
  }
  class _Building {
    <<data>>
    +var: str
    +line: int
    +cond_depth: int
    +fragments: list‹SqlFragment›
    +uncertain: bool
  }
  class SqlExtractor {
    +extract(repo: str, rel_path: str, text: str, symbols: list‹Symbol› ∣ None) list‹SqlQuery›
    -_parse_block(i: int, conds: list, top: bool) int
    -_match(i: int, open_ch: str, close_ch: str) int
    -_statement(i: int, conds: list‹str›) int
    -_handle_tokens(st: list‹Tok›, conds: list) None
    -_match_in(st: list‹Tok›, i: int) int
    -_builder_ctor(rhs: list‹Tok›) list‹Tok› ∣ None
    -_standalone(st: list‹Tok›) None
    -_parts(toks: list‹Tok›) list‹_Part›
    -_part_of(toks: list‹Tok›) _Part
    -_is_sql(parts: list‹_Part›, strict: bool) bool
    -_make_fragment(fid: str, kind: str, parts: list‹_Part›, line: int, cond: str ∣ None) SqlFragment
    -_tracked(var: str) bool
    -_targets(var: str) list‹_Building›
    -_add_fragment(b: _Building, kind: str, parts: list‹_Part›, line: int, conds: list) None
    -_append(var: str, parts: list‹_Part›, line: int, depth: int, conds: list) None
    -_mutation(var: str, st: list‹Tok›, depth: int, conds: list) None
    -_reset(var: str, line: int, depth: int) None
    -_close_vars_deeper_than(depth: int) None
    -_finish_dormant(var: str, depth: int) None
    -_close_all() None
    -_finish(b: _Building) None
    -_build_query(line: int, frags: list‹SqlFragment›, uncertain: bool) SqlQuery
    -_method_at(line: int) str ∣ None
  }
  class sql_extractor_py {
    <<module>>
    +tokenize(src: str, lang: str) list‹Tok›
    -_dedent_block(body: str) str
    -_first_arg(args: list‹Tok›) list‹Tok›
    +normalize_sql(sql: str) str
    +sql_hash(sql: str) str
    +statement_kind(sql: str) str
    +extract_binds(sql: str) list‹str›
    +extract_tables(sql: str) list‹tuple‹str, str››
    +assemble(query: SqlQuery, fragment_ids: list‹str› ∣ None) tuple‹str, list‹str››
  }
  class CodeIndexStore {
    +__init__(db_path: Path ∣ str)
    +close() None
    +replace_repo(repo: str, commit: str ∣ None, symbols: list‹Symbol›, queries: list‹SqlQuery›, system: str ∣ None, files: int, failed: list‹str› ∣ None) None
    +repo_commit(repo: str) str ∣ None
    +repo_info() list‹dict›
    +find_symbols(name: str, kind: str ∣ None, repos: list‹str› ∣ None, limit: int) list‹Symbol›
    +symbols_in_file(repo: str, path: str) list‹Symbol›
    +find_sql(keyword: str, repos: list‹str› ∣ None, limit: int) list‹SqlQuery›
    +get_sql(query_id: str) SqlQuery ∣ None
    +find_tables(keyword: str, repos: list‹str› ∣ None, limit: int) list‹dict›
    +stats(repo: str) dict
    -_filter(sql: str, args: list, kind: str ∣ None, repos: list‹str› ∣ None) tuple‹str, list›
    -_q_repo(sql: str, args: list, repos: list‹str› ∣ None)
    -_q(sql: str, args)
    -_q1(sql: str, args)
    -_sym(r)$ Symbol
    -_sql(r) SqlQuery
  }
  class CodeSearcher {
    +__init__(repo_paths: dict‹str, Path›, use_rg: bool ∣ None, cache_chars: int)
    +search(pattern: str, repos: list‹str› ∣ None, path_glob: str ∣ None, regex: bool, max_results: int, case_sensitive: bool) tuple‹list‹CodeHit›, int›
    -_targets(repos: list‹str› ∣ None) dict‹str, Path›
    -_py_search(rx: re.Pattern, targets: dict‹str, Path›, path_glob: str ∣ None, limit: int) list‹CodeHit›
    -_rg_search(pattern: str, targets: dict‹str, Path›, path_glob: str ∣ None, case_sensitive: bool) list‹CodeHit›
    -_lines(path: Path) list‹str›
    +read_file(repo: str, path: str, start: int, end: int ∣ None, max_lines: int) tuple‹list‹str›, int›
    +find_usages(name: str, repos: list‹str› ∣ None, max_results: int, exclude: set‹tuple‹str, str, int›› ∣ None) tuple‹list‹CodeHit›, int›
    +find_log_origin(log_text: str, repos: list‹str› ∣ None, max_results: int) tuple‹list‹dict›, list‹str››
  }
  class code_search_py {
    <<module>>
    +log_fragments(log_text: str, min_len: int) list‹str›
    +route_pattern(route: str) str
    -_is_definition_line(text: str, name: str) bool
    -_glob_match(rel: str, pattern: str) bool
  }
  RepoManager ..> SyncResult : sync()
  SqlExtractor ..> Tok : tokenize()
  SqlExtractor ..> _Building
  SqlExtractor ..> _Part
  SqlExtractor ..> sql_extractor_py : sql_hash/extract_tables/extract_binds
  SymbolIndexer ..> symbol_indexer_py : find_block_end
  CodeSearcher ..> text_io_py : read_text/iter_source_files
  CodeSearcher ..> code_search_py : log_fragments/route_pattern
```

## 4. services/db · logs · knowledge · masking

DB 조회 API(규격 미정 → 템플릿), Splunk(라우트 강제 + SPL 가드), 지식 저장소, 마스킹.

```mermaid
classDiagram
  direction LR
  class http_template_py {
    <<module>>
    +render(template: Any, values: dict‹str, Any›) Any
    +json_path(obj: Any, path: str ∣ None, default: Any) Any
    +parse_verify(value: bool ∣ str ∣ None) bool ∣ str
  }
  class DbQueryClient {
    <<interface>>
    +execute(req: DbQueryRequest) DbQueryResult
  }
  class MockDbQueryClient {
    +__init__(fixture_path: Path ∣ None)
    +execute(req: DbQueryRequest) DbQueryResult
  }
  class HttpDbQueryClient {
    +__init__(settings, http: httpx.Client ∣ None)
    +execute(req: DbQueryRequest) DbQueryResult
  }
  class SqlService {
    +__init__(index: CodeIndexStore, client: DbQueryClient, systems: list‹SystemConfig›, default_max_rows: int)
    +find_sql(keyword: str, repos: list‹str› ∣ None, limit: int) str
    +describe(q: SqlQuery, full: bool) str
    +find_tables(keyword: str, repos: list‹str› ∣ None) str
    +run(query_id: str, fragment_ids: list‹str› ∣ None, params: dict‹str, Any› ∣ None, max_rows: int ∣ None) str
  }
  class sql_service_py {
    <<module>>
    -_normalize_params(params: dict‹str, Any›, required: list‹str›) dict‹str, Any›
    +format_table(columns: list‹str›, rows: list‹list‹Any››) str
  }
  class SplunkRouteRegistry {
    +__init__(routes: list‹SplunkRoute›)
    +from_env(env: Mapping‹str, str›, pattern: str) SplunkRouteRegistry
    +get(name: str) SplunkRoute ∣ None
    +all() list‹SplunkRoute›
    +names() list‹str›
  }
  class routes_py {
    <<module>>
    -_split(v: str ∣ None) list‹str›
  }
  class SplGuardError {
    <<exception>>
  }
  class spl_guard_py {
    <<module>>
    -_scan(text: str) tuple‹list‹str›, str›
    +split_pipes(text: str) list‹str›
    -_unquoted(text: str) str
    +check_terms(terms: str) None
    +check_filter(filter_spl: str ∣ None) list‹str›
    -_check_command(c: str) None
    -_q(v: str) str
    +build_spl(route: SplunkRoute, terms: str ∣ None, filter_spl: str ∣ None, max_events: int) str
    +resolve_time(value: str ∣ None, now: datetime) datetime
    +check_range(earliest: str ∣ None, latest: str ∣ None, max_days: int, now: datetime ∣ None) tuple‹datetime, datetime›
  }
  class LogSearchRequest {
    <<data>>
    +spl: str
    +route: SplunkRoute
    +terms: str
    +filter_spl: str ∣ None
    +earliest: str
    +latest: str
    +earliest_dt: datetime
    +latest_dt: datetime
    +max_events: int
  }
  class SplunkClient {
    <<interface>>
    +search(req: LogSearchRequest) LogSearchResult
  }
  class MockSplunkClient {
    +__init__(fixture_path: Path ∣ None)
    +search(req: LogSearchRequest) LogSearchResult
  }
  class RelaySplunkClient {
    +__init__(tmpl, http: httpx.Client ∣ None)
    +search(req: LogSearchRequest) LogSearchResult
  }
  class NativeSplunkClient {
    +__init__(base_url: str, token: str, verify: bool ∣ str, timeout: int, http: httpx.Client ∣ None)
    +search(req: LogSearchRequest) LogSearchResult
  }
  class splunk_client_py {
    <<module>>
    -_event(item: dict, m: dict) LogEvent
    -_split_terms(terms: str) list‹str›
  }
  class LogService {
    +__init__(routes: SplunkRouteRegistry, client: SplunkClient, max_range_days: int, default_earliest: str, default_latest: str, max_events: int, now_fn)
    +describe_routes() str
    +search(route: str, terms: str, earliest: str ∣ None, latest: str ∣ None, filter_spl: str ∣ None, max_events: int) str
  }
  class Bm25 {
    +__init__(docs: list‹list‹str››, k1: float, b: float)
    +scores(query: list‹str›) list‹float›
  }
  class search_py {
    <<module>>
    +tokenize(text: str) list‹str›
  }
  class KnowledgeFormatError {
    <<exception>>
  }
  class KnowledgeStore {
    +__init__(root: Path, masker: Callable‹‹str›, str› ∣ None)
    +save(entry: KnowledgeEntry) str
    -_files() list‹Path›
    +all() list‹KnowledgeEntry›
    +get(entry_id: str) KnowledgeEntry ∣ None
    +search(query: str, systems: list‹str› ∣ None, limit: int, include_inactive: bool) list‹tuple‹KnowledgeEntry, float››
    +validate_all() list‹str›
    +search_report(query: str, systems: list‹str› ∣ None, limit: int, commit_of: Callable‹‹str›, str ∣ None›) str
  }
  class store_py {
    <<module>>
    +parse_entry(text: str, fallback_id: str) KnowledgeEntry
    +render_entry(e: KnowledgeEntry) str
    +new_note(title: str, content: str, systems: list‹str›, tags: list‹str›, evidence: list‹dict›, author: str) KnowledgeEntry
  }
  class MaskRule {
    <<data>>
    +name: str
    +pattern: re.Pattern
    +replacement: str
  }
  class Masker {
    +__init__(rules_file: Path ∣ None)
    +rules: list‹MaskRule›
    -_reload_if_changed() None
    +__call__(text: str) str
    +apply(text: str) str
  }
  class masking_py {
    <<module>>
    -_cells(line: str) list‹str›
    -_unwrap(cell: str) str
    +parse_rules(markdown: str) tuple‹list‹MaskRule›, list‹str››
  }
  DbQueryClient <|.. MockDbQueryClient
  DbQueryClient <|.. HttpDbQueryClient
  SqlService --> DbQueryClient : client
  SqlService ..> sql_service_py : format_table
  HttpDbQueryClient ..> http_template_py : render/json_path
  SplunkClient <|.. MockSplunkClient
  SplunkClient <|.. RelaySplunkClient
  SplunkClient <|.. NativeSplunkClient
  LogService --> SplunkRouteRegistry : routes
  LogService --> SplunkClient : client
  LogService ..> spl_guard_py : build_spl/check_range
  LogService ..> LogSearchRequest
  SplunkClient ..> LogSearchRequest
  RelaySplunkClient ..> http_template_py
  KnowledgeStore ..> Bm25
  KnowledgeStore ..> store_py : parse_entry/render_entry
  Masker *-- MaskRule
  Masker ..> masking_py : parse_rules
  spl_guard_py ..> SplGuardError
```

## 5. agent · interfaces — LangChain 배선, 도구, 미들웨어, CLI/REST

LangChain 의존은 agent/ 에만 존재. tools.py 의 12개 도구는 services 를 얇게 감싼다.

```mermaid
classDiagram
  direction LR
  class llm_py {
    <<module>>
    +make_chat_model(profile: LlmProfile, env: Mapping‹str, str› ∣ None, http_client) BaseChatModel
    +result_budget_chars(profile: LlmProfile, agent: AgentSettings) int
  }
  class prompts_py {
    <<module>>
    +build_system_prompt(catalog: str, now: datetime) str
  }
  class NoArgs {
    <<data>>
  }
  class SearchCodeArgs {
    <<data>>
    +pattern: str
    +system: str ∣ None
    +repo: str ∣ None
    +path_glob: str ∣ None
    +regex: bool
    +max_results: int
  }
  class FindSymbolArgs {
    <<data>>
    +name: str
    +kind: str ∣ None
    +system: str ∣ None
    +repo: str ∣ None
    +max_results: int
  }
  class ReadFileArgs {
    <<data>>
    +repo: str
    +path: str
    +start_line: int
    +end_line: int ∣ None
  }
  class FindUsagesArgs {
    <<data>>
    +name: str
    +system: str ∣ None
    +repo: str ∣ None
    +max_results: int
  }
  class FindLogOriginArgs {
    <<data>>
    +log_text: str
    +system: str ∣ None
    +max_results: int
  }
  class FindSqlArgs {
    <<data>>
    +keyword: str
    +system: str ∣ None
    +repo: str ∣ None
    +max_results: int
  }
  class FindTablesArgs {
    <<data>>
    +keyword: str
    +system: str ∣ None
  }
  class RunSqlArgs {
    <<data>>
    +query_id: str
    +fragments: list‹str›
    +params: dict‹str, Any›
    +max_rows: int
  }
  class SearchLogsArgs {
    <<data>>
    +route: str
    +terms: str
    +earliest: str ∣ None
    +latest: str ∣ None
    +filter_spl: str ∣ None
    +max_events: int
  }
  class SearchKnowledgeArgs {
    <<data>>
    +query: str
    +system: str ∣ None
    +max_results: int
  }
  class EvidenceArg {
    <<data>>
    +kind: str
    +ref: str
    +detail: str
  }
  class SaveNoteArgs {
    <<data>>
    +title: str
    +content: str
    +systems: list‹str›
    +tags: list‹str›
    +evidence: list‹EvidenceArg›
  }
  class tools_py {
    <<module>>
    -_safe(fn: Callable‹..., str›) Callable‹..., str›
    +system_catalog(svc: Services, detailed: bool) str
    -_fmt_symbol(s: Symbol) str
    -_enclosing(svc: Services, repo: str, path: str, line: int, cache: dict) str
    +build_tools(svc: Services) list‹BaseTool›
  }
  class RunContext {
    <<data>>
    +trace: list‹ToolTrace›
    +tool_outputs: list‹tuple‹str, dict, str››
    +on_tool: Callable‹‹ToolTrace›, None› ∣ None
    +forced_final: bool
  }
  class AuditTraceMiddleware {
    <<middleware>>
    +wrap_tool_call(request: ToolCallRequest, handler)
  }
  class ToolBudgetMiddleware {
    <<middleware>>
    +__init__(budget_chars: int, masker: Callable‹‹str›, str› ∣ None)
    +wrap_tool_call(request: ToolCallRequest, handler)
  }
  class FinalAnswerGuardMiddleware {
    <<middleware>>
    +__init__(max_model_calls: int)
    +wrap_model_call(request: ModelRequest, handler)
  }
  class middleware_py {
    <<module>>
    -_content_text(msg: ToolMessage) str
    -_run_model_calls(request: ModelRequest) int
    +extract_text(msg: Any) str
  }
  class builder_py {
    <<module>>
    +build_agent(svc: Services, model: BaseChatModel, profile: LlmProfile, checkpointer, summarizer: BaseChatModel ∣ None, now: datetime ∣ None)
  }
  class AgentRunError {
    <<exception>>
  }
  class AskResult {
    <<data>>
    +answer: str
    +session_id: str
    +profile: str
    +evidence: list‹Evidence›
    +tool_trace: list‹ToolTrace›
    +knowledge_id: str ∣ None
    +usage: dict
    +forced_final: bool
    +to_dict() dict
  }
  class AgentRunner {
    +__init__(svc: Services, model_factory: Callable‹‹LlmProfile›, BaseChatModel›…, checkpointer)
    +session_owner(session_id: str) str ∣ None
    -_claim(session_id: str, user: str) None
    -_agent(profile_name: str)
    +ask(question: str, profile: str ∣ None, session_id: str ∣ None, user: str, on_tool: Callable‹‹ToolTrace›, None› ∣ None) AskResult
    +history(session_id: str, user: str ∣ None) list‹dict›
    -_evidence(answer: str, ctx: RunContext) list‹Evidence›
    -_systems_touched(ctx_trace: list‹ToolTrace›) list‹str›
    -_save_knowledge(question: str, r: AskResult, model: str) str ∣ None
    -_audit(user: str, question: str, r: AskResult) None
  }
  class runner_py {
    <<module>>
    -_since_last_human(msgs: list) list
    -_sum_usage(msgs: list) dict
  }
  class bootstrap_py {
    <<module>>
    +load_env_file(path: Path ∣ str ∣ None) dict‹str, str›
    +bootstrap(config: str ∣ None, env_file: str ∣ None)
    +parse_api_keys(raw: str ∣ None) dict‹str, str›
  }
  class AskRequest {
    <<data>>
    +question: str
    +profile: str ∣ None
    +session_id: str ∣ None
  }
  class SyncRequest {
    <<data>>
    +system: str ∣ None
    +repo: str ∣ None
    +force: bool
  }
  class api_py {
    <<module>>
    +create_api(svc: Services, runner, env: dict ∣ None) FastAPI
  }
  class cli_py {
    <<module>>
    -_global(config: Optional‹str›, env_file: Optional‹str›)
    -_services()
    -_runner()
    +sync(system: Optional‹str›, repo: Optional‹str›, force: bool, no_fetch: bool, report: bool)
    +ask(question: str, profile: Optional‹str›, session: Optional‹str›, show_trace: bool, as_json: bool)
    +chat(profile: Optional‹str›)
    +systems()
    +routes()
    +knowledge_validate()
    +knowledge_list(query: Optional‹str›, limit: int)
    +knowledge_show(entry_id: str)
    +doctor(profile: Optional‹str›, db_query_id: Optional‹str›, skip_llm: bool)
    +serve(host: str, port: int)
    +main()
  }
  AgentRunner ..> builder_py : build_agent()
  AgentRunner ..> llm_py : make_chat_model()
  AgentRunner ..> AskResult
  AgentRunner ..> AgentRunError
  AgentRunner ..> RunContext
  builder_py ..> tools_py : build_tools()
  builder_py ..> AuditTraceMiddleware
  builder_py ..> ToolBudgetMiddleware
  builder_py ..> FinalAnswerGuardMiddleware
  builder_py ..> prompts_py : build_system_prompt()
  AuditTraceMiddleware ..> RunContext
  FinalAnswerGuardMiddleware ..> RunContext
  tools_py ..> SearchCodeArgs
  tools_py ..> RunSqlArgs
  tools_py ..> SearchLogsArgs
  api_py ..> AgentRunner
  api_py ..> AskRequest
  api_py ..> SyncRequest
  cli_py ..> AgentRunner
  cli_py ..> bootstrap_py : bootstrap()
  api_py ..> bootstrap_py : parse_api_keys()
```

### 5-1. LLM 노출 도구 (agent/tools.py `build_tools` 내부 함수 → StructuredTool)

| 도구 | 시그니처 | 위임 대상 |
|---|---|---|
| `list_systems` | `list_systems() → str` | tools.system_catalog, LogService.describe_routes |
| `search_code` | `search_code(pattern: str, system: str ∣ None, repo: str ∣ None, path_glob: str ∣ None, regex: bool, max_results: int) → str` | CodeSearcher.search |
| `find_symbol` | `find_symbol(name: str, kind: str ∣ None, system: str ∣ None, repo: str ∣ None, max_results: int) → str` | CodeIndexStore.find_symbols |
| `read_file` | `read_file(repo: str, path: str, start_line: int, end_line: int ∣ None) → str` | CodeSearcher.read_file |
| `find_usages` | `find_usages(name: str, system: str ∣ None, repo: str ∣ None, max_results: int) → str` | CodeIndexStore.find_symbols + CodeSearcher.find_usages |
| `find_log_origin` | `find_log_origin(log_text: str, system: str ∣ None, max_results: int) → str` | CodeSearcher.find_log_origin |
| `find_sql` | `find_sql(keyword: str, system: str ∣ None, repo: str ∣ None, max_results: int) → str` | SqlService.find_sql |
| `find_tables` | `find_tables(keyword: str, system: str ∣ None) → str` | SqlService.find_tables |
| `run_sql` | `run_sql(query_id: str, fragments: list‹str› ∣ None, params: dict‹str, Any› ∣ None, max_rows: int) → str` | SqlService.run |
| `search_logs` | `search_logs(route: str, terms: str, earliest: str ∣ None, latest: str ∣ None, filter_spl: str ∣ None, max_events: int) → str` | LogService.search |
| `search_knowledge` | `search_knowledge(query: str, system: str ∣ None, max_results: int) → str` | KnowledgeStore.search_report |
| `save_knowledge_note` | `save_knowledge_note(title: str, content: str, systems: list‹str› ∣ None, tags: list‹str› ∣ None, evidence: list‹dict› ∣ None) → str` | KnowledgeStore.save |


## 6. 시퀀스 — 질문 1건 처리 (`AgentRunner.ask`)

```mermaid
sequenceDiagram
  autonumber
  actor U as 사용자 (CLI/REST)
  participant R as AgentRunner
  participant G as LangGraph Agent<br/>(create_agent)
  participant MW as Middleware 체인
  participant L as LLM (ChatOpenAI)
  participant T as Tools
  participant S as services
  participant K as KnowledgeStore
  U->>R: ask(question, profile, session_id)
  R->>R: settings.profile() / _agent(profile) 캐시
  R->>G: invoke({messages:[Human]}, thread_id=session_id, context=RunContext)
  loop LLM 이 답을 낼 때까지 (최대 max_model_calls)
    G->>MW: wrap_model_call
    MW->>MW: FinalAnswerGuard: 한도-1 이면 tools=[] + 최종답변 지시
    MW->>MW: Summarization: 컨텍스트 70% 초과 시 이전 대화 요약
    MW->>L: messages + tools 스키마
    L-->>G: AIMessage(tool_calls | 답변)
    opt tool_calls 존재
      G->>MW: wrap_tool_call
      MW->>T: tool(args)  (Audit → Budget → 실행)
      T->>S: 서비스 호출 (search / find_sql / run_sql / search_logs ...)
      S-->>T: 텍스트 결과 (실패 시 "ERROR: ...")
      T-->>MW: ToolMessage
      MW->>MW: Budget: 마스킹 → 예산 초과 시 절단 + 재조회 안내
      MW->>MW: Audit: ToolTrace 기록, on_tool 콜백
      MW-->>G: ToolMessage
    end
  end
  G-->>R: state.messages
  R->>R: 최종 답변 추출, usage 합산, 근거(Evidence) 추출(인용 + run_sql/search_logs/read_file)
  R->>K: save(KnowledgeEntry qa) — 마스킹 후 Markdown 저장
  R->>R: _audit() → data/audit/YYYY-MM-DD.jsonl
  R-->>U: AskResult(answer, evidence, tool_trace, knowledge_id, usage)
```

## 7. 시퀀스 — 소스 동기화·인덱싱 (`sync_and_index`)

```mermaid
sequenceDiagram
  autonumber
  participant C as cli sync / POST /v1/admin/sync
  participant A as app.sync_and_index
  participant RM as RepoManager
  participant IX as CodeIndexStore
  participant SI as SymbolIndexer
  participant SE as SqlExtractor
  C->>A: sync_and_index(svc, system, repo, force)
  A->>A: _SyncLock 획득 (중복 실행 방지)
  loop 대상 repo
    A->>RM: sync(RepoConfig) — git clone --depth 1 / fetch + reset
    RM-->>A: SyncResult(commit)
    A->>IX: repo_commit(repo)
    alt 커밋 동일 & !force
      A-->>C: 변경없음
    else 변경됨
      loop 소스 파일 (iter_source_files)
        A->>A: read_text (UTF-8 → CP949)
        A->>SI: extract(repo, path, text) → Symbol[]
        A->>SE: extract(repo, path, text, symbols) → SqlQuery[]
      end
      A->>IX: replace_repo(repo, commit, symbols, queries)
      A->>IX: stats(repo)
    end
  end
  A-->>C: RepoIndexReport[]
```

## 8. 시퀀스 — 소스 SQL 실행 (`run_sql` → `SqlService.run`)

```mermaid
sequenceDiagram
  autonumber
  participant T as tool run_sql
  participant Q as SqlService
  participant IX as CodeIndexStore
  participant X as sql_extractor.assemble
  participant D as DbQueryClient (Mock/Http)
  T->>Q: run(query_id, fragment_ids, params, max_rows)
  Q->>IX: get_sql(query_id) (줄 이동 시 hash 로 재탐색)
  alt 없음 / 실행불가(DML, unsafe base)
    Q-->>T: ERROR + 테이블명·SQL 원문
  end
  Q->>X: assemble(query, fragment_ids)
  X-->>Q: (sql_text, required_binds) / ValueError(unsafe·미존재 조각)
  Q->>Q: _normalize_params → 누락 바인드 있으면 실행 안 함
  Q->>D: execute(DbQueryRequest(datasource, query_id, sql_text, params, max_rows))
  D-->>Q: DbQueryResult(columns, rows, truncated, error)
  Q-->>T: 실행 SQL + params + 결과 표(format_table)
```

## 9. 시퀀스 — 로그 검색 (`search_logs` → `LogService.search`)

```mermaid
sequenceDiagram
  autonumber
  participant T as tool search_logs
  participant LS as LogService
  participant RR as SplunkRouteRegistry
  participant G as spl_guard
  participant SC as SplunkClient (Mock/Relay/Native)
  T->>LS: search(route, terms, earliest, latest, filter_spl, max_events)
  LS->>RR: get(route)
  LS->>G: check_range(earliest, latest, max_range_days)
  LS->>G: build_spl(route, terms, filter_spl) — index/host/source 강제, 명령 화이트리스트
  G-->>LS: "search index=.. (host=..) (source=..) (terms) | filter | head N"
  LS->>SC: search(LogSearchRequest)
  SC-->>LS: LogSearchResult(events | error)
  LS-->>T: 기간 · SPL · 이벤트 목록 (또는 stats 결과)
```
