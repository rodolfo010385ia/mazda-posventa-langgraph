"""Fábrica desacoplada de modelos LLM con soporte para Google Gemini y Groq."""

from __future__ import annotations

from typing import Final, Literal

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq

from src.agent.config.settings import AgentSettings

_PLACEHOLDER_PREFIXES: Final[tuple[str, ...]] = ("REEMPLAZAR_", "YOUR_", "TU_")
_DEFAULT_TEMPERATURE: Final[float] = 0.0
_DEFAULT_MAX_RETRIES: Final[int] = 2


def _has_valid_secret(raw_value: str | None) -> bool:
    """Determina si una credencial existe y no corresponde a un marcador de plantilla."""
    if not raw_value:
        return False
    stripped = raw_value.strip()
    return bool(stripped) and not stripped.upper().startswith(_PLACEHOLDER_PREFIXES)


def _resolve_active_provider(
    settings: AgentSettings,
) -> tuple[Literal["google", "groq"], str, str | None]:
    """Resuelve proveedor, nombre de modelo y llave activa aplicando prioridad y respaldo."""
    gemini_key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None
    groq_key = settings.groq_api_key.get_secret_value() if settings.groq_api_key else None

    if settings.llm_provider == "google":
        if _has_valid_secret(gemini_key):
            return "google", settings.gemini_model, gemini_key.strip()  # type: ignore[union-attr]
        if _has_valid_secret(groq_key):
            return "groq", settings.groq_model, groq_key.strip()  # type: ignore[union-attr]
        return "google", settings.gemini_model, None

    if _has_valid_secret(groq_key):
        return "groq", settings.groq_model, groq_key.strip()  # type: ignore[union-attr]
    if _has_valid_secret(gemini_key):
        return "google", settings.gemini_model, gemini_key.strip()  # type: ignore[union-attr]
    return "groq", settings.groq_model, None


def describe_active_model(settings: AgentSettings) -> dict[str, str]:
    """Retorna metadatos seguros del proveedor y modelo activos sin exponer API keys."""
    provider, model_name, _ = _resolve_active_provider(settings)
    return {
        "provider": provider,
        "model_name": model_name,
        "temperature": f"{_DEFAULT_TEMPERATURE:.1f}",
    }


def build_chat_model(settings: AgentSettings) -> BaseChatModel:
    """Instancia el modelo de chat configurado con temperatura cero determinística."""
    provider, model_name, api_key = _resolve_active_provider(settings)

    if api_key is None:
        if settings.llm_provider == "google":
            raise RuntimeError(
                "No se encontró GEMINI_API_KEY válida (ni GROQ_API_KEY de respaldo) en la configuración."
            )
        raise RuntimeError(
            "No se encontró GROQ_API_KEY válida (ni GEMINI_API_KEY de respaldo) en la configuración."
        )

    if provider == "google":
        return ChatGoogleGenerativeAI(
            model=model_name,
            google_api_key=api_key,
            temperature=_DEFAULT_TEMPERATURE,
            max_retries=_DEFAULT_MAX_RETRIES,
        )

    return ChatGroq(
        model=model_name,
        api_key=api_key,
        temperature=_DEFAULT_TEMPERATURE,
        max_retries=_DEFAULT_MAX_RETRIES,
    )
