"""LLM 에 노출되는 도구 (얇은 래퍼). 실제 로직은 services/ 에 있다.

Spring 전환 시: 각 함수 → @Tool 메서드, *Args 모델 → Java record.
모든 도구는 str 을 반환하며 실패도 'ERROR: ...' 문자열로 돌려 LLM 이 스스로 경로를 수정하게 한다.
"""
from __future__ import annotations

import functools
from typing import Any, Callable

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from sysexplorer.app import Services
from sysexplorer.domain.models import Symbol
from sysexplorer.services.knowledge.store import new_note

SYMBOL_KINDS = "class, interface, method, property, screen, xaml_handler, api_route, vue_method, ui_route"


# ============================================================================ 인자 스키마

class NoArgs(BaseModel):
    pass


class SearchCodeArgs(BaseModel):
    pattern: str = Field(description="검색할 문자열(기본: 대소문자 무시 부분일치). regex=true 면 정규식")
    system: str | None = Field(None, description="시스템 이름으로 범위 제한 (list_systems 참고)")
    repo: str | None = Field(None, description="repo 이름으로 범위 제한")
    path_glob: str | None = Field(None, description="파일 경로 glob. 예: *.xaml, *Dao.java, src/views/*")
    regex: bool = Field(False, description="pattern 을 정규식으로 해석")
    max_results: int = Field(30, ge=1, le=200)


class FindSymbolArgs(BaseModel):
    name: str = Field(description="심볼 이름 또는 일부 (클래스/메서드/화면 이름, API 경로, 화면 타이틀 등)")
    kind: str | None = Field(None, description=f"종류 필터: {SYMBOL_KINDS}")
    system: str | None = None
    repo: str | None = None
    max_results: int = Field(20, ge=1, le=100)


class ReadFileArgs(BaseModel):
    repo: str = Field(description="repo 이름")
    path: str = Field(description="repo 기준 상대 경로 (검색 결과의 경로 그대로)")
    start_line: int = Field(1, ge=1)
    end_line: int | None = Field(None, description="끝 줄 (최대 400줄씩)")


class FindUsagesArgs(BaseModel):
    name: str = Field(description="메서드/클래스/필드 이름 또는 API 경로(/api/... 형식, {param} 허용)")
    system: str | None = None
    repo: str | None = None
    max_results: int = Field(30, ge=1, le=200)


class FindLogOriginArgs(BaseModel):
    log_text: str = Field(description="사용자가 본 로그 한 줄 원문 (시각/레벨/ID 포함 그대로 붙여도 됨)")
    system: str | None = None
    max_results: int = Field(10, ge=1, le=50)


class FindSqlArgs(BaseModel):
    keyword: str = Field(description="테이블명, 컬럼명, 메서드명, 파일명 일부")
    system: str | None = None
    repo: str | None = None
    max_results: int = Field(20, ge=1, le=100)


class FindTablesArgs(BaseModel):
    keyword: str = Field(description="테이블명 일부. 예: HIST, LOG, ORDER")
    system: str | None = None


class RunSqlArgs(BaseModel):
    query_id: str = Field(description="find_sql 결과의 query_id")
    fragments: list[str] = Field(default_factory=list, description="포함할 conditional 조각 id 목록. 예: [\"f2\"]. base/always 는 자동 포함")
    params: dict[str, Any] = Field(default_factory=dict, description="바인드 변수 값. 예: {\"orderNo\": \"O1\"}. 위치 바인드는 {\"1\": 값}. 날짜는 문자열")
    max_rows: int = Field(100, ge=1, le=1000)


class SearchLogsArgs(BaseModel):
    route: str = Field(description="Splunk 라우트 이름 (list_systems 의 log_routes)")
    terms: str = Field("", description="검색어 (공백=AND, 따옴표로 구문). index/host/source/파이프 사용 불가")
    earliest: str | None = Field(None, description="시작 시각. 예: -24h, -7d@d, 2026-12-10T09:00:00 (기본 -24h)")
    latest: str | None = Field(None, description="끝 시각. 예: now, 2026-12-10T10:00:00 (기본 now)")
    filter_spl: str | None = Field(None, description="추가 파이프 명령. 예: stats count by host | sort -count")
    max_events: int = Field(50, ge=1, le=500)


