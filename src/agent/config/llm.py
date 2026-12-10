"""Fábrica desacoplada de modelos LLM con soporte para Google Gemini y Groq."""

from __future__ import annotations

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq

from src.agent.config.settings import AgentSettings

_PLACEHOLDER_PREFIXES = ("REEMPLAZAR_", "YOUR_", "TU_")


def _has_valid_secret(raw_value: str | None) -> bool:
    if not raw_value:
        return False
    stripped = raw_value.strip()
    return bool(stripped) and not stripped.upper().startswith(_PLACEHOLDER_PREFIXES)


def build_chat_model(settings: AgentSettings) -> BaseChatModel:
    """Instancia el modelo de chat configurado con temperatura cero determinística."""
    gemini_key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None
    groq_key = settings.groq_api_key.get_secret_value() if settings.groq_api_key else None

    if settings.llm_provider == "google":
        if _has_valid_secret(gemini_key):
            return ChatGoogleGenerativeAI(
                model=settings.gemini_model,
                google_api_key=gemini_key,
                temperature=0.0,
                max_retries=2,
            )
        if _has_valid_secret(groq_key):
            return ChatGroq(
                model=settings.groq_model,
                api_key=groq_key,
                temperature=0.0,
                max_retries=2,
            )
        raise RuntimeError(
            "No se encontró GEMINI_API_KEY válida (ni GROQ_API_KEY de respaldo) en la configuración."
        )

    if _has_valid_secret(groq_key):
        return ChatGroq(
            model=settings.groq_model,
            api_key=groq_key,
            temperature=0.0,
            max_retries=2,
        )
    if _has_valid_secret(gemini_key):
        return ChatGoogleGenerativeAI(
            model=settings.gemini_model,
            google_api_key=gemini_key,
            temperature=0.0,
            max_retries=2,
        )
    raise RuntimeError(
        "No se encontró GROQ_API_KEY válida (ni GEMINI_API_KEY de respaldo) en la configuración."
    )
