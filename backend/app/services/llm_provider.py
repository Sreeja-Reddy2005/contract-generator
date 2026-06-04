"""Central chat LLM provider selection."""

from __future__ import annotations

from importlib.util import find_spec

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_openai import ChatOpenAI

from app.core.config import Settings, get_settings


def _groq_key(settings: Settings) -> str:
    return settings.groq_api_key or settings.grok_api_key


def has_llm_configured(settings: Settings | None = None) -> bool:
    settings = settings or get_settings()
    provider = settings.llm_provider.lower().strip()
    if provider == "groq":
        return bool(_groq_key(settings)) and find_spec("langchain_groq") is not None
    return bool(settings.openai_api_key)


def get_chat_model(
    temperature: float = 0,
    settings: Settings | None = None,
) -> BaseChatModel:
    settings = settings or get_settings()
    provider = settings.llm_provider.lower().strip()

    if provider == "groq":
        from langchain_groq import ChatGroq

        return ChatGroq(
            model=settings.groq_model,
            api_key=_groq_key(settings),
            temperature=temperature,
        )

    return ChatOpenAI(
        model=settings.openai_model,
        api_key=settings.openai_api_key,
        temperature=temperature,
    )
