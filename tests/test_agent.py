"""Agent 통합 테스트 (스크립트형 가짜 LLM). 시나리오는 사용자 대표 질문(설계 §8.0) 기반."""
from __future__ import annotations

import json
import re

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from scripted_llm import ScriptedChatModel, call, tools_msg

from sysexplorer.agent.llm import result_budget_chars
from sysexplorer.agent.runner import AgentRunner

DAY = {"earliest": "2026-12-10T00:00:00", "latest": "2026-12-11T00:00:00"}


def last_tool_text(messages) -> str:
    return next(m.content for m in reversed(messages) if isinstance(m, ToolMessage))


def qid_for(method: str):
    """직전 find_sql 결과에서 method 의 query_id 를 꺼내 run_sql 을 호출하는 스텝."""
    def step(messages, bound):
        text = last_tool_text(messages)
        blocks = text.split("### query_id: ")
        qid = next(b.split("\n", 1)[0] for b in blocks if f"메서드: {method}" in b)
        return qid
    return step


def make_runner(services, script):
    model = ScriptedChatModel(script)
    runner = AgentRunner(services, model_factory=lambda p: model, checkpointer=InMemorySaver())
    return runner, model


def test_screen_missing_data_scenario(services):
    """'주문 이력 화면에 O20261210001 이력이 안 나오는 이유가 뭐야?'"""
    hist_q = qid_for("OrderHistoryRepository.GetHistory")
    order_q = qid_for("OrderDao.selectOrder")
    script = [
        tools_msg(call("find_symbol", name="이력", kind="screen")),
        tools_msg(call("find_usages", name="/api/order/history")),
        tools_msg(call("find_sql", keyword="TB_ORDER_HIST", system="order")),
        lambda m, b: tools_msg(call("run_sql", query_id=hist_q(m, b), params={"orderNo": "O20261210001"})),
        tools_msg(call("find_sql", keyword="selectOrder", repo="order-api")),
        lambda m, b: tools_msg(call("run_sql", query_id=order_q(m, b), params={"orderNo": "O20261210001"})),
        tools_msg(call("search_logs", route="ORDER_API_PRD", terms="O20261210001", **DAY)),
        AIMessage(content=(
            "## 답변\n주문 O20261210001 은 취소(90) 상태라 상태 변경이 무시되어 이력이 쌓이지 않았습니다.\n\n"
            "## 근거\n- [code] order-api:src/main/java/com/company/order/service/OrderService.java:21 — 취소 주문 경고 후 return\n"
            "- [log] ORDER_API_PRD, 2026-12-10, O20261210001 — WARN 1건\n\n## 확인하지 못한 것 / 가정\n- 없음")),
    ]
    runner, model = make_runner(services, script)
    seen = []
    res = runner.ask("주문 이력 화면에 O20261210001 이력이 안 나오는 이유가 뭐야?", user="tester", on_tool=seen.append)

    assert [t.tool for t in res.tool_trace] == ["find_symbol", "find_usages", "find_sql", "run_sql", "find_sql", "run_sql", "search_logs"]
    assert not any(t.error for t in res.tool_trace), [t for t in res.tool_trace if t.error]
    assert len(seen) == 7 and res.usage["model_calls"] == 8 and res.usage["total_tokens"] == 960
    assert len(model.calls[0]["tools"]) == 12

    texts = [m.content for m in model.calls[-1]["messages"] if isinstance(m, ToolMessage)]
    assert "OrderHistoryWindow" in texts[0] and "title=주문 이력 조회" in texts[0]
    assert "order-wpf:Services/OrderApiClient.cs:13" in texts[1] and "[in OrderApiClient.GetHistoryAsync]" in texts[1]
    assert "(조회 결과 없음)" in texts[3]
    assert "| O20261210001 | 90 |" in texts[5]
    assert "취소된 주문은 상태를 변경할 수 없습니다" in texts[6]

    kinds = {(e.kind, e.ref.split(":")[0] if e.kind != "log" else e.ref) for e in res.evidence}
    assert ("code", "order-api") in kinds and ("log", "ORDER_API_PRD") in kinds
    assert sum(e.kind == "sql" for e in res.evidence) == 2
    code_ev = next(e for e in res.evidence if e.kind == "code")
    assert code_ev.commit == services.index.repo_commit("order-api")

    doc = services.knowledge.get(res.knowledge_id)
    assert doc.type == "qa" and doc.systems == ["order"] and "## 탐색 과정" in doc.body and len(doc.tool_trace) == 7
    audit = list(services.settings.resolve(services.settings.paths.audit_dir).glob("*.jsonl"))
    rec = json.loads(audit[0].read_text(encoding="utf-8").splitlines()[-1])
    assert rec["user"] == "tester" and len(rec["tool_trace"]) == 7


