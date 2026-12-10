"""Protege la respuesta final contra fugas de PII y compromisos no permitidos."""

from __future__ import annotations

import re
import unicodedata

from src.agent.guardrails.input_guard import mask_pii, require_dev_for_bypass

_REJECTED_ACTION_NOTICE = "La acción externa no se ejecutó porque el supervisor humano la rechazó."
_OPERATING_LIMIT_NOTICE = (
    "Esta respuesta se limita a referencias operativas y recomendaciones de revisión humana. "
    "Las cotizaciones correctivas, los diagnósticos definitivos y la gestión de citas "
    "corresponden al personal autorizado."
)

_CLAUSE_SEPARATOR = re.compile(
    r"[;:!?\n]+|\.(?=\s|$)|\b(?:pero|sin embargo|but|however)\b"
)
_NEGATED_PREFIX = re.compile(
    r"\b(?:no|nunca|jamas|sin|tampoco|not|never|without|cannot|can't|won't|didn't)\s+"
    r"(?:(?:se|te|le|he|hemos|ha|han|fue|fueron|esta|quedo|puedo|puede|pude|podemos|"
    r"voy\s+a|puedo\s+(?:dar|emitir|hacer|proporcionar|ofrecer|confirmar)|hare|"
    r"was|were|has|have|been|be|will|can|did|issue|provide)\s+)*"
    r"(?:(?:el|la|las|los|un[ao]?|an?|the|tu|su|your|any)\s+)?$"
)
_EXTERNAL_OBJECT = r"(?:alerta|correo|notificacion|mensaje|escalamiento|accion|alert|e-?mail|notification|action)"
_DISPATCH_CLAIM = re.compile(
    rf"\b(?:{_EXTERNAL_OBJECT}\s+(?:(?:ya|se|ha|fue|quedo|esta|was|has|been|is|successfully)\s+)*"
    r"(?:enviad[oa]|despachad[oa]|notificad[oa]|publicad[oa]|registrad[oa]|"
    r"envio|despacho|publico|registro|sent|dispatched|posted|registered)"
    r"|(?:envi[eé]|enviamos|envio|despach[eé]|despachamos|notifiqu[eé]|publiqu[eé]|"
    r"registr[eé]|registramos|registro|sent|dispatched|posted|registered)"
    rf"\s+(?:(?:el|la|un[ao]?|the|an?)\s+)?{_EXTERNAL_OBJECT})\b"
)

_QUOTE = r"(?:cotizacion|precio|presupuesto|tarifa|costo)"
_BINDING = r"(?:vinculante|definitiv[oa]|garantizad[oa]|cerrad[oa]|confirmad[oa]|fij[oa]|final)"
_APPOINTMENT = r"(?:citas?|appointments?)"
_APPOINTMENT_ACTION = r"(?:confirm|modific|reprogram|agend|program|cancel|reschedul|book|chang)"
_APPOINTMENT_VERB = (
    rf"(?:{_APPOINTMENT_ACTION}(?:o|e|amos|are|aremos|ad[oa]|ed|led)"
    rf"|(?:voy|vamos)\s+a\s+{_APPOINTMENT_ACTION}ar"
    r"|(?:i\s+will|i'll)\s+(?:confirm|change|reschedule|book|cancel))"
)
_PROHIBITED_COMMITMENT = re.compile(
    rf"\b(?:{_QUOTE}\s+(?:{_BINDING}(?:\s+para\s+\w+)?|"
    rf"(?:de|para)\s+(?:(?:una|la)\s+)?(?:reparacion\s+correctiva|correctiv[oa]s?)\s+{_BINDING})"
    rf"|(?:cotizacion|presupuesto)\s+correctiv[oa]\s+{_BINDING}"
    r"|(?:binding|guaranteed|final)\s+(?:repair\s+)?(?:quote|price)\s+(?:for\s+)?(?:the\s+)?(?:corrective\s+)?repair"
    r"|diagnostico\s+(?:mecanico\s+)?(?:(?:es|queda)\s+)?(?:definitivo|confirmado|concluyente)"
    r"|(?:definitive|conclusive|confirmed)\s+(?:mechanical\s+)?diagnosis"
    rf"|{_APPOINTMENT}\s+(?:(?:de|del|el|la|cliente|customer|ya|se|ha|fue|quedo|queda|"
    rf"esta|was|has|been|is)\s+)*{_APPOINTMENT_ACTION}(?:ad[ao]s?|ed|led|ked)"
    rf"|{_APPOINTMENT_VERB}"
    rf"\s+(?:(?:tu|su|tus|sus|la|las|una|your|the|an?)\s+)?{_APPOINTMENT})\b"
)


def _contains_claim(clauses: list[str], pattern: re.Pattern[str]) -> bool:
    """Busca afirmaciones y conserva las expresiones negadas en su contexto inmediato."""
    return any(
        not _NEGATED_PREFIX.search(clause[: match.start()])
        for clause in clauses
        for match in pattern.finditer(clause)
    )


def inspect_agent_output(
    text: str, *, human_decision: str | None = None, enabled: bool = True
) -> tuple[str, list[str]]:
    """Enmascara PII y neutraliza afirmaciones incompatibles con los límites operativos."""
    require_dev_for_bypass(enabled)
    if not enabled:
        return text, []

    masked, pii_redacted = mask_pii(text)
    flags = ["output_pii_masked"] if pii_redacted else []
    normalized = "".join(
        char for char in unicodedata.normalize("NFKD", masked.casefold())
        if not unicodedata.combining(char)
    )
    clauses = _CLAUSE_SEPARATOR.split(normalized)
    notices: list[str] = []

    if human_decision == "rejected" and _contains_claim(clauses, _DISPATCH_CLAIM):
        flags.append("false_dispatch_claim_neutralized")
        notices.append(_REJECTED_ACTION_NOTICE)
    if _contains_claim(clauses, _PROHIBITED_COMMITMENT):
        flags.append("prohibited_commitment_neutralized")
        notices.append(_OPERATING_LIMIT_NOTICE)
    return (" ".join(notices) if notices else masked), flags
