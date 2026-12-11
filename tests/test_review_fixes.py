"""독립 리뷰 지적 사항 회귀 테스트 (ripgrep 폴백, read_file 제한, 세션 소유자, 설정 기본값, .env)."""
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from scripted_llm import ScriptedChatModel

from sysexplorer.agent.runner import AgentRunner
from sysexplorer.config import load_settings, substitute_env
from sysexplorer.interfaces.api import create_api
from sysexplorer.interfaces.bootstrap import load_env_file
from sysexplorer.services.code.code_search import CodeSearcher

REPOS = Path(__file__).parent / "fixtures" / "repos"


def test_rg_regex_error_falls_back_to_python(monkeypatch):
    s = CodeSearcher({p.name: p for p in REPOS.iterdir()}, use_rg=False)
    s.rg = "rg-fake"

    class P:
        returncode = 2
        stdout = b""

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: P())
    hits, _ = s.find_usages("selectOrderList")
    assert [h.ref() for h in hits] == ["order-api:src/main/java/com/company/order/service/OrderService.java:30"]


@pytest.mark.skipif(not shutil.which("rg"), reason="ripgrep 미설치")
def test_real_rg_find_usages():
    s = CodeSearcher({p.name: p for p in REPOS.iterdir()})
    assert s.find_usages("selectOrderList")[0]


def test_read_file_blocks_git_and_binary(tmp_path):
    repo = tmp_path / "r"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "config").write_text("url = https://svc:TOKEN@x", encoding="utf-8")
    (repo / "bin").mkdir()
    (repo / "bin" / "a.cs").write_text("x", encoding="utf-8")
    (repo / "app.dll").write_bytes(b"MZ")
    (repo / "ok.cs").write_text("class A {}", encoding="utf-8")
    s = CodeSearcher({"r": repo}, use_rg=False)
    for p in (".git/config", "bin/a.cs", "app.dll", ".gitignore"):
        with pytest.raises(ValueError):
            s.read_file("r", p)
    assert s.read_file("r", "ok.cs")[0] == ["class A {}"]


def test_session_owned_by_creator(services):
    model = ScriptedChatModel([AIMessage(content="a1"), AIMessage(content="a2"), AIMessage(content="a3")])
    runner = AgentRunner(services, model_factory=lambda p: model, checkpointer=InMemorySaver())
    c = TestClient(create_api(services, runner, {"SYSEXPLORER_API_KEYS": "alice:ka,bob:kb"}))
    r = c.post("/v1/ask", json={"question": "q", "session_id": "1"}, headers={"X-API-Key": "ka"})
    assert r.status_code == 200
    assert c.get("/v1/sessions/1", headers={"X-API-Key": "kb"}).status_code == 403
    assert c.post("/v1/ask", json={"question": "q2", "session_id": "1"}, headers={"X-API-Key": "kb"}).status_code == 403
    assert c.get("/v1/sessions/1", headers={"X-API-Key": "ka"}).status_code == 200
    assert c.post("/v1/ask", json={"question": "q3", "session_id": "1"}, headers={"X-API-Key": "ka"}).status_code == 200


def test_missing_config_file_fails(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_settings(tmp_path / "nope.yaml", env={})


def test_empty_env_uses_default_and_prod_defaults_not_mock():
    assert substitute_env("${X:-http}", {"X": ""}) == "http"
    root = Path(__file__).parents[1]
    s = load_settings(root / "config" / "settings.yaml", env={"SYSEXPLORER_DB_ADAPTER": ""})
    assert s.adapters.db == "http" and s.adapters.splunk == "relay"


def test_env_file_keeps_hash_in_quotes(tmp_path, monkeypatch):
    p = tmp_path / ".env"
    p.write_text('TOKEN_X="ab #cd"\nPLAIN=v # c\n', encoding="utf-8")
    monkeypatch.delenv("TOKEN_X", raising=False)
    monkeypatch.delenv("PLAIN", raising=False)
    env = load_env_file(p)
    assert env["TOKEN_X"] == "ab #cd" and env["PLAIN"] == "v"