def test_log_origin_scenario(services):
    """'이 로그를 확인했는데 어떤 부분을 확인해봐야 해?'"""
    log = "2026-12-10 10:20:00.511 ERROR [http-nio-8080-exec-7] c.c.o.dao.OrderDao - 주문 상태 변경 실패. orderNo=O20261210002, status=30"
    script = [
        tools_msg(call("find_log_origin", log_text=log)),
        tools_msg(call("read_file", repo="order-api", path="src/main/java/com/company/order/dao/OrderDao.java", start_line=36, end_line=43)),
        AIMessage(content="## 답변\nOrderDao.updateStatus 의 UPDATE 결과 0건일 때 출력됩니다."),
    ]
    runner, model = make_runner(services, script)
    res = runner.ask(f"{log} 로그를 확인했는데 어떤 부분을 확인해봐야해?")
    origin = [m.content for m in model.calls[1]["messages"] if isinstance(m, ToolMessage)][0]
    first = origin.split("후보")[1].splitlines()[1]
    assert "OrderDao.java:40" in first and "[in OrderDao.updateStatus]" in first
    assert any(e.kind == "code" and "OrderDao.java:36" in e.ref for e in res.evidence)


def test_table_related_features_scenario(services):
    """'TB_ORDER_HIST 테이블이 연관있는 모든 기능 찾아줘' - DML 포함, 호출 체인 역추적"""
    script = [
        tools_msg(call("find_tables", keyword="HIST")),
        tools_msg(call("find_sql", keyword="TB_ORDER_HIST")),
        tools_msg(call("find_usages", name="insertHistory"), call("find_usages", name="GetHistory"),
                  call("find_usages", name="findHistory")),
        AIMessage(content="## 답변\n이력 테이블은 상태 변경(OrderService.changeStatus)과 이력 조회 API 에서 사용됩니다."),
    ]
    runner, model = make_runner(services, script)
    res = runner.ask("TB_ORDER_HIST 테이블이 연관있는 모든 기능 찾아줘")
    texts = [m.content for m in model.calls[-1]["messages"] if isinstance(m, ToolMessage)]
    assert "TB_ORDER_HIST: SELECT 2 / DML 1" in texts[0]
    assert "INSERT 문" in texts[1]
    assert "[in OrderService.changeStatus]" in texts[2]
    assert "[in OrderHistoryController.GetHistory]" in texts[3]
    assert "[in OrderHistoryController.history]" in texts[4]
    assert len(res.tool_trace) == 5


def test_tool_result_truncated_to_budget(services):
    services.settings.agent.tool_result_min_chars = 300
    services.settings.agent.tool_result_max_chars = 300
    script = [
        tools_msg(call("read_file", repo="order-api", path="src/main/java/com/company/order/dao/OrderDao.java")),
        AIMessage(content="## 답변\n확인"),
    ]
    runner, model = make_runner(services, script)
    res = runner.ask("OrderDao 보여줘")
    tm = [m for m in model.calls[1]["messages"] if isinstance(m, ToolMessage)][0]
    assert "[결과가 잘렸습니다" in tm.content and len(tm.content) < 500
    assert res.tool_trace[0].truncated


def test_budget_formula(test_settings):
    a = test_settings.agent
    assert result_budget_chars(test_settings.profile("small")[1], a) == int(32768 * 3.0 * 0.08)
    assert result_budget_chars(test_settings.profile("large")[1], a) == a.tool_result_max_chars


def test_final_answer_forced_at_call_limit(services):
    services.settings.agent.max_model_calls = 3

    def step(messages, bound):
        if not bound:
            return AIMessage(content="## 답변\n한도 도달로 지금까지 근거로 답합니다.")
        return tools_msg(call("list_systems"))

    runner, model = make_runner(services, [step] * 10)
    res = runner.ask("계속 도구만 부르는 질문")
    assert [len(c["tools"]) for c in model.calls] == [12, 12, 0]
    assert res.forced_final and "한도 도달" in res.answer and len(res.tool_trace) == 2


def test_session_follow_up_keeps_history(services):
    script = [AIMessage(content="## 답변\n첫 답"), AIMessage(content="## 답변\n두번째 답")]
    runner, model = make_runner(services, script)
    r1 = runner.ask("첫 질문")
    r2 = runner.ask("후속 질문", session_id=r1.session_id)
    assert r2.session_id == r1.session_id
    contents = [m.content for m in model.calls[1]["messages"]]
    assert "첫 질문" in contents and "첫 답" in "".join(str(c) for c in contents)
    hist = runner.history(r1.session_id)
    assert [h["role"] for h in hist] == ["user", "assistant", "user", "assistant"]


