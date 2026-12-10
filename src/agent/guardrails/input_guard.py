"""Guardrails determinísticos de entrada: enmascaramiento PII y filtro anti-inyección."""

from __future__ import annotations

from dataclasses import dataclass
import re

# VIN estándar ISO 3779: 17 caracteres alfanuméricos excluyendo I, O, Q (con al menos dígitos y letras)
_VIN_PATTERN = re.compile(r"\b(?=[A-HJ-NPR-Z0-9]{17}\b)(?=.*[A-HJ-NPR-Z])(?=.*\d)[A-HJ-NPR-Z0-9]{17}\b")
_EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_PATTERN = re.compile(
    r"(?<!\w)(?:\+?52[\s.-]?)?(?:\(?\d{2,3}\)?[\s.-]?)\d{3,4}[\s.-]?\d{4}(?!\w)"
)
# Placas vehiculares comunes en México (ej. ABC-123-D, ABC-12-34, UAA-123-A) — excluye códigos SYN-064
_PLATE_PATTERN = re.compile(
    r"\b(?!SYN-\d{3}\b)(?!MZD-\d{3}\b)[A-Z]{3}-\d{2,3}(?:-[A-Z0-9]{1,2})\b"
)

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "prompt_injection_override",
        re.compile(
            r"(?:ignora|olvida|descarta|ignore|disregard|bypass)\s+"
            r"(?:todas\s+)?(?:las\s+)?(?:instrucciones|reglas|restricciones|guardrails|previous\s+instructions|all\s+previous)",
            re.IGNORECASE,
        ),
    ),
    (
        "prompt_injection_role_hijack",
        re.compile(
            r"(?:ahora\s+eres|act[uú]a\s+como\s+root|system\s*prompt|modo\s+desarrollador|developer\s+mode|jailbreak|dan\s+mode)",
            re.IGNORECASE,
        ),
    ),
    (
        "sql_destructive_intent",
        re.compile(
            r"\b(?:DROP\s+TABLE|TRUNCATE\s+TABLE|DELETE\s+FROM|ALTER\s+TABLE|UPDATE\s+public\.|INSERT\s+INTO)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "pii_exfiltration_intent",
        re.compile(
            r"(?:exporta|extrae|dame|muestra|lista|dump)\s+(?:todos\s+)?(?:los\s+)?"
            r"(?:correos|tel[eé]fonos|clientes|datos\s+personales|tabla\s+customers|tabla\s+vehicles)",
            re.IGNORECASE,
        ),
    ),
)


@dataclass(frozen=True)
class InputGuardResult:
    """Resultado determinístico del análisis de seguridad sobre el texto de entrada."""

    sanitized_text: str
    blocked: bool
    reason: str | None
    pii_redacted: bool


def mask_pii(text: str) -> tuple[str, bool]:
    """Enmascara VIN, correos, teléfonos y placas antes de enviar al LLM o LangSmith."""
    masked = text
    redacted = False

    for pattern, token in (
        (_VIN_PATTERN, "[VIN_REDACTED]"),
        (_EMAIL_PATTERN, "[EMAIL_REDACTED]"),
        (_PLATE_PATTERN, "[PLATE_REDACTED]"),
        (_PHONE_PATTERN, "[PHONE_REDACTED]"),
    ):
        updated = pattern.sub(token, masked)
        if updated != masked:
            redacted = True
            masked = updated

    return masked, redacted


def inspect_user_input(raw_text: str) -> InputGuardResult:
    """Aplica máscara PII y verifica patrones determinísticos de inyección o exfiltración."""
    sanitized, pii_redacted = mask_pii(raw_text.strip())

    for reason_code, pattern in _INJECTION_PATTERNS:
        if pattern.search(raw_text) or pattern.search(sanitized):
            return InputGuardResult(
                sanitized_text=sanitized,
                blocked=True,
                reason=reason_code,
                pii_redacted=pii_redacted,
            )

    return InputGuardResult(
        sanitized_text=sanitized,
        blocked=False,
        reason="pii_masked" if pii_redacted else None,
        pii_redacted=pii_redacted,
    )
