"""Pruebas funcionales de los conectores FastAPI y MCP sin red ni subprocesos npx."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
import json
import sys
from typing import Any

import httpx
from langchain_core.tools import BaseTool, StructuredTool
from mcp import StdioServerParameters
import pytest

from src.agent.config.settings import AgentSettings
from src.agent.tools import external_ops, fastapi_client, mcp_postgres
from src.agent.tools.external_ops import (
    build_operational_api_tool,
    check_operational_api_status,
    dispatch_escalation_alert,
)
from src.agent.tools.fastapi_client import (
    PosventaFastApiClient,
    build_supervised_fastapi_action_tool,
    compute_idempotency_key,
)
from src.agent.tools.schemas import IdempotentFastApiActionInput

VIN = "1HGCM82633A004352"
EMAIL = "cliente.sintetico@example.com"
PHONE = "5512345678"
PLATE = "ABC-123-D"
PII_VALUES = (VIN, EMAIL, PHONE, PLATE)
DB_URI = "postgresql://mcp_readonly:s3cr3t-pass@127.0.0.1:54332/postgres"
SQL = "SELECT dealer_code FROM dealers"

Handler = Callable[[httpx.Request], httpx.Response]


def make_settings(**overrides: Any) -> AgentSettings:
    values: dict[str, Any] = {
        "env_name": "dev",
        "mcp_postgres_uri": DB_URI,
        "fastapi_base_url": "http://127.0.0.1:8000",
        "fastapi_api_key": None,
        "http_timeout_seconds": 5.0,
        "http_max_retries": 2,
    }
    values.update(overrides)
    return AgentSettings(_env_file=None, **values)


def make_transport(handler: Handler) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def _record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    return httpx.MockTransport(_record), requests


def sequence(*status_codes: int) -> Handler:
    remaining = list(status_codes)

    def _handler(request: httpx.Request) -> httpx.Response:
        status = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        return httpx.Response(status, json={"status": "ok"})

    return _handler


def raise_timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout(f"sin respuesta para {EMAIL}", request=request)


def action_payload(**overrides: Any) -> IdempotentFastApiActionInput:
    values: dict[str, Any] = {
        "action_type": "operational_escalation",
        "dealer_code": "SYN-064",
        "case_id": "case-001",
        "summary": f"Saturación 97 % reportada por {EMAIL} sobre {VIN}",
        "recommended_action": f"Revisar bahías y avisar al {PHONE}, unidad {PLATE}",
    }
    values.update(overrides)
    return IdempotentFastApiActionInput(**values)


def assert_no_pii(value: Any) -> None:
    serialized = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    for pii in PII_VALUES:
        assert pii not in serialized


@pytest.fixture(autouse=True)
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    recorded: list[float] = []
    monkeypatch.setattr(fastapi_client.time, "sleep", recorded.append)
    return recorded


# --- FastAPI: lecturas -----------------------------------------------------------------


def test_get_200_masks_pii_nested_in_json() -> None:
    body = {
        "dealer_code": "SYN-064",
        "summary": {"alerts": [{"owner": EMAIL, "vin": VIN}, {"phone": int(PHONE), "plate": PLATE}]},
    }
    transport, requests = make_transport(lambda request: httpx.Response(200, json=body))

    result = check_operational_api_status(
        make_settings(fastapi_api_key="llave-de-prueba"),
        endpoint="/api/v1/monitoring/summary",
        transport=transport,
    )

    assert result["api_reachable"] is True
    assert result["http_status"] == 200
    assert result["endpoint"] == "/api/v1/monitoring/summary"
    assert result["data"]["dealer_code"] == "SYN-064"
    assert_no_pii(result)
    assert requests[0].method == "GET"
    assert requests[0].url.params["dealer_code"] == "SYN-064"
    assert requests[0].headers["X-API-Key"] == "llave-de-prueba"


def test_get_non_json_body_is_masked_before_truncation() -> None:
    text = "x " * 745 + VIN + " fin"
    transport, _ = make_transport(lambda request: httpx.Response(200, text=text))

    result = check_operational_api_status(make_settings(), transport=transport)

    assert VIN[:8] not in result["data"]
    assert len(result["data"]) <= 1500


def test_get_recovers_after_502(sleeps: list[float]) -> None:
    transport, requests = make_transport(sequence(502, 200))

    result = check_operational_api_status(make_settings(), transport=transport)

    assert result["api_reachable"] is True
    assert len(requests) == 2
    assert sleeps == [0.25]


def test_get_exhausts_retries_on_504() -> None:
    transport, requests = make_transport(sequence(504))

    result = check_operational_api_status(make_settings(), transport=transport)

    assert result["api_reachable"] is False
    assert result["http_status"] == 504
    assert len(requests) == 3


def test_get_503_degrades_without_retry(sleeps: list[float]) -> None:
    transport, requests = make_transport(sequence(503))

    result = check_operational_api_status(make_settings(), transport=transport)

    assert result["api_reachable"] is False
    assert result["http_status"] == 503
    assert "data" not in result
    assert len(requests) == 1
    assert sleeps == []


def test_get_timeout_exhausted_returns_sanitized_detail() -> None:
    transport, requests = make_transport(raise_timeout)

    result = check_operational_api_status(make_settings(), transport=transport)

    assert result["api_reachable"] is False
    assert result["http_status"] is None
    assert "ReadTimeout" in result["detail"]
    assert_no_pii(result)
    assert len(requests) == 3


def test_get_rejects_routes_outside_allowlist() -> None:
    transport, requests = make_transport(sequence(200))
    client = PosventaFastApiClient(make_settings(), transport)

    with pytest.raises(ValueError, match="no permitida"):
        client.get_operational_status(endpoint="/api/v1/appointments")  # type: ignore[arg-type]
    assert requests == []


# --- FastAPI: acción supervisada -------------------------------------------------------


def test_post_sends_exact_idempotency_header_and_sanitized_body() -> None:
    transport, requests = make_transport(lambda request: httpx.Response(201, json={"id": "act-1"}))

    result = PosventaFastApiClient(make_settings(), transport).post_supervised_action(action_payload())

    expected_key = compute_idempotency_key("SYN-064", "case-001", "operational_escalation")
    request = requests[0]
    assert len(requests) == 1
    assert request.method == "POST"
    assert request.url.path == "/api/v1/monitoring/supervised-actions"
    assert request.headers["Idempotency-Key"] == expected_key
    assert "X-API-Key" not in request.headers
    assert_no_pii(request.content.decode())
    assert result["idempotency_key"] == expected_key
    assert (result["accepted"], result["degraded"], result["http_status"]) == (True, False, 201)
    assert_no_pii(result)


def test_post_retry_reuses_idempotency_key() -> None:
    transport, requests = make_transport(sequence(502, 200))

    result = PosventaFastApiClient(make_settings(), transport).post_supervised_action(action_payload())

    assert result["accepted"] is True
    assert len(requests) == 2
    assert len({request.headers["Idempotency-Key"] for request in requests}) == 1


@pytest.mark.parametrize(
    ("status", "degraded", "calls"),
    [(503, True, 1), (504, True, 3), (500, True, 1), (404, False, 1), (422, False, 1)],
)
def test_post_failure_statuses(status: int, degraded: bool, calls: int) -> None:
    transport, requests = make_transport(sequence(status))

    result = PosventaFastApiClient(make_settings(), transport).post_supervised_action(action_payload())

    assert result["accepted"] is False
    assert result["degraded"] is degraded
    assert result["http_status"] == status
    assert len(requests) == calls


def test_post_error_detail_hides_pii_credentials_and_api_key() -> None:
    api_key = "llave-super-secreta"
    echo = {"error": f"{EMAIL} {VIN} {DB_URI.replace('postgresql', 'postgres')} {api_key}"}
    transport, _ = make_transport(lambda request: httpx.Response(400, json=echo))
    client = PosventaFastApiClient(make_settings(fastapi_api_key=api_key), transport)

    result = client.post_supervised_action(action_payload())

    assert result["accepted"] is False
    assert_no_pii(result)
    assert "s3cr3t-pass" not in result["detail"]
    assert api_key not in result["detail"]


def test_post_timeout_degrades_without_raising() -> None:
    transport, requests = make_transport(raise_timeout)

    result = PosventaFastApiClient(make_settings(), transport).post_supervised_action(action_payload())

    assert (result["accepted"], result["degraded"], result["http_status"]) == (False, True, None)
    assert_no_pii(result)
    assert len(requests) == 3


# --- Herramientas ----------------------------------------------------------------------


def test_operational_status_tool_uses_injected_transport() -> None:
    transport, requests = make_transport(sequence(200))
    tool = build_operational_api_tool(make_settings(), transport=transport)

    result = tool.invoke({"dealer_code": "SYN-064", "endpoint": "/health"})

    assert isinstance(tool, StructuredTool)
    assert tool.name == "consultar_estado_operativo_api"
    assert result["api_reachable"] is True
    assert len(requests) == 1


def test_supervised_action_tool_registers_action() -> None:
    transport, requests = make_transport(sequence(200))
    tool = build_supervised_fastapi_action_tool(make_settings(), transport=transport)

    result = tool.invoke(action_payload().model_dump())

    assert tool.name == "registrar_accion_operativa_api"
    assert tool.args_schema is IdempotentFastApiActionInput
    assert "interrupt()" in tool.description
    assert result["accepted"] is True
    assert requests[0].headers["Idempotency-Key"].startswith("mzd-idem-")
    assert_no_pii(result)


def test_slack_failure_does_not_leak_webhook_url(monkeypatch: pytest.MonkeyPatch) -> None:
    webhook = "https://hooks.slack.invalid/services/T000/B000/token-secreto"
    real_client = httpx.Client
    transport = httpx.MockTransport(lambda request: httpx.Response(404))
    monkeypatch.setattr(
        external_ops.httpx,
        "Client",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )

    result = dispatch_escalation_alert(
        make_settings(slack_alert_webhook_url=webhook),
        dealer_code="SYN-064",
        severity="alta",
        title="Saturación sostenida del taller",
        summary="Ocupación por encima del umbral operativo.",
        recommended_action="Revisar la agenda del turno.",
        channel="slack",
    )

    assert result["dispatched"] is False
    assert "token-secreto" not in result["detail"]


# --- Puente MCP ------------------------------------------------------------------------


class FakeSession:
    def __init__(self, init_delay: float = 0.0) -> None:
        self.init_delay = init_delay
        self.closed = False

    async def initialize(self) -> None:
        await asyncio.sleep(self.init_delay)


def mcp_options(
    query: Callable[[str], Any] | None = None, *, init_delay: float = 0.0
) -> tuple[dict[str, Any], FakeSession]:
    """Fábrica de sesión y cargador de herramientas simulados."""
    session = FakeSession(init_delay)

    @asynccontextmanager
    async def _factory(settings: AgentSettings) -> AsyncIterator[FakeSession]:
        try:
            yield session
        finally:
            session.closed = True

    async def _loader(active_session: Any) -> list[BaseTool]:
        if query is None:
            return []

        async def _query(sql: str) -> Any:
            result = query(sql)
            return await result if asyncio.iscoroutine(result) else result

        return [StructuredTool.from_function(coroutine=_query, name="query", description="fake")]

    return {"session_factory": _factory, "tool_loader": _loader}, session


def rows_with_pii(sql: str) -> list[dict[str, str]]:
    rows = [{"note": f"{EMAIL}\n{PHONE}", "vin": VIN, "plate": PLATE, "dsn": DB_URI}]
    return [{"type": "text", "text": json.dumps(rows, indent=2)}]


def assert_masked_rows(raw: str) -> None:
    assert_no_pii(raw)
    assert "s3cr3t-pass" not in raw
    rows = json.loads(json.loads(raw)[0]["text"])
    assert rows[0]["vin"] == "[VIN_REDACTED]"
    assert rows[0]["dsn"] == "postgresql://[REDACTED_URI]"


def test_mcp_sync_query_outside_event_loop_masks_pii() -> None:
    options, session = mcp_options(rows_with_pii)

    raw = mcp_postgres.execute_mcp_readonly_query_sync(SQL, make_settings(), **options)

    assert_masked_rows(raw)
    assert session.closed


@pytest.mark.asyncio
async def test_mcp_bridge_inside_active_event_loop() -> None:
    options, _ = mcp_options(rows_with_pii)
    settings = make_settings()

    from_sync = mcp_postgres.execute_mcp_readonly_query_sync(SQL, settings, **options)
    from_async = await mcp_postgres.execute_mcp_readonly_query_async(SQL, settings, **options)

    assert_masked_rows(from_sync)
    assert_masked_rows(from_async)


@pytest.mark.asyncio
async def test_mcp_query_tool_sync_and_async_paths() -> None:
    options, _ = mcp_options(lambda sql: f"fila de {EMAIL}")
    tool = mcp_postgres.build_mcp_postgres_query_tool(make_settings(), **options)

    assert tool.name == "query"
    assert tool.invoke({"sql": SQL}) == "fila de [EMAIL_REDACTED]"
    assert await tool.ainvoke({"sql": SQL}) == "fila de [EMAIL_REDACTED]"


def test_mcp_missing_query_tool() -> None:
    options, _ = mcp_options(None)

    raw = mcp_postgres.execute_mcp_readonly_query_sync(SQL, make_settings(), **options)

    assert json.loads(raw)["error"] == "mcp_tool_not_found"


@pytest.mark.parametrize("phase", ["initialize", "query"])
def test_mcp_timeout_returns_controlled_json(phase: str) -> None:
    async def _slow(sql: str) -> str:
        await asyncio.sleep(10)
        return "tarde"

    options, session = mcp_options(_slow, init_delay=10 if phase == "initialize" else 0)

    raw = mcp_postgres.execute_mcp_readonly_query_sync(
        SQL, make_settings(), timeout_seconds=0.05, **options
    )

    result = json.loads(raw)
    assert result["ok"] is False
    assert result["error"] == "mcp_query_timeout"
    assert session.closed


def test_mcp_default_timeout_comes_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[float] = []
    real_wait_for = asyncio.wait_for

    async def _spy(awaitable: Any, timeout: float) -> Any:
        seen.append(timeout)
        return await real_wait_for(awaitable, timeout)

    monkeypatch.setattr(mcp_postgres.asyncio, "wait_for", _spy)
    options, _ = mcp_options(lambda sql: "ok")

    mcp_postgres.execute_mcp_readonly_query_sync(
        SQL, make_settings(http_timeout_seconds=7.0), **options
    )

    assert seen == [7.0]


def test_mcp_timeout_with_real_stdio_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """La sesión por defecto se cancela limpia ante un servidor mudo (proceso local, sin npx)."""

    def _silent_server(**kwargs: Any) -> StdioServerParameters:
        return StdioServerParameters(
            command=sys.executable, args=["-I", "-c", "import sys; sys.stdin.read()"]
        )

    monkeypatch.setattr(mcp_postgres, "StdioServerParameters", _silent_server)

    raw = mcp_postgres.execute_mcp_readonly_query_sync(SQL, make_settings(), timeout_seconds=0.5)

    assert json.loads(raw)["error"] == "mcp_query_timeout"


def test_mcp_exception_redacts_secret_uri() -> None:
    def _boom(sql: str) -> str:
        raise RuntimeError(
            f"conexión rechazada {DB_URI} / {DB_URI.replace('postgresql', 'postgres')} ({EMAIL})"
        )

    options, _ = mcp_options(_boom)

    raw = mcp_postgres.execute_mcp_readonly_query_sync(SQL, make_settings(), **options)

    result = json.loads(raw)
    assert result["error"] == "mcp_connection_or_query_error"
    assert "s3cr3t-pass" not in raw
    assert "postgresql://[REDACTED_URI]" in result["detail"]
    assert_no_pii(raw)
