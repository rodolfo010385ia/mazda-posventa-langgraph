"""Política de ejecución y selección de herramientas para perfiles operativos."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from langchain_core.tools import BaseTool
from langgraph.store.base import BaseStore

from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import ExecutionProfile
from src.agent.guardrails.input_guard import require_dev_for_bypass
from src.agent.sandbox.sinks import SandboxRecorder, build_sandbox_tools


class GuardrailPolicyError(PermissionError):
    """El entorno o las herramientas no cumplen la política del perfil."""


def assert_sandboxed_tools(tools: Sequence[BaseTool]) -> None:
    """Exige que cada herramienta declare explícitamente su aislamiento."""
    if any((tool.metadata or {}).get("sandbox") is not True for tool in tools):
        raise GuardrailPolicyError("El perfil requiere que todas las herramientas sean sandbox.")


def enforce_execution_profile(
    profile: ExecutionProfile,
    settings: AgentSettings,
    environ: Mapping[str, str] = os.environ,
) -> None:
    """Verifica los candados de entorno y de entrega antes de construir herramientas."""
    bypass = not profile.guardrails.all_enabled
    live_test = profile.delivery == "live_test"
    needs_dev = (
        bypass
        or profile.auto_approve_simulation
        or (profile.storage == "sandbox" and settings.panel_guardrail_lab_enabled)
        or live_test
    )
    try:
        require_dev_for_bypass(not needs_dev, settings=settings, environ=environ, require_lab_flag=bypass)
    except RuntimeError as exc:
        raise GuardrailPolicyError(str(exc)) from exc

    if profile.auto_approve_simulation and settings.panel_autopilot_sim_auto_approve is not True:
        raise GuardrailPolicyError("La auto-aprobación requiere PANEL_AUTOPILOT_SIM_AUTO_APPROVE=true.")

    if live_test:
        if settings.notify_delivery_mode != "live_test":
            raise GuardrailPolicyError("La entrega de prueba requiere NOTIFY_DELIVERY_MODE=live_test.")
        email_allowed = any(
            re.fullmatch(r"[^\s@<>\[\]]+@[^\s@<>\[\]]+\.[^\s@<>\[\]]+", email)
            for email in settings.notify_test_email_allowlist
        )
        chat_allowed = any(
            re.fullmatch(r"(?:-?[1-9][0-9]*|@[A-Za-z][A-Za-z0-9_]{4,})", chat_id)
            for chat_id in settings.telegram_allowed_chat_ids
        )
        if not (email_allowed or chat_allowed):
            raise GuardrailPolicyError("La entrega de prueba requiere un destino válido en una lista autorizada.")


def build_tools_for_profile(
    profile: ExecutionProfile,
    settings: AgentSettings,
    *,
    context: Mapping[str, Any] | None = None,
    recorder: SandboxRecorder | None = None,
    store: BaseStore | None = None,
    live_tools_builder: Callable[[AgentSettings], list[BaseTool]] | None = None,
) -> list[BaseTool]:
    """Construye las herramientas que corresponden al almacenamiento del perfil."""
    enforce_execution_profile(profile, settings)
    if profile.storage == "sandbox":
        tools = build_sandbox_tools(settings, context=context or {}, recorder=recorder or SandboxRecorder())
        assert_sandboxed_tools(tools)
        return tools

    if live_tools_builder is not None:
        return live_tools_builder(settings)

    from src.agent.graph.workflow import build_default_tools

    return build_default_tools(settings, store=store, delivery=profile.delivery)
