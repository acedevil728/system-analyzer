"""스크립트형 가짜 Chat 모델: 미리 정한 응답(도구 호출/답변)을 순서대로 반환하고, 호출 시 바인딩된 도구를 기록."""
from __future__ import annotations

import itertools
from typing import Any, Callable

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

_ids = itertools.count(1)


def call(tool_name: str, /, **args) -> dict:
    return {"name": tool_name, "args": args, "id": f"call_{next(_ids)}", "type": "tool_call"}


def tools_msg(*calls: dict, text: str = "") -> AIMessage:
    return AIMessage(content=text, tool_calls=list(calls))


class ScriptedChatModel(BaseChatModel):
    script: list[Any]
    shared: dict = {}
    bound: list[str] = []

    def __init__(self, script: list[AIMessage | Callable[[list[BaseMessage], list[str]], AIMessage]], **kw):
        super().__init__(script=script, shared={"i": 0, "calls": []}, bound=[], **kw)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    @property
    def calls(self) -> list[dict]:
        return self.shared["calls"]

    def bind_tools(self, tools, **kwargs):
        names = [getattr(t, "name", None) or (t.get("function", {}).get("name") if isinstance(t, dict) else str(t)) for t in tools]
        return self.model_copy(update={"bound": names})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.shared["calls"].append({"tools": list(self.bound), "messages": list(messages)})
        i = self.shared["i"]
        self.shared["i"] += 1
        if i < len(self.script):
            step = self.script[i]
            msg = step(messages, self.bound) if callable(step) else step
        else:
            msg = AIMessage(content="## 답변\n(스크립트 종료 기본 답변)")
        msg = msg.model_copy(update={"usage_metadata": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
                                     "id": f"run-{i}"})
        return ChatResult(generations=[ChatGeneration(message=msg)])
