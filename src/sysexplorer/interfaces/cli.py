"""CLI: sysexplorer sync / ask / chat / systems / routes / knowledge / serve"""
from __future__ import annotations

import getpass
import json
import sys
from typing import Optional

import typer

from sysexplorer.interfaces.bootstrap import bootstrap

app = typer.Typer(add_completion=False, help="소스코드·DB·Splunk 로그 기반 시스템 탐색 Agent")
knowledge_app = typer.Typer(help="지식 문서 관리")
app.add_typer(knowledge_app, name="knowledge")

_state: dict = {}


@app.callback()
def _global(config: Optional[str] = typer.Option(None, "--config", "-c", help="settings.yaml 경로 (기본 ./config/settings.yaml)"),
            env_file: Optional[str] = typer.Option(None, "--env-file", help=".env 파일 경로 (기본 ./.env)")):
    _state["config"], _state["env_file"] = config, env_file
    for stream in (sys.stdout, sys.stderr):  # Windows 콘솔 한글 출력
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def _services():
    if "svc" not in _state:
        _state["svc"], _state["env"] = bootstrap(_state.get("config"), _state.get("env_file"))
    return _state["svc"]


def _runner():
    from sysexplorer.agent.runner import AgentRunner

    if "runner" not in _state:
        _state["runner"] = AgentRunner(_services())
    return _state["runner"]


@app.command()
def sync(system: Optional[str] = typer.Option(None, help="이 시스템의 repo 만"),
         repo: Optional[str] = typer.Option(None, help="이 repo 만"),
         force: bool = typer.Option(False, help="커밋이 같아도 재인덱싱"),
         no_fetch: bool = typer.Option(False, "--no-fetch", help="git fetch 없이 현재 파일로 인덱싱"),
         report: bool = typer.Option(False, help="추출 통계와 실패 파일 출력 (사내 추출 규칙 점검용)")):
    """GitHub repo clone/pull 후 심볼·SQL 인덱싱. 변경된 repo 만 재인덱싱."""
    from sysexplorer.app import sync_and_index

    reports = sync_and_index(_services(), system, repo, force=force, fetch=not no_fetch)
    for r in reports:
        status = "오류" if r.error else ("인덱싱" if r.changed else "변경없음")
        typer.echo(f"[{status}] {r.system}/{r.repo} commit={(r.commit or '-')[:12]} files={r.files} {r.elapsed_sec}s"
                   + (f" - {r.error}" if r.error else ""))
        if report:
            s = r.stats
            if s:
                typer.echo(f"    심볼 {s['symbols']} (화면 {s['screens']}, API {s['api_routes']}) | SQL {s['sql']} "
                           f"(SELECT {s['sql_select']}, 동적 {s['sql_dynamic']}, 실행불가 SELECT {s['sql_not_executable_select']}, "
                           f"추적불확실 {s['sql_uncertain']}) | 테이블 {s['tables']}")
            for f in r.failed_files[:30]:
                typer.echo(f"    실패: {f}")
    if any(r.error for r in reports):
        raise typer.Exit(1)


