"""REST API (FastAPI). 경로·스키마는 Spring 전환 시 @RestController 계약 기준이 된다."""
from __future__ import annotations

import os
import threading
from dataclasses import asdict
from datetime import datetime

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

from sysexplorer.agent.runner import AgentRunError
from sysexplorer.app import Services, sync_and_index
from sysexplorer.interfaces.bootstrap import parse_api_keys


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=8000)
    profile: str | None = None
    session_id: str | None = None


class SyncRequest(BaseModel):
    system: str | None = None
    repo: str | None = None
    force: bool = False


def create_api(svc: Services, runner, env: dict | None = None) -> FastAPI:
    env = os.environ if env is None else env
    keys = parse_api_keys(env.get(svc.settings.api.api_keys_env))
    sync_state: dict = {"status": "idle"}
    sync_lock = threading.Lock()

    app = FastAPI(title="sysexplorer", version="0.1.0",
                  description="소스코드·DB(소스 내 SQL)·Splunk 로그 기반 시스템 탐색 Agent API")

    def user(x_api_key: str | None = Header(default=None)) -> str:
        if not keys:
            return "anonymous"
        if x_api_key not in keys:
            raise HTTPException(401, "X-API-Key 가 없거나 올바르지 않습니다.")
        return keys[x_api_key]

    @app.post("/v1/ask")
    def ask(req: AskRequest, who: str = Depends(user)):
        try:
            return runner.ask(req.question, req.profile, req.session_id, user=who).to_dict()
        except (ValueError, KeyError) as e:
            raise HTTPException(400, str(e).strip("'\"")) from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except AgentRunError as e:
            raise HTTPException(502, str(e)) from e

    @app.get("/v1/sessions/{session_id}")
    def session(session_id: str, who: str = Depends(user)):
        try:
            hist = runner.history(session_id, user=who)
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if not hist:
            raise HTTPException(404, "세션 없음")
        return {"session_id": session_id, "messages": hist}

    @app.get("/v1/knowledge")
    def knowledge_search(query: str = Query(..., min_length=1), system: str | None = None, limit: int = 10,
                         who: str = Depends(user)):
        return [{"id": e.id, "type": e.type, "title": e.title, "created": e.created.isoformat(), "systems": e.systems,
                 "tags": e.tags, "score": round(s, 3), "status": e.status}
                for e, s in svc.knowledge.search(query, [system] if system else None, limit)]

    @app.get("/v1/knowledge/{entry_id}")
    def knowledge_get(entry_id: str, who: str = Depends(user)):
        e = svc.knowledge.get(entry_id)
        if not e:
            raise HTTPException(404, "지식 문서 없음")
        return e.model_dump(mode="json")

    @app.post("/v1/admin/sync", status_code=202)
    def admin_sync(req: SyncRequest, who: str = Depends(user)):
        try:
            svc.repos_for(req.system, req.repo)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        if not sync_lock.acquire(blocking=False):
            raise HTTPException(409, "sync 실행 중")

        def run():
            sync_state.update(status="running", started=datetime.now().isoformat(timespec="seconds"), by=who)
            try:
                reps = sync_and_index(svc, req.system, req.repo, force=req.force)
                sync_state.update(status="done", reports=[asdict(r) for r in reps])
            except Exception as e:  # noqa: BLE001
                sync_state.update(status="error", error=str(e))
            finally:
                sync_state["finished"] = datetime.now().isoformat(timespec="seconds")
                sync_lock.release()

        threading.Thread(target=run, daemon=True).start()
        return {"status": "started"}

    @app.get("/v1/admin/sync")
    def admin_sync_status(who: str = Depends(user)):
        return sync_state

    @app.get("/v1/health")
    def health():
        s = svc.settings
        profiles = {n: {"model": p.model, "context_window": p.context_window, "base_url_set": bool(env.get(p.base_url_env))}
                    for n, p in s.llm.profiles.items()}
        return {
            "status": "ok",
            "llm": {"default": s.llm.default_profile, "profiles": profiles},
            "db": {"adapter": s.adapters.db, "url_set": bool(s.db_api.url)},
            "splunk": {"adapter": s.adapters.splunk, "routes": svc.routes.names()},
            "index": svc.index.repo_info(),
            "auth": bool(keys),
        }

    return app
