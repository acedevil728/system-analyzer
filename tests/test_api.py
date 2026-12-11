import time

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from scripted_llm import ScriptedChatModel, call, tools_msg

from sysexplorer.agent.runner import AgentRunner
from sysexplorer.interfaces.api import create_api
from sysexplorer.interfaces.bootstrap import load_env_file, parse_api_keys


def _client(services, script, env=None):
    model = ScriptedChatModel(script)
    runner = AgentRunner(services, model_factory=lambda p: model, checkpointer=InMemorySaver())
    return TestClient(create_api(services, runner, env or {}))


def test_ask_and_session_and_knowledge(services):
    c = _client(services, [tools_msg(call("find_tables", keyword="HIST")), AIMessage(content="## 답변\n이력 테이블은 TB_ORDER_HIST")])
    r = c.post("/v1/ask", json={"question": "이력 테이블?"})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"].endswith("TB_ORDER_HIST") and body["tool_trace"][0]["tool"] == "find_tables"
    assert c.get(f"/v1/sessions/{body['session_id']}").json()["messages"][0]["content"] == "이력 테이블?"
    assert c.get("/v1/sessions/nope").status_code == 404
    found = c.get("/v1/knowledge", params={"query": "이력 테이블"}).json()
    assert found[0]["id"] == body["knowledge_id"]
    assert c.get(f"/v1/knowledge/{body['knowledge_id']}").json()["title"] == "이력 테이블?"


def test_ask_validation(services):
    c = _client(services, [])
    assert c.post("/v1/ask", json={"question": ""}).status_code == 422
    r = c.post("/v1/ask", json={"question": "x", "profile": "nope"})
    assert r.status_code == 400 and "small" in r.json()["detail"]


def test_api_key_auth(services):
    c = _client(services, [AIMessage(content="ok")], env={"SYSEXPLORER_API_KEYS": "portal:k1"})
    assert c.post("/v1/ask", json={"question": "q"}).status_code == 401
    assert c.post("/v1/ask", json={"question": "q"}, headers={"X-API-Key": "bad"}).status_code == 401
    assert c.post("/v1/ask", json={"question": "q"}, headers={"X-API-Key": "k1"}).status_code == 200
    assert c.get("/v1/health").status_code == 200  # health 는 인증 없이


def test_admin_sync_and_health(services):
    c = _client(services, [])
    assert c.post("/v1/admin/sync", json={"repo": "nope"}).status_code == 400
    assert c.post("/v1/admin/sync", json={"repo": "order-vue", "force": True}).status_code == 202
    for _ in range(50):
        st = c.get("/v1/admin/sync").json()
        if st["status"] in ("done", "error"):
            break
        time.sleep(0.05)
    assert st["status"] == "done" and st["reports"][0]["repo"] == "order-vue"
    h = c.get("/v1/health").json()
    assert h["splunk"]["routes"] == ["BILLING_PRD", "ORDER_API_PRD"] and h["db"]["adapter"] == "mock"
    assert {r["repo"] for r in h["index"]} >= {"order-api", "order-vue"}


def test_env_file_and_keys(tmp_path, monkeypatch):
    p = tmp_path / ".env"
    p.write_text('# c\nA=1\nB="two" # comment\nBAD\n', encoding="utf-8")
    monkeypatch.delenv("A", raising=False)
    env = load_env_file(p)
    assert env["A"] == "1" and env["B"] == "two"
    assert parse_api_keys("a:k1, b:k2,broken") == {"k1": "a", "k2": "b"}
