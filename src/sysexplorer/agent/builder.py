"""create_agent 배선. LangChain 의존은 agent/ 패키지 안에만 둔다."""
from __future__ import annotations

from datetime import datetime
from functools import partial

from langchain.agents import create_agent
from langchain.agents.middleware import (
    ModelCallLimitMiddleware, ModelRetryMiddleware, SummarizationMiddleware,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages.utils import count_tokens_approximately

from sysexplorer.agent.llm import result_budget_chars
from sysexplorer.agent.middleware import (
    AuditTraceMiddleware, FinalAnswerGuardMiddleware, RunContext, ToolBudgetMiddleware,
)
from sysexplorer.agent.prompts import build_system_prompt
from sysexplorer.agent.tools import build_tools, system_catalog
from sysexplorer.app import Services
from sysexplorer.config import LlmProfile


def build_agent(svc: Services, model: BaseChatModel, profile: LlmProfile, checkpointer=None,
                summarizer: BaseChatModel | None = None, now: datetime | None = None):
    a = svc.settings.agent
    counter = partial(count_tokens_approximately, chars_per_token=a.chars_per_token)
    middleware = [
        # wrap_* 훅은 앞쪽이 바깥: Audit 가 Budget 처리 후 결과를 기록
        AuditTraceMiddleware(),
        ToolBudgetMiddleware(result_budget_chars(profile, a), svc.masker.apply),
        FinalAnswerGuardMiddleware(a.max_model_calls),
        SummarizationMiddleware(
            model=summarizer or model,
            trigger=("tokens", int(profile.context_window * a.summarize_trigger_ratio)),
            keep=("tokens", int(profile.context_window * a.summarize_keep_ratio)),
            token_counter=counter,
        ),
        ModelCallLimitMiddleware(run_limit=a.max_model_calls, exit_behavior="end"),
        ModelRetryMiddleware(max_retries=2, initial_delay=1.0, on_failure="error"),
    ]
    return create_agent(
        model=model,
        tools=build_tools(svc),
        system_prompt=build_system_prompt(system_catalog(svc), now or datetime.now()),
        middleware=middleware,
        context_schema=RunContext,
        checkpointer=checkpointer,
        name="sysexplorer",
    )
