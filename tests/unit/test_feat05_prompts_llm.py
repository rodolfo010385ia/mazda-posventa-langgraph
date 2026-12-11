"""Pruebas unitarias de FEAT-05: prompts operativos versionados y fábrica LLM."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import pytest
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from pydantic import SecretStr

from src.agent.config.llm import build_chat_model
from src.agent.config.settings import AgentSettings
from src.agent.guardrails.tool_guard import ALLOWED_TOOL_NAMES
from src.agent.prompts.system_prompts import PROMPT_VERSION, build_system_prompt

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ACADEMIC_TERMS_REGEX = re.compile(
    r"r[uú]brica|unidad [34]|infotec|calificaci[oó]n|evaluaci[oó]n",
    re.IGNORECASE,
)


def _make_settings(
    *,
    llm_provider: Literal["google", "groq"] = "google",
    gemini_api_key: str | None = None,
    groq_api_key: str | None = None,
) -> AgentSettings:
    """Construye AgentSettings aislado sin leer .env local."""
    return AgentSettings(
        _env_file=None,
        llm_provider=llm_provider,
        gemini_api_key=SecretStr(gemini_api_key) if gemini_api_key is not None else None,
        groq_api_key=SecretStr(groq_api_key) if groq_api_key is not None else None,
    )


def test_prompt_version_is_v2() -> None:
    """Confirma que la constante PROMPT_VERSION corresponde a 2.1.0."""
    assert PROMPT_VERSION == "2.1.0"


def test_build_system_prompt_backward_compatible_with_four_args() -> None:
    """Mantiene retrocompatibilidad invocando solo los 4 argumentos originales."""
    prompt = build_system_prompt(
        mode="chat",
        active_routine="auditoria",
        dealer_code="SYN-064",
        historical_context=None,
    )
    assert "SYN-064" in prompt
    assert f"PROMPT_VERSION={PROMPT_VERSION}" in prompt
    assert "Sin incidentes previos registrados para esta sucursal." in prompt
    assert "DISPARADORES HITL ACTIVOS" not in prompt


@pytest.mark.parametrize("mode", ["chat", "tick"])
@pytest.mark.parametrize("active_routine", ["auditoria", "escalamiento"])
def test_build_system_prompt_all_four_mode_routine_combinations(
    mode: Literal["chat", "tick"],
    active_routine: Literal["auditoria", "escalamiento"],
) -> None:
    """Verifica el renderizado de las 4 combinaciones (chat|tick) x (auditoria|escalamiento)."""
    prompt_without_extras = build_system_prompt(
        mode=mode,
        active_routine=active_routine,
        dealer_code="SYN-064",
    )
    expected_mode_marker = (
        "BARRIDO AMBIENTAL PERIODICO (tick)"
        if mode == "tick"
        else "CONSULTA OPERATIVA INTERACTIVA (chat)"
    )
    expected_routine_marker = (
        "RUTINA ACTIVA: ESCALAMIENTO OPERATIVO."
        if active_routine == "escalamiento"
        else "RUTINA ACTIVA: AUDITORIA DE TALLER."
    )
    assert expected_mode_marker in prompt_without_extras
    assert expected_routine_marker in prompt_without_extras
    assert "DISPARADORES HITL ACTIVOS" not in prompt_without_extras

    mixed_history = [
        {
            "timestamp": "2026-12-10T01:00:00Z",
            "status": "alerta",
            "occupancy_pct": 45.0,
            "escalation_outcome": "pendiente",
        },
        {
            "timestamp": "2026-12-10T01:15:00Z",
            "tool_name": "registrar_accion_operativa_api",
            "decision": "approved",
            "hitl_reasons": ["proactive_campaign_lt_50"],
            "summary": "Propuesta de campaña proactiva aprobada.",
        },
        {
            "timestamp": "2026-12-10T01:30:00Z",
            "tool_name": "enviar_alerta_escalamiento",
            "decision": "rejected",
        },
        {"status": "critico"},
        {"timestamp": "2026-12-10T02:00:00Z", "occupancy_pct": 96.0},
        {"timestamp": "2026-12-10T02:10:00Z", "status": "excedente_no_incluido"},
    ]
    reasons = [
        "saturation_gte_95",
        "proactive_campaign_lt_50",
        "duration_gt_120",
        "critical_subsystem",
        "saturation_gte_95",
    ]
    prompt_with_extras = build_system_prompt(
        mode=mode,
        active_routine=active_routine,
        dealer_code="SYN-064",
        historical_context=mixed_history,
        hitl_trigger_reasons=reasons,
    )
    assert "DISPARADORES HITL ACTIVOS" in prompt_with_extras
    for reason in (
        "saturation_gte_95",
        "proactive_campaign_lt_50",
        "duration_gt_120",
        "critical_subsystem",
    ):
        assert f"- {reason}:" in prompt_with_extras
    assert prompt_with_extras.count("- saturation_gte_95:") == 1
    assert "auditoria_hitl: herramienta=registrar_accion_operativa_api" in prompt_with_extras
    assert "auditoria_hitl: herramienta=enviar_alerta_escalamiento" in prompt_with_extras
    assert "estado=critico, ocupacion=n/a%, escalamiento=ninguno" in prompt_with_extras
    assert "excedente_no_incluido" not in prompt_with_extras


def test_build_system_prompt_disambiguates_all_six_allowed_tools_and_blocks_pii_tables() -> None:
    """Asegura presencia y desambiguación de las 6 herramientas y prohibición de tablas PII."""
    prompt = build_system_prompt(
        mode="chat",
        active_routine="auditoria",
        dealer_code="SYN-064",
    )
    assert len(ALLOWED_TOOL_NAMES) == 7
    for tool_name in ALLOWED_TOOL_NAMES:
        assert f"- {tool_name}:" in prompt

    assert "POST /api/v1/monitoring/supervised-actions" in prompt
    assert "S1-S12" in prompt
    assert "human_decision='rejected'" in prompt

    for pii_table in ("customers", "vehicles"):
        matches = [
            line for line in prompt.splitlines() if pii_table in line.casefold()
        ]
        assert matches, f"Se esperaba mención de prohibición para {pii_table}"
        assert all("nunca consultes" in line.casefold() for line in matches)


def test_build_system_prompt_masks_pii_in_dynamic_inputs() -> None:
    """Enmascara VIN, placa, correo y teléfono en dealer_code, historial y motivos HITL."""
    vin = "3MZBN1U79JM123456"
    plate = "ABC-123-D"
    email = "cliente.prueba@ejemplo.com"
    phone = "+52 55 1234 5678"

    prompt = build_system_prompt(
        mode="tick",
        active_routine="escalamiento",
        dealer_code=f"SYN-064 {email}",
        historical_context=[
            {
                "timestamp": "2026-12-10T02:00:00Z",
                "tool_name": "enviar_alerta_escalamiento",
                "decision": "rejected",
                "hitl_reasons": [f"contacto {phone}"],
                "summary": f"Unidad con VIN {vin} y placa {plate}.",
            }
        ],
        hitl_trigger_reasons=[f"critical_subsystem:{vin}:{plate}:{email}:{phone}"],
    )

    for secret_pii in (vin, plate, email, phone):
        assert secret_pii not in prompt
    assert "[EMAIL_REDACTED]" in prompt
    assert "[VIN_REDACTED]" in prompt
    assert "[PLATE_REDACTED]" in prompt
    assert "[PHONE_REDACTED]" in prompt


def test_no_academic_vocabulary_in_source_or_rendered_prompts() -> None:
    """Confirma 0 coincidencias de términos académicos en código fuente y prompts renderizados."""
    source_files = (
        _REPO_ROOT / "src/agent/prompts/system_prompts.py",
        _REPO_ROOT / "src/agent/config/llm.py",
    )
    for file_path in source_files:
        content = file_path.read_text(encoding="utf-8")
        assert _ACADEMIC_TERMS_REGEX.findall(content) == [], f"Término prohibido en {file_path}"

    for mode in ("chat", "tick"):
        for routine in ("auditoria", "escalamiento"):
            rendered = build_system_prompt(
                mode=mode,
                active_routine=routine,
                dealer_code="SYN-064",
                hitl_trigger_reasons=[
                    "saturation_gte_95",
                    "proactive_campaign_lt_50",
                    "duration_gt_120",
                    "critical_subsystem",
                ],
            )
            assert _ACADEMIC_TERMS_REGEX.findall(rendered) == []


def test_build_chat_model_google_primary() -> None:
    """Selecciona ChatGoogleGenerativeAI determinístico cuando GEMINI_API_KEY es válida."""
    settings = _make_settings(
        llm_provider="google",
        gemini_api_key="AIzaSySyntheticTestKeyForGoogle0001",
    )
    model = build_chat_model(settings)
    assert isinstance(model, ChatGoogleGenerativeAI)
    assert model.temperature == 0.0
    assert model.max_retries == 2


def test_build_chat_model_google_fallback_to_groq() -> None:
    """Hace fallback automático de Google a Groq cuando solo GROQ_API_KEY es válida."""
    settings = _make_settings(
        llm_provider="google",
        gemini_api_key="REEMPLAZAR_CON_LLAVE_GEMINI",
        groq_api_key="gsk_synthetic_test_key_for_groq_0001",
    )
    model = build_chat_model(settings)
    assert isinstance(model, ChatGroq)
    assert model.temperature == pytest.approx(0.0, abs=1e-7)
    assert model.max_retries == 2


def test_build_chat_model_groq_primary() -> None:
    """Selecciona ChatGroq determinístico cuando llm_provider='groq' y la llave es válida."""
    settings = _make_settings(
        llm_provider="groq",
        groq_api_key="gsk_synthetic_test_key_for_groq_0002",
    )
    model = build_chat_model(settings)
    assert isinstance(model, ChatGroq)
    assert model.temperature == pytest.approx(0.0, abs=1e-7)
    assert model.max_retries == 2


def test_build_chat_model_groq_fallback_to_google() -> None:
    """Hace fallback automático de Groq a Google cuando solo GEMINI_API_KEY es válida."""
    settings = _make_settings(
        llm_provider="groq",
        groq_api_key="your_groq_key_here",
        gemini_api_key="AIzaSySyntheticTestKeyForGoogle0002",
    )
    model = build_chat_model(settings)
    assert isinstance(model, ChatGoogleGenerativeAI)
    assert model.temperature == 0.0
    assert model.max_retries == 2


@pytest.mark.parametrize("provider", ["google", "groq"])
@pytest.mark.parametrize(
    "bad_key",
    [
        None,
        "",
        "   ",
        "REEMPLAZAR_API_KEY",
        "reemplazar_api_key",
        "YOUR_API_KEY_HERE",
        "your_api_key_here",
        "TU_LLAVE_SECRETA",
        "tu_llave_secreta",
    ],
)
def test_build_chat_model_rejects_missing_or_placeholder_keys_without_leaking(
    provider: Literal["google", "groq"],
    bad_key: str | None,
) -> None:
    """Lanza RuntimeError limpio sin exponer valores de credenciales cuando no hay llaves válidas."""
    settings = _make_settings(
        llm_provider=provider,
        gemini_api_key=bad_key,
        groq_api_key=bad_key,
    )
    with pytest.raises(RuntimeError) as exc_info:
        build_chat_model(settings)

    error_message = str(exc_info.value)
    if bad_key and bad_key.strip():
        assert bad_key.strip() not in error_message
