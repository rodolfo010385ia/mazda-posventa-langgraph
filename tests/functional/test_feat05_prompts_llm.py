"""Pruebas funcionales de FEAT-05: metadatos de modelo y compatibilidad bind_tools."""

from __future__ import annotations

import json
from typing import Literal

import pytest
from langchain_core.runnables import Runnable
from pydantic import SecretStr

from src.agent.config.llm import build_chat_model, describe_active_model
from src.agent.config.settings import AgentSettings
from src.agent.tools.catalog_rules import build_catalog_rules_tool
from src.agent.tools.fastapi_client import build_supervised_fastapi_action_tool
from src.agent.tools.health_rules import build_health_evaluation_tool


def _make_settings(
    *,
    llm_provider: Literal["google", "groq"] = "google",
    gemini_api_key: str | None = None,
    groq_api_key: str | None = None,
) -> AgentSettings:
    """Construye AgentSettings aislado sin depender de un archivo .env local."""
    return AgentSettings(
        _env_file=None,
        llm_provider=llm_provider,
        gemini_api_key=SecretStr(gemini_api_key) if gemini_api_key is not None else None,
        groq_api_key=SecretStr(groq_api_key) if groq_api_key is not None else None,
    )


@pytest.mark.parametrize(
    ("llm_provider", "gemini_key", "groq_key", "expected_provider", "expected_model"),
    [
        (
            "google",
            "AIzaSySyntheticFunctionalGoogle001",
            None,
            "google",
            "gemini-2.5-flash",
        ),
        (
            "google",
            "REEMPLAZAR_GEMINI_KEY",
            "gsk_synthetic_functional_groq_001",
            "groq",
            "llama-3.3-70b-versatile",
        ),
        (
            "groq",
            None,
            "gsk_synthetic_functional_groq_002",
            "groq",
            "llama-3.3-70b-versatile",
        ),
        (
            "groq",
            "AIzaSySyntheticFunctionalGoogle002",
            "YOUR_GROQ_KEY",
            "google",
            "gemini-2.5-flash",
        ),
        (
            "google",
            None,
            None,
            "google",
            "gemini-2.5-flash",
        ),
    ],
)
def test_describe_active_model_all_five_scenarios_without_leaking_secrets(
    llm_provider: Literal["google", "groq"],
    gemini_key: str | None,
    groq_key: str | None,
    expected_provider: str,
    expected_model: str,
) -> None:
    """Verifica describe_active_model en los 5 escenarios sin exponer ninguna API key."""
    settings = _make_settings(
        llm_provider=llm_provider,
        gemini_api_key=gemini_key,
        groq_api_key=groq_key,
    )
    metadata = describe_active_model(settings)

    assert set(metadata.keys()) == {"provider", "model_name", "temperature"}
    assert metadata == {
        "provider": expected_provider,
        "model_name": expected_model,
        "temperature": "0.0",
    }
    assert all(isinstance(k, str) and isinstance(v, str) for k, v in metadata.items())

    serialized = json.dumps(metadata, ensure_ascii=False)
    for secret_candidate in (gemini_key, groq_key):
        if secret_candidate:
            assert secret_candidate not in serialized
    assert "api_key" not in serialized.casefold()


@pytest.mark.parametrize(
    ("llm_provider", "gemini_key", "groq_key"),
    [
        ("google", "AIzaSySyntheticBindToolsGoogle001", None),
        ("groq", None, "gsk_synthetic_bind_tools_groq_001"),
    ],
)
def test_build_chat_model_supports_bind_tools_with_project_tools(
    llm_provider: Literal["google", "groq"],
    gemini_key: str | None,
    groq_key: str | None,
) -> None:
    """Comprueba que las instancias reales de Google y Groq aceptan bind_tools sin red."""
    settings = _make_settings(
        llm_provider=llm_provider,
        gemini_api_key=gemini_key,
        groq_api_key=groq_key,
    )
    model = build_chat_model(settings)
    tools = [
        build_health_evaluation_tool(),
        build_catalog_rules_tool(),
        build_supervised_fastapi_action_tool(settings),
    ]

    bound_model = model.bind_tools(tools)

    assert isinstance(bound_model, Runnable)
    assert hasattr(bound_model, "invoke")
    assert hasattr(bound_model, "kwargs")
    assert "tools" in bound_model.kwargs
    assert len(bound_model.kwargs["tools"]) == 3
