"""Agent 미들웨어.

- AuditTraceMiddleware   : 도구 호출 트레이스(이름·인자·소요시간·결과 크기) 기록, 실시간 콜백
- ToolBudgetMiddleware   : 도구 결과 마스킹 + 모델 컨텍스트 예산에 맞춘 절단 + 재조회 안내
- FinalAnswerGuardMiddleware : 모델 호출 한도 직전에 도구를 제거해 반드시 최종 답변을 만들게 함

Spring 전환 시: Spring AI Advisor 로 같은 역할을 구현한다.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ToolCallRequest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from sysexplorer.agent.prompts import FINAL_ANSWER_INSTRUCTION
from sysexplorer.domain.models import ToolTrace

TRUNC_FLAG = "sysexplorer_truncated"


@dataclass
class RunContext:
    """invoke 1회(질문 1건) 동안 미들웨어가 공유하는 상태. create_agent(context_schema=RunContext)."""

    trace: list[ToolTrace] = field(default_factory=list)
    tool_outputs: list[tuple[str, dict, str]] = field(default_factory=list)  # (tool, args, 결과 텍스트)
    on_tool: Callable[[ToolTrace], None] | None = None
    forced_final: bool = False


def _content_text(msg: ToolMessage) -> str:
    c = msg.content
    if isinstance(c, str):
        return c
    return "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in c)


class AuditTraceMiddleware(AgentMiddleware):
    def wrap_tool_call(self, request: ToolCallRequest, handler):
        ctx: RunContext | None = getattr(request.runtime, "context", None)
        call = request.tool_call
        t0 = time.monotonic()
        result = handler(request)
        if ctx is not None and isinstance(result, ToolMessage):
            text = _content_text(result)
            tr = ToolTrace(step=len(ctx.trace) + 1, tool=call["name"], args=dict(call.get("args") or {}),
                           elapsed_ms=int((time.monotonic() - t0) * 1000), result_chars=len(text),
                           truncated=bool(result.additional_kwargs.get(TRUNC_FLAG)), error=text.startswith("ERROR"))
            ctx.trace.append(tr)
            ctx.tool_outputs.append((tr.tool, tr.args, text))
            if ctx.on_tool:
                ctx.on_tool(tr)
        return result


class ToolBudgetMiddleware(AgentMiddleware):
    def __init__(self, budget_chars: int, masker: Callable[[str], str] | None = None):
        super().__init__()
        self.budget = budget_chars
        self.masker = masker or (lambda s: s)

    def wrap_tool_call(self, request: ToolCallRequest, handler):
        result = handler(request)
        if not isinstance(result, ToolMessage):
            return result
        text = self.masker(_content_text(result))
        if len(text) > self.budget:
            keep = text[: self.budget]
            cut = keep.rfind("\n")
            keep = keep[:cut] if cut > self.budget * 0.6 else keep
            text = (keep + f"\n\n[결과가 잘렸습니다: 전체 {len(text):,}자 중 {len(keep):,}자만 표시. "
                    "repo/경로/기간/조건을 좁히거나 max_results 를 줄여 다시 조회하세요.]")
            result.additional_kwargs[TRUNC_FLAG] = True
        result.content = text
        return result


def _run_model_calls(request: ModelRequest) -> int:
    n = (request.state or {}).get("run_model_call_count") if isinstance(request.state, dict) else None
    if isinstance(n, int):
        return n
    count = 0
    for m in reversed(request.messages):
        if isinstance(m, HumanMessage):
            break
        if isinstance(m, AIMessage):
            count += 1
    return count


class FinalAnswerGuardMiddleware(AgentMiddleware):
    def __init__(self, max_model_calls: int):
        super().__init__()
        self.max_calls = max_model_calls

    def wrap_model_call(self, request: ModelRequest, handler):
        if _run_model_calls(request) >= self.max_calls - 1:
            ctx: RunContext | None = getattr(request.runtime, "context", None)
            if ctx is not None:
                ctx.forced_final = True
            sys_text = request.system_message.content if request.system_message else ""
            request = request.override(
                tools=[],
                system_message=SystemMessage(content=f"{sys_text}\n\n# 중요\n{FINAL_ANSWER_INSTRUCTION}"),
                messages=list(request.messages) + [HumanMessage(content=FINAL_ANSWER_INSTRUCTION)],
            )
        return handler(request)


def extract_text(msg: Any) -> str:
    c = getattr(msg, "content", msg)
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in c)
    return str(c)
