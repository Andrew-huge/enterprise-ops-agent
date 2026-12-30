"""Factory for OpenAI-compatible LangChain chat models configured via environment variables."""

from __future__ import annotations

from langchain_openai import ChatOpenAI

from app.core.config import Settings


def build_chat_llm(settings: Settings) -> ChatOpenAI:
    """Instantiate a streaming ChatOpenAI client pointing to the configured endpoint."""
    return ChatOpenAI(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        temperature=settings.llm_temperature,
        timeout=settings.llm_timeout_seconds,
        streaming=True,
    )