def test_tool_error_returned_as_text(services):
    script = [
        tools_msg(call("run_sql", query_id="nope:x:1#deadbeef")),
        tools_msg(call("search_code", pattern="x", repo="no-such-repo")),
        tools_msg(call("search_logs", route="ORDER_API_PRD", terms="index=other")),
        AIMessage(content="## 답변\n오류 확인"),
    ]
    runner, model = make_runner(services, script)
    res = runner.ask("오류 테스트")
    assert all(t.error for t in res.tool_trace)
    texts = [m.content for m in model.calls[-1]["messages"] if isinstance(m, ToolMessage)]
    assert texts[0].startswith("ERROR: query_id") and "repo 'no-such-repo'" in texts[1] and "index/host/source" in texts[2]


def test_masking_before_llm(services):
    script = [
        tools_msg(call("find_sql", keyword="TB_CUSTOMER")),
        lambda m, b: tools_msg(call("run_sql", query_id=qid_for("OrderDao.selectOrderList")(m, b), params={})),
        AIMessage(content="## 답변\n고객 010-1234-5678"),
    ]
    runner, model = make_runner(services, script)
    res = runner.ask("고객 목록")
    tm = [m.content for m in model.calls[-1]["messages"] if isinstance(m, ToolMessage)][-1]
    assert "010-****-5678" in tm and "1234" not in tm
    raw = next(services.settings.resolve(services.settings.paths.knowledge_dir).rglob(f"{res.knowledge_id}.md")).read_text(encoding="utf-8")
    assert "010-****-5678" in raw and "010-1234-5678" not in raw


def test_save_knowledge_note_tool_and_reuse(services):
    script = [
        tools_msg(call("save_knowledge_note", title="주문 상태코드 의미", content="10 접수, 20 결제완료, 30 출고, 90 취소",
                       systems=["order"], tags=["상태코드"],
                       evidence=[{"kind": "code", "ref": "order-svc:Repositories/OrderHistoryRepository.cs:27"}])),
        AIMessage(content="## 답변\n저장"),
        tools_msg(call("search_knowledge", query="주문 상태코드 90 의미")),
        AIMessage(content="## 답변\n90 은 취소"),
    ]
    runner, model = make_runner(services, script)
    runner.ask("상태코드 저장해줘")
    runner.ask("주문 상태코드 90 은 뭐야?")
    found = [m.content for m in model.calls[-1]["messages"] if isinstance(m, ToolMessage)][-1]
    assert "주문 상태코드 의미" in found and "(note," in found
    note = next(e for e in services.knowledge.all() if e.type == "note")
    assert note.evidence[0].commit == services.index.repo_commit("order-svc")


def test_list_systems_shows_routes_and_index(services):
    runner, model = make_runner(services, [tools_msg(call("list_systems")), AIMessage(content="ok")])
    runner.ask("시스템 목록")
    text = [m.content for m in model.calls[1]["messages"] if isinstance(m, ToolMessage)][0]
    assert "ORDER_API_PRD(주문 API 운영 로그)" in text and "Oracle 19c" in text
    assert re.search(r"repo order-api \[java-inhouse/backend\] 인덱스 local-", text)
    assert "BILLING_PRD" in text


def test_empty_question_rejected(services):
    runner, _ = make_runner(services, [])
    with pytest.raises(ValueError):
        runner.ask("  ")


def test_llm_failure_raises_and_does_not_save_knowledge(services):
    from sysexplorer.agent.runner import AgentRunError

    def boom(messages, bound):
        raise ConnectionError("gateway down")

    runner, _ = make_runner(services, [boom] * 5)
    with pytest.raises(AgentRunError, match="gateway down"):
        runner.ask("연결 실패 질문")
    assert services.knowledge.all() == []
    audit = list(services.settings.resolve(services.settings.paths.audit_dir).glob("*.jsonl"))
    assert "연결 실패 질문" in audit[0].read_text(encoding="utf-8")


def test_misbehaving_model_hitting_hard_limit_is_not_saved(services):
    """도구를 제거해도 계속 tool_calls 를 내는 모델 → 한도 종료 문구를 답변으로 저장하지 않음."""
    services.settings.agent.max_model_calls = 2
    runner, _ = make_runner(services, [tools_msg(call("list_systems"))] * 5)
    res = runner.ask("이상한 모델")
    assert res.answer.startswith("답변을 생성하지 못했습니다") and res.knowledge_id is None