class SearchKnowledgeArgs(BaseModel):
    query: str = Field(description="찾을 내용 (질문 문장 그대로 가능)")
    system: str | None = None
    max_results: int = Field(5, ge=1, le=20)


class EvidenceArg(BaseModel):
    kind: str = Field(description="code | sql | log | knowledge")
    ref: str = Field(description="code: repo:경로:줄 / sql: query_id / log: 라우트")
    detail: str = ""


class SaveNoteArgs(BaseModel):
    title: str
    content: str = Field(description="Markdown 본문. 확정된 사실과 근거를 간결하게")
    systems: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    evidence: list[EvidenceArg] = Field(default_factory=list)


# ============================================================================ 도구 구현

def _safe(fn: Callable[..., str]) -> Callable[..., str]:
    @functools.wraps(fn)
    def wrapper(*args, **kwargs) -> str:
        try:
            return fn(*args, **kwargs)
        except (ValueError, FileNotFoundError, KeyError) as e:
            return f"ERROR: {e}"
        except Exception as e:  # noqa: BLE001 - 도구 오류는 LLM 에게 문자열로 전달
            return f"ERROR: {type(e).__name__}: {e}"
    return wrapper


def system_catalog(svc: Services, detailed: bool = False) -> str:
    lines = []
    for s in svc.systems:
        routes = []
        for name in s.log_routes:
            r = svc.routes.get(name)
            routes.append(f"{name}({r.description})" if r and r.description else name + ("" if r else "[환경변수 미설정]"))
        lines.append(f"- {s.name}: {s.description} | DB {s.db_datasource or '-'} (Oracle {s.db_version or '?'}) | 로그 {', '.join(routes) or '-'}")
        for r in s.repos:
            if detailed:
                info = next((x for x in svc.index.repo_info() if x["repo"] == r.name), None)
                idx = f"인덱스 {(info['commit_id'] or '')[:12]} @ {info['indexed_at']}" if info else "미인덱싱(sync 필요)"
                lines.append(f"    - repo {r.name} [{r.stack}/{r.role}] {idx}")
            else:
                lines.append(f"    - repo {r.name} [{r.stack}/{r.role}]")
    return "\n".join(lines) or "(systems.yaml 에 시스템 없음)"


def _fmt_symbol(s: Symbol) -> str:
    owner = f" ({s.container})" if s.container else ""
    extra = f" | {s.extra}" if s.extra else ""
    span = f"{s.line}-{s.end_line}" if s.end_line != s.line else f"{s.line}"
    return f"- {s.kind} {s.name}{owner} — {s.repo}:{s.path}:{span}{extra}\n    {s.signature}"


def _enclosing(svc: Services, repo: str, path: str, line: int, cache: dict) -> str:
    key = (repo, path)
    if key not in cache:
        cache[key] = [s for s in svc.index.symbols_in_file(repo, path) if s.kind in ("method", "vue_method", "screen")]
    best = None
    for s in cache[key]:
        if s.line <= line <= s.end_line and (best is None or s.line >= best.line):
            best = s
    if not best:
        return ""
    return f"  [in {best.container + '.' if best.container else ''}{best.name}]"


