"""오프라인 데모: LLM 없이 '스크립트형 가짜 LLM'으로 전체 도구 체인을 실행한다.

사용:  python examples/demo_offline.py
- tests/fixtures 의 가짜 repo / Mock DB / Mock Splunk 를 사용한다 (사내 데이터 불필요).
- 대표 질문 "주문 이력 화면에 O20261210001 이력이 안 나오는 이유가 뭐야?" 의 탐색 과정을 출력한다.
- 설치 직후 패키지·인덱싱·도구·지식 저장이 정상인지 확인하는 용도.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
for s in (sys.stdout, sys.stderr):
    try:
        s.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

from langchain_core.messages import AIMessage, ToolMessage  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from scripted_llm import ScriptedChatModel, call, tools_msg  # noqa: E402

from sysexplorer.agent.runner import AgentRunner  # noqa: E402
from sysexplorer.app import build_services, sync_and_index  # noqa: E402
from sysexplorer.config import load_settings  # noqa: E402


def qid(messages, method):
    text = next(m.content for m in reversed(messages) if isinstance(m, ToolMessage))
    return next(b.split("\n", 1)[0] for b in text.split("### query_id: ") if f"메서드: {method}" in b)


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="sysexplorer-demo-"))
    settings = load_settings(ROOT / "tests" / "fixtures" / "config" / "settings.yaml", env={})
    for name in ("repos_dir", "index_db", "knowledge_dir", "checkpoint_db", "audit_dir"):
        setattr(settings.paths, name, work / name)
    settings.agent.max_model_calls = 30
    env = {"SPLUNK_ROUTE_ORDER_API_PRD_INDEX": "order_prd", "SPLUNK_ROUTE_ORDER_API_PRD_DESC": "주문 API 운영 로그"}
    svc = build_services(settings, env=env)
    for r in sync_and_index(svc):
        print(f"[sync] {r.repo}: SQL {r.stats.get('sql')} / 심볼 {r.stats.get('symbols')}")

    day = {"earliest": "2026-12-10T00:00:00", "latest": "2026-12-11T00:00:00"}
    script = [
        tools_msg(call("search_knowledge", query="주문 이력 화면 데이터 안 나옴")),
        tools_msg(call("find_symbol", name="이력", kind="screen")),
        tools_msg(call("find_usages", name="/api/order/history")),
        tools_msg(call("find_sql", keyword="TB_ORDER_HIST", system="order")),
        lambda m, b: tools_msg(call("run_sql", query_id=qid(m, "OrderHistoryRepository.GetHistory"), params={"orderNo": "O20261210001"})),
        tools_msg(call("find_sql", keyword="selectOrder", repo="order-api")),
        lambda m, b: tools_msg(call("run_sql", query_id=qid(m, "OrderDao.selectOrder"), params={"orderNo": "O20261210001"})),
        tools_msg(call("search_logs", route="ORDER_API_PRD", terms="O20261210001", **day)),
        tools_msg(call("read_file", repo="order-api", path="src/main/java/com/company/order/service/OrderService.java", start_line=14, end_line=26)),
        AIMessage(content=(
            "## 답변\n주문 O20261210001 은 상태가 90(취소)이어서 `OrderService.changeStatus` 가 경고 로그만 남기고 종료했습니다. "
            "그래서 TB_ORDER_HIST 에 이력이 INSERT 되지 않았고, 주문 이력 화면(OrderHistoryWindow → /api/order/history → "
            "OrderHistoryRepository.GetHistory)에 표시할 데이터가 없습니다.\n\n## 근거\n"
            "- [code] order-api:src/main/java/com/company/order/service/OrderService.java:20 — STATUS 90 이면 return\n"
            "- [code] order-wpf:Services/OrderApiClient.cs:13 — 화면이 /api/order/history 호출\n"
            "- [log] ORDER_API_PRD, 2026-12-10 09:15, O20261210001 — '취소된 주문은 상태를 변경할 수 없습니다' WARN\n\n"
            "## 확인하지 못한 것 / 가정\n- 취소 처리 시점의 이력 기록 정책은 코드에서 확인되지 않음")),
    ]
    model = ScriptedChatModel(script)
    runner = AgentRunner(svc, model_factory=lambda p: model, checkpointer=InMemorySaver())
    question = "주문 이력 화면에 O20261210001 이력이 안 나오는 이유가 뭐야?"
    print(f"\n질문: {question}\n")
    res = runner.ask(question, on_tool=lambda t: print(f"  · [{t.step}] {t.tool} {t.args} → {t.result_chars:,}자"))
    print("\n" + res.answer)
    print(f"\n근거 {len(res.evidence)}건, 지식 문서: {res.knowledge_id}")
    doc = next((work / "knowledge_dir").rglob(f"{res.knowledge_id}.md"))
    print(f"지식 문서 경로: {doc}")
    svc.close()
    if "--keep" not in sys.argv:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
