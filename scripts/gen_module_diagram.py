"""docs/MODULE_DIAGRAM.md 생성기.

클래스·메서드 시그니처는 src/sysexplorer 소스를 AST 로 읽어 자동 생성하므로 코드와 항상 일치한다.
관계선과 시퀀스 다이어그램은 아래 상수로 관리한다 (구조가 바뀌면 함께 수정).

사용: python scripts/gen_module_diagram.py
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "sysexplorer"
OUT = ROOT / "docs" / "MODULE_DIAGRAM.md"

# (제목, 설명, 모듈 목록, 관계선)
GROUPS = [
    ("1. 도메인 모델", "모든 계층이 공유하는 순수 데이터 모델 (Spring 전환 시 Java record).",
     ["domain/models.py"],
     ["SqlQuery *-- SqlFragment : fragments", "KnowledgeEntry *-- Evidence : evidence",
      "KnowledgeEntry *-- ToolTrace : tool_trace", "SystemConfig *-- RepoConfig : repos",
      "LogSearchResult *-- LogEvent : events"]),
    ("2. 설정 · 조립 (config.py / app.py)", "설정 로드와 Composition Root. Services 가 모든 서비스 인스턴스를 보유한다.",
     ["config.py", "app.py"],
     ["Settings *-- LlmSettings", "Settings *-- AgentSettings", "Settings *-- PathSettings", "Settings *-- AdapterSettings",
      "Settings *-- DbApiSettings", "Settings *-- SplunkSettings", "Settings *-- MaskingSettings", "Settings *-- ApiSettings",
      "LlmSettings *-- LlmProfile", "SplunkSettings *-- HttpTemplate : relay", "HttpTemplate <|-- DbApiSettings",
      "app_py ..> Services : build_services()", "app_py ..> RepoIndexReport : sync_and_index()", "app_py ..> _SyncLock"]),
    ("3. services/code — 소스 동기화 · 인덱싱 · 검색 · SQL 추출", "Git clone/pull, 정규식 심볼 인덱스, SQL 문자열 추출, SQLite 카탈로그, 텍스트 검색.",
     ["services/code/repo_manager.py", "services/code/text_io.py", "services/code/symbol_indexer.py",
      "services/code/sql_extractor.py", "services/code/index_store.py", "services/code/code_search.py"],
     ["RepoManager ..> SyncResult : sync()", "SqlExtractor ..> Tok : tokenize()", "SqlExtractor ..> _Building",
      "SqlExtractor ..> _Part", "SqlExtractor ..> sql_extractor_py : sql_hash/extract_tables/extract_binds",
      "SymbolIndexer ..> symbol_indexer_py : find_block_end", "CodeSearcher ..> text_io_py : read_text/iter_source_files",
      "CodeSearcher ..> code_search_py : log_fragments/route_pattern"]),
    ("4. services/db · logs · knowledge · masking", "DB 조회 API(규격 미정 → 템플릿), Splunk(라우트 강제 + SPL 가드), 지식 저장소, 마스킹.",
     ["services/http_template.py", "services/db/client.py", "services/db/sql_service.py",
      "services/logs/routes.py", "services/logs/spl_guard.py", "services/logs/splunk_client.py", "services/logs/log_service.py",
      "services/knowledge/search.py", "services/knowledge/store.py", "services/masking.py"],
     ["DbQueryClient <|.. MockDbQueryClient", "DbQueryClient <|.. HttpDbQueryClient",
      "SqlService --> DbQueryClient : client", "SqlService ..> sql_service_py : format_table",
      "HttpDbQueryClient ..> http_template_py : render/json_path",
      "SplunkClient <|.. MockSplunkClient", "SplunkClient <|.. RelaySplunkClient", "SplunkClient <|.. NativeSplunkClient",
      "LogService --> SplunkRouteRegistry : routes", "LogService --> SplunkClient : client",
      "LogService ..> spl_guard_py : build_spl/check_range", "LogService ..> LogSearchRequest",
      "SplunkClient ..> LogSearchRequest", "RelaySplunkClient ..> http_template_py",
      "KnowledgeStore ..> Bm25", "KnowledgeStore ..> store_py : parse_entry/render_entry",
      "Masker *-- MaskRule", "Masker ..> masking_py : parse_rules", "spl_guard_py ..> SplGuardError"]),
    ("5. agent · interfaces — LangChain 배선, 도구, 미들웨어, CLI/REST", "LangChain 의존은 agent/ 에만 존재. tools.py 의 12개 도구는 services 를 얇게 감싼다.",
     ["agent/llm.py", "agent/prompts.py", "agent/tools.py", "agent/middleware.py", "agent/builder.py", "agent/runner.py",
      "interfaces/bootstrap.py", "interfaces/api.py", "interfaces/cli.py"],
     ["AgentRunner ..> builder_py : build_agent()", "AgentRunner ..> llm_py : make_chat_model()", "AgentRunner ..> AskResult",
      "AgentRunner ..> AgentRunError", "AgentRunner ..> RunContext",
      "builder_py ..> tools_py : build_tools()", "builder_py ..> AuditTraceMiddleware", "builder_py ..> ToolBudgetMiddleware",
      "builder_py ..> FinalAnswerGuardMiddleware", "builder_py ..> prompts_py : build_system_prompt()",
      "AuditTraceMiddleware ..> RunContext", "FinalAnswerGuardMiddleware ..> RunContext",
      "tools_py ..> SearchCodeArgs", "tools_py ..> RunSqlArgs", "tools_py ..> SearchLogsArgs",
      "api_py ..> AgentRunner", "api_py ..> AskRequest", "api_py ..> SyncRequest", "cli_py ..> AgentRunner",
      "cli_py ..> bootstrap_py : bootstrap()", "api_py ..> bootstrap_py : parse_api_keys()"]),
]

OVERVIEW = """```mermaid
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
```"""

SEQUENCES = r"""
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
"""


def _ann(node: ast.AST | None) -> str:
    if node is None:
        return ""
    s = ast.unparse(node).replace("'", "").replace('"', "")
    s = s.replace("[", "‹").replace("]", "›").replace("|", "∣").replace("{", "(").replace("}", ")")
    return s if len(s) <= 40 else s[:37] + "…"


def _args(fn: ast.FunctionDef) -> str:
    a = fn.args
    names = []
    params = a.posonlyargs + a.args
    for p in params:
        if p.arg in ("self", "cls"):
            continue
        names.append(f"{p.arg}: {_ann(p.annotation)}" if p.annotation is not None else p.arg)
    if a.vararg:
        names.append("*" + a.vararg.arg)
    for p in a.kwonlyargs:
        names.append(f"{p.arg}: {_ann(p.annotation)}" if p.annotation is not None else p.arg)
    if a.kwarg:
        names.append("**" + a.kwarg.arg)
    return ", ".join(names)


def _vis(name: str) -> str:
    return "-" if name.startswith("_") and not name.startswith("__") else "+"


def _class_block(cls: ast.ClassDef) -> list[str]:
    lines = []
    bases = [ast.unparse(b) for b in cls.bases]
    stereo = None
    if "Protocol" in bases:
        stereo = "interface"
    elif "BaseModel" in bases or any(isinstance(d, ast.Name) and d.id == "dataclass" or
                                     (isinstance(d, ast.Call) and getattr(d.func, "id", "") == "dataclass")
                                     for d in cls.decorator_list):
        stereo = "data"
    elif "AgentMiddleware" in bases:
        stereo = "middleware"
    elif any(b in ("ValueError", "RuntimeError", "Exception") for b in bases):
        stereo = "exception"
    lines.append(f"  class {cls.name} {{")
    if stereo:
        lines.append(f"    <<{stereo}>>")
    for item in cls.body:
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            lines.append(f"    {_vis(item.target.id)}{item.target.id}: {_ann(item.annotation)}")
    for item in cls.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if item.name.startswith("__") and item.name != "__init__" and item.name != "__call__":
                continue
            ret = _ann(item.returns)
            static = "$" if any(getattr(d, "id", "") == "staticmethod" for d in item.decorator_list) else ""
            prop = any(getattr(d, "id", "") == "property" for d in item.decorator_list)
            if prop:
                lines.append(f"    {_vis(item.name)}{item.name}: {ret}")
            else:
                lines.append(f"    {_vis(item.name)}{item.name}({_args(item)}){static} {ret}".rstrip())
    lines.append("  }")
    return lines


def _module_block(rel: str, tree: ast.Module) -> list[str]:
    funcs = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    if not funcs:
        return []
    mod_id = Path(rel).stem + "_py"
    lines = [f"  class {mod_id} {{", "    <<module>>"]
    for f in funcs:
        lines.append(f"    {_vis(f.name)}{f.name}({_args(f)}) {_ann(f.returns)}".rstrip())
    lines.append("  }")
    return lines


def _inner_functions(tree: ast.Module, outer: str) -> list[ast.FunctionDef]:
    for n in tree.body:
        if isinstance(n, ast.FunctionDef) and n.name == outer:
            return [x for x in n.body if isinstance(x, ast.FunctionDef)]
    return []


def build() -> str:
    out = [
        "# sysexplorer 모듈 다이어그램 (method level)",
        "",
        "> 이 문서는 `python scripts/gen_module_diagram.py` 로 생성됩니다. 클래스·메서드 시그니처는 소스(AST)에서 자동 추출되어 코드와 일치합니다.",
        "> 표기: `+` public, `-` private(`_` 접두), `$` static, `‹›` 제네릭 타입, `<<interface>>` Protocol, `<<data>>` dataclass/pydantic,",
        "> `<<module>>` 모듈 수준 함수 묶음. 관계: `*--` 구성, `-->` 보유/사용, `..>` 의존(호출·생성), `<|--` 상속, `<|..` 구현.",
        "",
        "## 0. 전체 구조",
        "",
        OVERVIEW,
        "",
    ]
    for title, desc, modules, relations in GROUPS:
        out += [f"## {title}", "", desc, "", "```mermaid", "classDiagram", "  direction LR"]
        for rel in modules:
            tree = ast.parse((SRC / rel).read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    out += _class_block(node)
            out += _module_block(rel, tree)
        out += [f"  {r}" for r in relations]
        out += ["```", ""]
        if "agent/tools.py" in modules:
            tree = ast.parse((SRC / "agent/tools.py").read_text(encoding="utf-8"))
            tools = _inner_functions(tree, "build_tools")
            out += ["### 5-1. LLM 노출 도구 (agent/tools.py `build_tools` 내부 함수 → StructuredTool)", "",
                    "| 도구 | 시그니처 | 위임 대상 |", "|---|---|---|"]
            target = {
                "list_systems": "tools.system_catalog, LogService.describe_routes",
                "search_code": "CodeSearcher.search", "find_symbol": "CodeIndexStore.find_symbols",
                "read_file": "CodeSearcher.read_file", "find_usages": "CodeIndexStore.find_symbols + CodeSearcher.find_usages",
                "find_log_origin": "CodeSearcher.find_log_origin", "find_sql": "SqlService.find_sql",
                "find_tables": "SqlService.find_tables", "run_sql": "SqlService.run", "search_logs": "LogService.search",
                "search_knowledge": "KnowledgeStore.search_report", "save_knowledge_note": "KnowledgeStore.save",
            }
            for f in tools:
                out.append(f"| `{f.name}` | `{f.name}({_args(f)}) → {_ann(f.returns)}` | {target.get(f.name, '-')} |")
            out.append("")
    out.append(SEQUENCES)
    return "\n".join(out)


HTML = """<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><title>sysexplorer 모듈 다이어그램</title>
<style>body{{font-family:'Malgun Gothic',sans-serif;max-width:1600px;margin:24px auto;padding:0 16px;color:#222}}
h1,h2,h3{{border-bottom:1px solid #ddd;padding-bottom:4px}} pre.mermaid{{background:#fff;border:1px solid #eee;padding:8px;overflow:auto}}
table{{border-collapse:collapse}} td,th{{border:1px solid #ccc;padding:4px 8px;font-size:13px}} code{{background:#f4f4f4}}
#err{{color:#b00;white-space:pre-wrap}}</style></head><body>
<p>Mermaid 렌더링에 인터넷(jsdelivr)이 필요합니다. 사내망에서 막히면 <code>MERMAID_JS</code> 경로를 사내 배포본으로 바꾸거나 MODULE_DIAGRAM.md 를 GitHub/VS Code 에서 보세요.</p>
<div id="err"></div>
{body}
<script type="module">
const MERMAID_JS = "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
const {{ default: mermaid }} = await import(MERMAID_JS);
mermaid.initialize({{ startOnLoad: false, securityLevel: "strict", maxTextSize: 200000, class: {{ useMaxWidth: false }} }});
const errs = [];
for (const el of document.querySelectorAll("pre.mermaid")) {{
  try {{ await mermaid.run({{ nodes: [el] }}); }} catch (e) {{ errs.push(String(e)); }}
}}
document.getElementById("err").textContent = errs.join("\\n");
window.__mermaidErrors = errs; window.__mermaidDone = true;
</script></body></html>"""


def to_html(md: str) -> str:
    import html
    import re

    parts = []
    for i, chunk in enumerate(re.split(r"```mermaid\n(.*?)```", md, flags=re.S)):
        if i % 2 == 1:
            parts.append(f'<pre class="mermaid">{html.escape(chunk)}</pre>')
            continue
        for line in chunk.splitlines():
            if line.startswith("|"):
                cells = [c.strip() for c in line.strip("|").split("|")]
                if all(set(c) <= set("-:") for c in cells):
                    continue
                parts.append("<table><tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in cells) + "</tr></table>")
            elif line.startswith("#"):
                level = len(line) - len(line.lstrip("#"))
                parts.append(f"<h{level}>{html.escape(line.lstrip('# '))}</h{level}>")
            elif line.strip():
                parts.append(f"<p>{html.escape(line.lstrip('> '))}</p>")
    return HTML.format(body="\n".join(parts))


if __name__ == "__main__":
    md = build()
    OUT.write_text(md, encoding="utf-8")
    OUT.with_suffix(".html").write_text(to_html(md), encoding="utf-8")
    print(f"written {OUT} (+ .html)")
