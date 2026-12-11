"""LLM 프로필 → ChatOpenAI (OpenAI 호환 게이트웨이), 컨텍스트 예산 계산."""
from __future__ import annotations

import os
from typing import Mapping

from langchain_core.language_models import BaseChatModel

from sysexplorer.config import AgentSettings, LlmProfile
from sysexplorer.services.http_template import parse_verify


def make_chat_model(profile: LlmProfile, env: Mapping[str, str] | None = None, http_client=None) -> BaseChatModel:
    from langchain_openai import ChatOpenAI

    env = os.environ if env is None else env
    base_url = env.get(profile.base_url_env) or None
    api_key = env.get(profile.api_key_env) or "EMPTY"  # 키 없는 사내 게이트웨이 허용
    if http_client is None:
        verify = parse_verify(profile.verify_ssl)
        if verify is not True:
            import httpx

            http_client = httpx.Client(verify=verify, timeout=profile.timeout_sec)
    return ChatOpenAI(
        model=profile.model,
        base_url=base_url,
        api_key=api_key,
        temperature=profile.temperature,
        max_tokens=profile.max_output_tokens,
        timeout=profile.timeout_sec,
        max_retries=2,
        use_responses_api=False,  # 사내 OpenAI 호환 서버는 대부분 chat/completions 만 지원
        http_client=http_client,
    )


def result_budget_chars(profile: LlmProfile, agent: AgentSettings) -> int:
    """도구 결과 1건 최대 글자 수 = clamp(context_window × chars_per_token × ratio, min, max)."""
    raw = int(profile.context_window * agent.chars_per_token * agent.tool_result_budget_ratio)
    return max(agent.tool_result_min_chars, min(agent.tool_result_max_chars, raw))
