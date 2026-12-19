"""GLM chat model, called through its OpenAI-compatible API."""

from __future__ import annotations

from langchain_openai import ChatOpenAI

from claims_assistant.config import Settings, load_settings


def get_llm(settings: Settings | None = None) -> ChatOpenAI:
    settings = settings or load_settings()
    return ChatOpenAI(
        model=settings.glm_model,
        api_key=settings.glm_api_key,
        base_url=settings.glm_base_url,
        temperature=0,
        timeout=60,
        max_retries=3,
    )