@app.command()
def ask(question: str = typer.Argument(..., help="질문"),
        profile: Optional[str] = typer.Option(None, "--profile", "-p", help="LLM 프로필 (settings.yaml llm.profiles)"),
        session: Optional[str] = typer.Option(None, "--session", "-s", help="이전 세션 id (후속 질문)"),
        show_trace: bool = typer.Option(False, "--show-trace", "-t", help="도구 호출 과정을 실시간 출력"),
        as_json: bool = typer.Option(False, "--json", help="결과를 JSON 으로 출력")):
    """질문 1건 실행."""
    on_tool = (lambda t: typer.echo(f"  · [{t.step}] {t.tool} {json.dumps(t.args, ensure_ascii=False)[:200]} "
                                    f"→ {t.result_chars:,}자 {t.elapsed_ms}ms{' 잘림' if t.truncated else ''}{' 오류' if t.error else ''}",
                                    err=True)) if show_trace else None
    from sysexplorer.agent.runner import AgentRunError

    try:
        res = _runner().ask(question, profile, session, user=getpass.getuser(), on_tool=on_tool)
    except (AgentRunError, ValueError, KeyError, PermissionError) as e:
        typer.echo(f"오류: {e}", err=True)
        raise typer.Exit(1) from e
    if as_json:
        typer.echo(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        return
    typer.echo(res.answer)
    typer.echo(f"\n-- session={res.session_id} profile={res.profile} 도구 {len(res.tool_trace)}회 "
               f"토큰 {res.usage.get('total_tokens', 0):,} 지식={res.knowledge_id or '-'}"
               + (" (호출 한도 도달)" if res.forced_final else ""), err=True)


@app.command()
def chat(profile: Optional[str] = typer.Option(None, "--profile", "-p")):
    """대화형 모드. /new 새 세션, /exit 종료."""
    runner = _runner()
    session = None
    typer.echo("sysexplorer 대화형 모드 (/new 새 세션, /exit 종료)")
    while True:
        try:
            q = input("\n질문> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not q:
            continue
        if q in ("/exit", "/quit"):
            break
        if q == "/new":
            session = None
            typer.echo("새 세션")
            continue
        from sysexplorer.agent.runner import AgentRunError

        try:
            res = runner.ask(q, profile, session, user=getpass.getuser(),
                             on_tool=lambda t: typer.echo(f"  · {t.tool} {json.dumps(t.args, ensure_ascii=False)[:120]}"))
        except (AgentRunError, ValueError, KeyError) as e:
            typer.echo(f"오류: {e}")
            continue
        session = res.session_id
        typer.echo("\n" + res.answer)


@app.command()
def systems():
    """시스템·repo·인덱스 상태."""
    from sysexplorer.agent.tools import system_catalog

    typer.echo(system_catalog(_services(), detailed=True))


@app.command()
def routes():
    """인식된 Splunk 라우트 (환경변수 SPLUNK_ROUTE_*)."""
    typer.echo(_services().logs.describe_routes())


@knowledge_app.command("validate")
def knowledge_validate():
    """지식 문서 포맷 검증 (사람/타 AI 가 추가한 문서 점검)."""
    errors = _services().knowledge.validate_all()
    for e in errors:
        typer.echo(f"오류: {e}")
    typer.echo(f"검증 완료: 오류 {len(errors)}건")
    if errors:
        raise typer.Exit(1)


@knowledge_app.command("list")
def knowledge_list(query: Optional[str] = typer.Argument(None), limit: int = 20):
    svc = _services()
    if query:
        items = [e for e, _ in svc.knowledge.search(query, None, limit)]
    else:
        items = sorted(svc.knowledge.all(), key=lambda e: e.created, reverse=True)[:limit]
    for e in items:
        typer.echo(f"{e.id}  {e.created:%Y-%m-%d}  [{e.type}/{e.status}] {e.title}")


@knowledge_app.command("show")
def knowledge_show(entry_id: str):
    e = _services().knowledge.get(entry_id)
    if not e:
        typer.echo("없음")
        raise typer.Exit(1)
    from sysexplorer.services.knowledge.store import render_entry

    typer.echo(render_entry(e))


@app.command()
def doctor(profile: Optional[str] = typer.Option(None, "--profile", "-p", help="점검할 LLM 프로필 (기본: 전체)"),
           db_query_id: Optional[str] = typer.Option(None, help="DB API 점검용 query_id (바인드 없는 SELECT 권장)"),
           skip_llm: bool = typer.Option(False, help="LLM 점검 생략")):
    """사내 연결 점검: LLM(도구 호출 지원 포함), Splunk 라우트, DB API, 인덱스."""
    from langchain_core.tools import tool

    from sysexplorer.agent.llm import make_chat_model

    svc = _services()
    ok = True

    def mark(good: bool, msg: str):
        nonlocal ok
        ok &= good
        typer.echo(f"  [{'OK' if good else 'FAIL'}] {msg}")

    typer.echo("LLM")
    if skip_llm:
        typer.echo("  (생략)")
    else:
        @tool
        def get_weather(city: str) -> str:
            """도시의 날씨를 조회한다."""
            return "맑음"

        names = [profile] if profile else list(svc.settings.llm.profiles)
        for n in names:
            _, p = svc.settings.profile(n)
            try:
                m = make_chat_model(p)
                r = m.bind_tools([get_weather]).invoke("서울 날씨를 get_weather 도구로 조회해줘.")
                calls = getattr(r, "tool_calls", [])
                mark(bool(calls), f"{n} ({p.model}): 응답 OK, 도구 호출 {'지원' if calls else '미확인 - 모델이 tool_calls 를 반환하지 않음'}")
            except Exception as e:  # noqa: BLE001
                mark(False, f"{n} ({p.model}): {type(e).__name__}: {str(e)[:200]}")

    typer.echo(f"Splunk (adapter={svc.settings.adapters.splunk})")
    if not svc.routes.all():
        mark(False, "라우트 없음 - SPLUNK_ROUTE_<이름>_INDEX 환경변수 확인")
    for r in svc.routes.all():
        out = svc.logs.search(r.name, "", "-15m", "now", None, 1)
        mark(not out.startswith("ERROR"), f"{r.name}: {out.splitlines()[0][:150]} / {out.splitlines()[-1][:120]}")
    for s in svc.systems:
        for rt in s.log_routes:
            if not svc.routes.get(rt):
                mark(False, f"systems.yaml 의 {s.name}.log_routes '{rt}' 에 해당하는 환경변수 없음")

    typer.echo(f"DB API (adapter={svc.settings.adapters.db})")
    if svc.settings.adapters.db == "http":
        mark(bool(svc.settings.db_api.url), f"url={'설정됨' if svc.settings.db_api.url else '미설정'}")
    if db_query_id:
        out = svc.sql.run(db_query_id, [], {}, 1)
        mark(not out.startswith("ERROR"), out.splitlines()[0][:200])

    typer.echo("인덱스")
    info = {x["repo"]: x for x in svc.index.repo_info()}
    for _, rc in svc.all_repos():
        i = info.get(rc.name)
        mark(bool(i), f"{rc.name}: " + (f"commit {(i['commit_id'] or '')[:12]} @ {i['indexed_at']}" if i else "미인덱싱 - sysexplorer sync 실행"))
    for w in svc.masker.warnings:
        mark(False, w)
    if not ok:
        raise typer.Exit(1)


@app.command()
def serve(host: str = "0.0.0.0", port: int = 8080):
    """REST API 서버 실행."""
    import uvicorn

    from sysexplorer.interfaces.api import create_api

    uvicorn.run(create_api(_services(), _runner(), _state.get("env")), host=host, port=port)


def main():
    app()


if __name__ == "__main__":
    main()
