"""OpenAI 호환 /v1/chat/completions 와이어 형식으로 도구 호출 루프가 동작하는지 (가짜 서버)."""
import json

import httpx
from langgraph.checkpoint.memory import InMemorySaver

from sysexplorer.agent.llm import make_chat_model
from sysexplorer.agent.runner import AgentRunner
from sysexplorer.config import LlmProfile


def test_openai_compatible_tool_loop(services):
    requests = []

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        requests.append((req.url.path, req.headers.get("authorization"), body))
        has_tool_result = any(m["role"] == "tool" for m in body["messages"])
        if not has_tool_result:
            msg = {"role": "assistant", "content": None, "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "find_tables", "arguments": json.dumps({"keyword": "HIST"})}}]}
        else:
            msg = {"role": "assistant", "content": "## 답변\nTB_ORDER_HIST 가 이력 테이블입니다."}
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if msg.get("tool_calls") else "stop"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60}})

    profile = LlmProfile(model="corp-llm", context_window=32768, max_output_tokens=1024)
    env = {"LLM_BASE_URL": "http://llm.test/v1", "LLM_API_KEY": "k-123"}
    http = httpx.Client(transport=httpx.MockTransport(handler))
    runner = AgentRunner(services, model_factory=lambda p: make_chat_model(profile, env, http_client=http),
                         checkpointer=InMemorySaver())
    res = runner.ask("이력 테이블 뭐야?")

    assert res.answer.endswith("TB_ORDER_HIST 가 이력 테이블입니다.")
    assert [t.tool for t in res.tool_trace] == ["find_tables"] and not res.tool_trace[0].error
    path, auth, first = requests[0]
    assert path == "/v1/chat/completions" and auth == "Bearer k-123" and first["model"] == "corp-llm"
    tools = {t["function"]["name"]: t["function"]["parameters"] for t in first["tools"]}
    assert len(tools) == 12
    assert tools["run_sql"]["properties"]["params"]["type"] == "object"
    assert "route" in tools["search_logs"]["required"]
    assert first["messages"][0]["role"] == "system" and "시스템 목록" in first["messages"][0]["content"]
    tool_msg = next(m for m in requests[1][2]["messages"] if m["role"] == "tool")
    assert "TB_ORDER_HIST" in tool_msg["content"]
    assert res.usage["total_tokens"] == 120
