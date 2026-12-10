"""Cliente REST Posventa (FastAPI): lecturas operativas y acciones supervisadas idempotentes."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
import re
import time
from typing import Any, Literal

import httpx
from langchain_core.tools import StructuredTool

from src.agent.config.settings import AgentSettings
from src.agent.guardrails.input_guard import mask_pii
from src.agent.tools.schemas import IdempotentFastApiActionInput, IdempotentFastApiActionOutput

_TRANSIENT_HTTP_STATUS = frozenset({502, 504})
_ALLOWED_GET_ENDPOINTS = frozenset({"/health", "/api/v1/monitoring/summary"})
# Única ruta de escritura permitida: ninguna operación sobre citas de clientes.
_SUPERVISED_ACTION_PATH = "/api/v1/monitoring/supervised-actions"
_BACKOFF_SECONDS = 0.25
_MAX_TEXT_BODY_CHARS = 1500
_MAX_DETAIL_CHARS = 500
_MAX_SANITIZE_DEPTH = 32
_POSTGRES_URI_PATTERN = re.compile(r"postgres(?:ql)?://[^\s'\"\\]+", re.IGNORECASE)


def redact_text(text: str) -> str:
    """Redacta URIs de PostgreSQL y enmascara PII en un texto libre."""
    # Las URIs van primero: la máscara de correo partiría "usuario:clave@host" y dejaría restos.
    redacted = _POSTGRES_URI_PATTERN.sub("postgresql://[REDACTED_URI]", text)
    masked, _ = mask_pii(redacted)
    return masked


def sanitize_payload(
    value: Any,
    text_sanitizer: Callable[[str], str] = redact_text,
    _depth: int = 0,
) -> Any:
    """Sanitiza recursivamente textos, listas y diccionarios JSON sin mutar el original.

    También revisa claves, enteros con forma de teléfono y documentos JSON embebidos como
    texto, donde un salto de línea escapado ocultaría la PII a la máscara.
    """
    if _depth > _MAX_SANITIZE_DEPTH:
        return "[TRUNCATED]"

    def _recurse(item: Any) -> Any:
        return sanitize_payload(item, text_sanitizer, _depth + 1)

    if isinstance(value, str):
        if value.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(value)
            except (ValueError, RecursionError):
                pass
            else:
                cleaned = _recurse(parsed)
                if cleaned != parsed:
                    return json.dumps(cleaned, ensure_ascii=False)
        return text_sanitizer(value)
    if isinstance(value, dict):
        result: dict[Any, Any] = {}
        for key, item in value.items():
            clean_key = text_sanitizer(key) if isinstance(key, str) else key
            unique_key, suffix = clean_key, 2
            while unique_key in result:
                unique_key, suffix = f"{clean_key}_{suffix}", suffix + 1
            result[unique_key] = _recurse(item)
        return result
    if isinstance(value, (list, tuple)):
        return [_recurse(item) for item in value]
    if isinstance(value, int) and not isinstance(value, bool):
        as_text = str(value)
        masked = text_sanitizer(as_text)
        return value if masked == as_text else masked
    return value


def compute_idempotency_key(dealer_code: str, case_id: str, action_type: str) -> str:
    """Clave SHA-256 determinística para el header Idempotency-Key."""
    material = f"{dealer_code.strip()}|{case_id.strip()}|{action_type.strip()}"
    return f"mzd-idem-{hashlib.sha256(material.encode('utf-8')).hexdigest()}"


class PosventaFastApiClient:
    """Cliente síncrono con timeout estricto, reintentos acotados y degradación controlada."""

    def __init__(self, settings: AgentSettings, transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self._transport = transport

    def _api_key(self) -> str:
        secret = self._settings.fastapi_api_key
        return secret.get_secret_value().strip() if secret else ""

    def _clean_text(self, text: str) -> str:
        """Sanitiza texto y elimina la API key si el servicio la devolviera como eco."""
        api_key = self._api_key()
        if api_key:
            text = text.replace(api_key, "[REDACTED_API_KEY]")
        return redact_text(text)

    def _clean_body(self, response: httpx.Response) -> Any:
        try:
            body: Any = response.json()
        except (ValueError, RecursionError):
            # Sanitizar antes de truncar: un VIN cortado a la mitad ya no se reconocería.
            return self._clean_text(response.text)[:_MAX_TEXT_BODY_CHARS]
        return sanitize_payload(body, self._clean_text)

    def _send(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        **request_kwargs: Any,
    ) -> tuple[httpx.Response | None, str]:
        """Envía la petición y devuelve (respuesta, error). Reintenta 502/504 y transporte."""
        url = f"{self._settings.fastapi_base_url.rstrip('/')}{path}"
        request_headers = {"Accept": "application/json", **(headers or {})}
        if api_key := self._api_key():
            request_headers["X-API-Key"] = api_key

        attempts = self._settings.http_max_retries + 1
        last_error = "unknown_error"
        try:
            with httpx.Client(
                timeout=self._settings.http_timeout_seconds,
                transport=self._transport,
            ) as client:
                for attempt in range(1, attempts + 1):
                    try:
                        response = client.request(method, url, headers=request_headers, **request_kwargs)
                    except httpx.TransportError as exc:
                        last_error = f"{type(exc).__name__}: {exc}"
                    else:
                        if response.status_code not in _TRANSIENT_HTTP_STATUS or attempt == attempts:
                            return response, ""
                    if attempt < attempts:
                        time.sleep(_BACKOFF_SECONDS * attempt)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            return None, self._clean_text(f"{type(exc).__name__}: {exc}")[:240]

        return None, self._clean_text(last_error)[:240]

    def get_operational_status(
        self,
        dealer_code: str = "SYN-064",
        endpoint: Literal["/health", "/api/v1/monitoring/summary"] = "/health",
    ) -> dict[str, Any]:
        """Consulta por GET la salud o el resumen operativo de la sucursal."""
        if endpoint not in _ALLOWED_GET_ENDPOINTS:
            raise ValueError("Ruta GET no permitida en el servicio REST Posventa.")

        result: dict[str, Any] = {
            "api_reachable": False,
            "dealer_code": dealer_code,
            "endpoint": endpoint,
        }
        response, error = self._send("GET", endpoint, params={"dealer_code": dealer_code})

        if response is None:
            attempts = self._settings.http_max_retries + 1
            result["http_status"] = None
            result["detail"] = (
                f"No fue posible contactar el servicio REST (máximo {attempts} intentos; {error})."
            )
            return result

        result["http_status"] = response.status_code
        if response.status_code == 503:
            result["detail"] = "Servicio REST temporalmente no disponible (HTTP 503)."
        elif response.is_success:
            result["api_reachable"] = True
            result["data"] = self._clean_body(response)
        else:
            result["detail"] = f"Respuesta no exitosa del servicio REST (HTTP {response.status_code})."
        return result

    def post_supervised_action(self, payload: IdempotentFastApiActionInput) -> dict[str, Any]:
        """Registra una acción operativa ya aprobada, con clave de idempotencia."""
        validated = IdempotentFastApiActionInput.model_validate(payload.model_dump())
        idem_key = compute_idempotency_key(
            validated.dealer_code, validated.case_id, validated.action_type
        )
        body = {
            "action_type": validated.action_type,
            "dealer_code": validated.dealer_code,
            "case_id": self._clean_text(validated.case_id),
            "summary": self._clean_text(validated.summary),
            "recommended_action": self._clean_text(validated.recommended_action),
        }
        response, error = self._send(
            "POST", _SUPERVISED_ACTION_PATH, headers={"Idempotency-Key": idem_key}, json=body
        )

        accepted = False
        if response is None:
            http_status = None
            degraded = True
            detail = f"Servicio REST sin respuesta; la acción no quedó confirmada ({error})."
        else:
            http_status = response.status_code
            accepted = response.is_success
            degraded = response.status_code >= 500
            if accepted:
                outcome = "Acción supervisada registrada"
            elif degraded:
                outcome = "Servicio REST no disponible; la acción no quedó confirmada"
            else:
                outcome = "El servicio REST rechazó la acción"
            detail = f"{outcome} (HTTP {http_status})."
            if response.content and http_status != 503:
                server_body = self._clean_body(response)
                if not isinstance(server_body, str):
                    server_body = json.dumps(server_body, ensure_ascii=False)
                detail = f"{detail} Respuesta: {server_body}"

        return IdempotentFastApiActionOutput(
            **body,
            idempotency_key=idem_key,
            accepted=accepted,
            http_status=http_status,
            degraded=degraded,
            detail=detail[:_MAX_DETAIL_CHARS],
        ).model_dump()


def build_supervised_fastapi_action_tool(
    settings: AgentSettings,
    transport: httpx.BaseTransport | None = None,
) -> StructuredTool:
    """Construye la herramienta sensible registrar_accion_operativa_api."""
    client = PosventaFastApiClient(settings, transport)

    def _fn(
        action_type: Literal["operational_escalation", "proactive_suboccupancy_campaign"],
        dealer_code: str,
        case_id: str,
        summary: str,
        recommended_action: str,
    ) -> dict[str, Any]:
        """Registra en FastAPI, de forma idempotente, una acción operativa supervisada.

        Solo admite operational_escalation o proactive_suboccupancy_campaign, requiere
        aprobación humana previa (interrupt()) y no toca citas de clientes.
        """
        return client.post_supervised_action(
            IdempotentFastApiActionInput(
                action_type=action_type,
                dealer_code=dealer_code,
                case_id=case_id,
                summary=summary,
                recommended_action=recommended_action,
            )
        )

    return StructuredTool.from_function(
        func=_fn,
        name="registrar_accion_operativa_api",
        description=(
            "Registra de forma idempotente en el servicio REST Posventa una acción operativa "
            "supervisada (operational_escalation o proactive_suboccupancy_campaign), solo previa "
            "aprobación humana mediante interrupt(). No crea, modifica ni cancela citas de clientes."
        ),
        args_schema=IdempotentFastApiActionInput,
    )