def build_tools(svc: Services) -> list[BaseTool]:
    @_safe
    def list_systems() -> str:
        return ("시스템 / repo / DB / 로그 라우트\n" + system_catalog(svc, detailed=True)
                + "\n\nSplunk 라우트 상세:\n" + svc.logs.describe_routes())

    @_safe
    def search_code(pattern: str, system: str | None = None, repo: str | None = None, path_glob: str | None = None,
                    regex: bool = False, max_results: int = 30) -> str:
        hits, total = svc.searcher.search(pattern, svc.repos_for(system, repo), path_glob, regex, max_results)
        if not hits:
            return f"'{pattern}' 검색 결과 없음."
        head = f"{len(hits)}건" + (f" (전체 {total}건 이상 중 일부 - 범위를 좁히세요)" if total > len(hits) else "")
        return head + "\n" + "\n".join(f"{h.ref()}: {h.text}" for h in hits)

    @_safe
    def find_symbol(name: str, kind: str | None = None, system: str | None = None, repo: str | None = None,
                    max_results: int = 20) -> str:
        syms = svc.index.find_symbols(name, kind, svc.repos_for(system, repo), max_results)
        if not syms:
            return f"'{name}' 심볼 없음. search_code 로 텍스트 검색을 시도하세요. (kind: {SYMBOL_KINDS})"
        return f"{len(syms)}건\n" + "\n".join(_fmt_symbol(s) for s in syms)

    @_safe
    def read_file(repo: str, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        lines, total = svc.searcher.read_file(repo, path, start_line, end_line)
        end = start_line + len(lines) - 1
        commit = svc.index.repo_commit(repo) or "-"
        head = f"{repo}:{path} ({start_line}-{end} / 전체 {total}줄, commit {commit[:12]})"
        more = f"\n... (이후 {total - end}줄 더 있음: start_line={end + 1})" if end < total else ""
        return head + "\n" + "\n".join(f"{start_line + i:>5}| {l}" for i, l in enumerate(lines)) + more

    @_safe
    def find_usages(name: str, system: str | None = None, repo: str | None = None, max_results: int = 30) -> str:
        repos = svc.repos_for(system, repo)
        defs = {(s.repo, s.path, s.line) for s in svc.index.find_symbols(name, None, repos, 200) if s.name == name}
        hits, _ = svc.searcher.find_usages(name, repos, max_results, exclude=defs)
        if not hits:
            return f"'{name}' 를 참조하는 곳을 찾지 못했습니다 (정의 위치 제외)."
        cache: dict = {}
        return f"참조 {len(hits)}건 (정의 제외, [in 소속메서드])\n" + "\n".join(
            f"{h.ref()}: {h.text}{_enclosing(svc, h.repo, h.path, h.line, cache)}" for h in hits)

    @_safe
    def find_log_origin(log_text: str, system: str | None = None, max_results: int = 10) -> str:
        ranked, frags = svc.searcher.find_log_origin(log_text, svc.repos_for(system, None), max_results)
        if not frags:
            return "로그에서 검색할 고정 문구를 찾지 못했습니다. 메시지 부분을 search_code 로 직접 검색하세요."
        if not ranked:
            return f"고정 문구 {frags[:5]} 로 코드를 찾지 못했습니다. 일부 단어로 search_code 를 시도하세요."
        cache: dict = {}
        out = [f"검색 문구: {frags[:6]}", "후보 (점수 순, 로거/예외 호출 줄 우선):"]
        for r in ranked:
            h = r["hit"]
            out.append(f"- {h.ref()}: {h.text}{_enclosing(svc, h.repo, h.path, h.line, cache)}\n    일치: {r['matched']}")
        return "\n".join(out)

    @_safe
    def find_sql(keyword: str, system: str | None = None, repo: str | None = None, max_results: int = 20) -> str:
        return svc.sql.find_sql(keyword, svc.repos_for(system, repo), max_results)

    @_safe
    def find_tables(keyword: str, system: str | None = None) -> str:
        return svc.sql.find_tables(keyword, svc.repos_for(system, None))

    @_safe
    def run_sql(query_id: str, fragments: list[str] | None = None, params: dict[str, Any] | None = None,
                max_rows: int = 100) -> str:
        return svc.sql.run(query_id, fragments or [], params or {}, max_rows)

    @_safe
    def search_logs(route: str, terms: str = "", earliest: str | None = None, latest: str | None = None,
                    filter_spl: str | None = None, max_events: int = 50) -> str:
        return svc.logs.search(route, terms, earliest, latest, filter_spl, max_events)

    @_safe
    def search_knowledge(query: str, system: str | None = None, max_results: int = 5) -> str:
        return svc.knowledge.search_report(query, [system] if system else None, max_results, svc.index.repo_commit)

    @_safe
    def save_knowledge_note(title: str, content: str, systems: list[str] | None = None, tags: list[str] | None = None,
                            evidence: list[dict] | None = None) -> str:
        if not svc.settings.agent.save_knowledge:
            return "지식 저장이 비활성화되어 있습니다 (agent.save_knowledge=false)."
        ev = [e.model_dump() if isinstance(e, BaseModel) else e for e in (evidence or [])]
        for e in ev:
            if e.get("kind") == "code" and not e.get("commit"):
                e["commit"] = svc.index.repo_commit(str(e.get("ref", "")).split(":", 1)[0])
        kid = svc.knowledge.save(new_note(title, content, systems or [], tags or [], ev, author="sysexplorer-agent"))
        return f"저장됨: {kid}"

    specs: list[tuple[Callable, type[BaseModel], str]] = [
        (list_systems, NoArgs, "시스템 목록, 각 시스템의 repo(기술스택/역할/인덱스 커밋), DB 데이터소스·Oracle 버전, Splunk 로그 라우트를 보여준다. 대상 시스템/repo/라우트 이름을 모를 때 사용."),
        (search_code, SearchCodeArgs, "소스코드 전체 텍스트 검색. 결과는 repo:경로:줄: 내용. 문자열·화면 문구·설정값·에러메시지 찾기에 사용."),
        (find_symbol, FindSymbolArgs, f"클래스/메서드/화면/API 경로 정의 위치 검색 (인덱스 기반). kind={SYMBOL_KINDS}. screen 은 XAML Window/UserControl, ASPX 페이지, Vue 컴포넌트(타이틀·바인딩·API 호출 포함)."),
        (read_file, ReadFileArgs, "파일 내용을 줄 번호와 함께 읽는다 (한 번에 최대 400줄)."),
        (find_usages, FindUsagesArgs, "메서드/클래스/API 경로를 참조(호출)하는 위치와 그 위치의 소속 메서드. 테이블→DAO→서비스→API→화면 역추적에 사용."),
        (find_log_origin, FindLogOriginArgs, "로그 한 줄 원문에서 가변부(시각·ID·숫자)를 제거한 고정 문구로, 그 로그를 출력한 소스 위치를 찾는다."),
        (find_sql, FindSqlArgs, "소스 코드 안의 SQL 을 테이블/컬럼/메서드명으로 찾는다. query_id, 위치, 소속 메서드, 바인드 변수, 동적 조각(fragment), 실행 가능 여부, SQL 원문을 반환."),
        (find_tables, FindTablesArgs, "소스 SQL 에 등장하는 테이블명을 키워드로 찾는다 (SELECT/DML 사용 수). 이력 테이블 후보 찾기 등에 사용."),
        (run_sql, RunSqlArgs, "find_sql 로 찾은 SELECT 쿼리를 DB API 로 실행한다. 소스의 SQL 조각 조합만 가능하며 바인드 변수 값이 모두 필요하다."),
        (search_logs, SearchLogsArgs, "Splunk 로그 검색. index/host/source 는 라우트로 자동 지정된다. 기간은 최대 7일."),
        (search_knowledge, SearchKnowledgeArgs, "과거 질문·답변과 저장된 사실 노트를 검색한다. 근거 코드가 바뀐 경우 경고가 붙는다."),
        (save_knowledge_note, SaveNoteArgs, "재사용 가치가 큰 확정된 사실(코드값 의미, 화면-API-테이블 매핑 등)을 지식 노트로 저장한다."),
    ]
    return [StructuredTool.from_function(func=f, name=f.__name__, description=d, args_schema=a) for f, a, d in specs]
