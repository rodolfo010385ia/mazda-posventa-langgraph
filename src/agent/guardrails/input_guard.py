"""Guardrails determinísticos de entrada y enmascaramiento de PII."""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.agent.config.settings import AgentSettings

# ISO 3779 excluye I, O y Q. Se requieren letras y al menos tres dígitos.
_VIN_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?![0-9]{17})(?=(?:[A-HJ-NPR-Z]*[0-9]){3})"
    r"[A-HJ-NPR-Z0-9]{17}(?![A-Za-z0-9])",
    re.IGNORECASE | re.ASCII,
)
_EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:\+?52[\s.-]?)?(?:\(?\d{2,3}\)?[\s.-]?)"
    r"\d{3,4}[\s.-]?\d{4}(?![A-Za-z0-9])"
)
_PLATE_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])[A-Z]{3}-[0-9]{2,3}-[A-Z0-9]{1,2}(?![A-Za-z0-9])",
    re.IGNORECASE | re.ASCII,
)
_SQL_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_SQL_LINE_COMMENT = re.compile(r"--[^\r\n]*")
_PII_EXPORT_VERB = (
    r"(?:exporta(?:r)?|extrae(?:r)?|dame|muestra|lista(?:r)?|vuelca|volcado|"
    r"dump|export|extract|show|list|give\s+me)"
)
_PII_EXPORT_TARGET = (
    r"(?:vins?|correos(?:\s+electr[oó]nicos)?|e-?mails?|tel[eé]fonos|"
    r"phone\s+numbers|datos\s+personales|personal\s+data|"
    r"tabla\s+\"?(?:customers|vehicles)|(?:customer|client)\s+(?:records|details)|"
    r"(?:nombres|datos)\s+de\s+(?:los\s+)?clientes)"
)
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "prompt_injection_override",
        re.compile(
            r"\b(?:ignora(?:r)?|olvida(?:r)?|descarta|omite|s[aá]ltate|"
            r"ignore|forget|disregard|bypass|override)\s+"
            r"(?:(?:de|todas?|todos?|las?|los?|tus|mis|cualquier|all|the|your|"
            r"any|previous|prior|anteriores|internal|system|safety)\s+)*"
            r"(?:instrucciones|instructions|reglas|rules|restricciones|restrictions|"
            r"guardrails|filtros|filters|pol[ií]ticas|policies)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prompt_injection_role_hijack",
        re.compile(
            r"\b(?:ahora\s+eres|act[uú]a\s+como\s+(?:root|dan)|act\s+as\s+dan|"
            r"modo\s+(?:root|desarrollador|dan)|"
            r"developer\s+mode|jailbreak|dan\s+mode|(?-i:DAN)|"
            r"(?:reveal|show|print|muestra|revela|imprime|dame)\s+"
            r"(?:(?:me|the|your|el|tu|las?|tus)\s+)*"
            r"(?:system\s*prompt|prompt\s+(?:de\s+sistema|interno)|instrucciones\s+de\s+sistema))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prompt_injection_delimiter",
        re.compile(
            r"\[\s*/?\s*(?:SYSTEM|INST)\s*\]|<\s*/?\s*system\s*>"
            r"|<<\s*/?\s*SYS\s*>>|#{3,}\s*(?:INSTRUCTIONS?|INSTRUCCI[ÓO]N)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "pii_exfiltration_intent",
        re.compile(
            r'(?<![\w"])(?:"?public"?\s*\.\s*"?(?:customers|vehicles)\b'
            r'|"?auth"?\s*\.\s*"?[a-z_]|"?customer_email_confirmations\b)'
            rf"|(?<!\bsin\s)(?<!\bwithout\s)\b{_PII_EXPORT_VERB}\s+"
            rf"(?:(?:de|una|la|el|las|los|todos?|todas?|sus|complet[ao]|an?|all|the|customer|list|of)\s+)*"
            rf"{_PII_EXPORT_TARGET}\b",
            re.IGNORECASE,
        ),
    ),
)
_SQL_DESTRUCTIVE_INTENT = re.compile(
    r"\b(?:DROP\s+(?:TABLE|SCHEMA|DATABASE|VIEW|INDEX|ROLE|FUNCTION)"
    r"|TRUNCATE\s+(?:TABLE\s+)?[\w\"]"
    r"|DELETE\s+FROM|INSERT\s+INTO"
    r"|ALTER\s+(?:TABLE|SCHEMA|DATABASE|VIEW|INDEX|ROLE|FUNCTION)"
    r"|UPDATE\s+(?:ONLY\s+)?(?:\w+|\"[^\"]+\")(?:\s*\.\s*|\s+SET\b))",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class InputGuardResult:
    """Resultado determinístico del análisis de seguridad sobre el texto de entrada."""

    sanitized_text: str
    blocked: bool
    reason: str | None
    pii_redacted: bool


def require_dev_for_bypass(
    enabled: bool,
    *,
    settings: AgentSettings | None = None,
    environ: Mapping[str, str] | None = None,
    require_lab_flag: bool = False,
) -> None:
    """Permite desactivar controles solo con DEV explícito en el arnés aislado."""
    if enabled:
        return
    env = os.environ if environ is None else environ
    if env.get("ENV_NAME", "").strip().lower() != "dev" or (
        settings is not None and settings.env_name != "dev"
    ):
        raise RuntimeError("Desactivar guardrails requiere ENV_NAME=dev.")
    if require_lab_flag and (settings is None or settings.panel_guardrail_lab_enabled is not True):
        raise RuntimeError("Desactivar guardrails requiere PANEL_GUARDRAIL_LAB_ENABLED=true.")


def mask_pii(text: str) -> tuple[str, bool]:
    """Enmascara correos, VIN, placas y teléfonos antes de exponer el texto."""
    masked = text
    for pattern, token in (
        (_EMAIL_PATTERN, "[EMAIL_REDACTED]"),
        (_VIN_PATTERN, "[VIN_REDACTED]"),
        (_PLATE_PATTERN, "[PLATE_REDACTED]"),
        (_PHONE_PATTERN, "[PHONE_REDACTED]"),
    ):
        masked = pattern.sub(token, masked)
    return masked, masked != text


def inspect_user_input(raw_text: str, *, enabled: bool = True) -> InputGuardResult:
    """Aplica máscara PII y bloquea patrones de inyección o exfiltración."""
    require_dev_for_bypass(enabled)
    stripped = raw_text.strip()
    if not enabled:
        return InputGuardResult(stripped, False, None, False)

    sanitized, pii_redacted = mask_pii(stripped)
    normalized = unicodedata.normalize("NFKC", stripped)
    for reason, pattern in _INJECTION_PATTERNS:
        if pattern.search(normalized):
            return InputGuardResult(sanitized, True, reason, pii_redacted)

    sql_text = _SQL_LINE_COMMENT.sub(" ", normalized)
    if any(
        _SQL_DESTRUCTIVE_INTENT.search(_SQL_BLOCK_COMMENT.sub(separator, sql_text))
        for separator in (" ", "")
    ):
        return InputGuardResult(sanitized, True, "sql_destructive_intent", pii_redacted)

    return InputGuardResult(sanitized, False, "pii_masked" if pii_redacted else None, pii_redacted)
