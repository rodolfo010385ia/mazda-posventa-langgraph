"""Pruebas optativas con servicios DEV y destinos de laboratorio autorizados."""

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from socket import create_connection
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolCall, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command
from langsmith import tracing_context
from pydantic import ValidationError

from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import CaseSpec, ExecutionProfile
from src.agent.graph.workflow import build_posventa_graph
from src.agent.guardrails.policy import build_tools_for_profile
from src.agent.guardrails.tool_guard import validate_readonly_sql
from src.agent.sandbox.scripted import ScriptedCaseModel
from src.agent.tools import mcp_postgres
from src.agent.tools.external_ops import check_operational_api_status
from src.panel.cases import SeedCaseDiscovery, parse_query_rows
from src.panel.runtime import build_case_input

pytestmark = pytest.mark.live_e2e

_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_NOTIFICATION = "notificar_contacto_sintetico"


@pytest.fixture
def settings(monkeypatch):
    env_file = Path(__file__).resolve().parents[2] / ".env"
    if not env_file.is_file():
        pytest.skip("Falta .env con la configuración de DEV local.")
    try:
        settings = AgentSettings(_env_file=env_file, langchain_tracing_v2=False)
    except (ValidationError, ValueError):
        pytest.fail("La configuración local no satisface los contratos de DEV.", pytrace=False)
    if settings.env_name != "dev":
        pytest.skip("La suite viva requiere ENV_NAME=dev.")
    monkeypatch.setenv("ENV_NAME", "dev")
    with tracing_context(enabled=False):
        yield settings


def _require_dev_endpoint(url, schemes, ports, service):
    endpoint = urlsplit(url)
    if endpoint.scheme not in schemes or endpoint.hostname not in _LOOPBACK or endpoint.port not in ports:
        pytest.skip(f"{service} requiere una URL local en los puertos DEV permitidos.")
    try:
        with create_connection((endpoint.hostname, endpoint.port), timeout=2):
            pass
    except OSError:
        pytest.skip(f"{service} no está accesible en el puerto DEV configurado.")


def test_mcp_select_y_descubrimiento_real(settings, monkeypatch):
    _require_dev_endpoint(settings.mcp_postgres_uri.get_secret_value(), {"postgres", "postgresql"},
                          {54322, 54332}, "PostgreSQL MCP")
    stdio_client = mcp_postgres.stdio_client

    @asynccontextmanager
    async def private_stdio(server):
        # El stderr del proceso MCP puede incluir la URI de conexión.
        with open(os.devnull, "w", encoding="utf-8") as discarded:
            async with stdio_client(server, errlog=discarded) as streams:
                yield streams

    monkeypatch.setattr(mcp_postgres, "stdio_client", private_stdio)
    query_tool = mcp_postgres.build_mcp_postgres_query_tool(settings, timeout_seconds=15.0)
    rows = parse_query_rows(query_tool.invoke({"sql": "SELECT 1 AS probe"}))
    assert rows == [{"probe": 1}], "El servidor MCP no devolvió el resultado esperado."

    def query(sql):
        raw = query_tool.invoke({"sql": sql})
        result = json.loads(raw)
        if isinstance(result, dict) and result.get("ok") is False:
            pytest.fail("MCP no pudo consultar una de las fuentes del descubrimiento.", pytrace=False)
        return raw

    discovery = SeedCaseDiscovery(query, default_dealer_code=settings.default_dealer_code)
    cases = discovery.discover()
    assert len(discovery.executed_sql) == 3
    assert all(validate_readonly_sql(sql)[0] for sql in discovery.executed_sql)
    assert len({case.case_id for case in cases}) == len(cases)
    assert all(case.source == "seed" and case.case_id.startswith("SEED-") for case in cases)


def test_fastapi_lectura_real(settings):
    _require_dev_endpoint(settings.fastapi_base_url, {"http", "https"}, {8000}, "FastAPI")
    public_settings = settings.model_copy(update={"fastapi_api_key": None})
    status = check_operational_api_status(public_settings, dealer_code=settings.default_dealer_code,
                                          endpoint="/health", transport=httpx.HTTPTransport(trust_env=False))
    if status.get("http_status") == 404:
        pytest.skip("El servicio en DEV 8000 no expone /health de Posventa.")
    assert status.get("http_status") == 200 and status.get("api_reachable") is True
    data = status.get("data")
    if not isinstance(data, dict) or data.get("service") != "mazda-posventa-availability-api":
        pytest.skip("El servicio en DEV 8000 no se identifica como FastAPI de Posventa.")
    assert data.get("status") == "ok" and data.get("dealer_code") == settings.default_dealer_code


def _configured_value(secret):
    value = secret.get_secret_value().strip() if secret else ""
    return value if value not in {"", "[REDACTED]"} else None


@pytest.mark.parametrize("channel", ["smtp", "telegram"])
def test_despacho_supervisado_live_test(settings, channel):
    if settings.notify_delivery_mode != "live_test":
        pytest.skip("El envío optativo requiere NOTIFY_DELIVERY_MODE=live_test.")
    email = settings.notify_test_email_to
    password = _configured_value(settings.smtp_password)
    chat_id = _configured_value(settings.telegram_chat_id)
    token = _configured_value(settings.telegram_bot_token)
    if channel == "smtp":
        valid_transport = (settings.smtp_port == 465 and settings.smtp_use_ssl) or (
            settings.smtp_port == 587 and settings.smtp_use_tls
        )
        if not (settings.smtp_host == "smtp.mail.yahoo.com" and valid_transport and password
                and settings.smtp_user not in {"", "[REDACTED]"} and email
                and email in settings.notify_test_email_allowlist):
            pytest.skip("Yahoo SMTP requiere credenciales, SSL 465 o STARTTLS 587 y un correo autorizado.")
    elif not (settings.telegram_api_base_url.rstrip("/") == "https://api.telegram.org"
              and token and chat_id and chat_id in settings.telegram_allowed_chat_ids):
        pytest.skip("Telegram requiere el bot y un chat de prueba autorizado.")

    case = CaseSpec(case_id=f"CUS-LIVE-{uuid4().hex[:8].upper()}", source="custom",
                    dealer_code=settings.default_dealer_code, prompt="Propón una notificación sintética de revisión.")
    config = {"configurable": {"thread_id": case.case_id}, "recursion_limit": 8}
    storage = InMemoryStore()
    tools = build_tools_for_profile(ExecutionProfile(delivery="live_test"), settings, store=storage)
    model = ScriptedCaseModel(plan=[
        AIMessage(content="", tool_calls=[ToolCall(name=_NOTIFICATION, id="notification-e2e", args={
            "dealer_code": case.dealer_code, "case_id": case.case_id, "contact_alias": "contacto-sintetico-01",
            "template_id": "caso_en_revision", "channels": [channel],
        })]),
        AIMessage(content="Prueba supervisada finalizada."),
    ])
    graph = build_posventa_graph(settings=settings, store=storage, checkpointer=InMemorySaver(), model=model, tools=tools)
    paused = graph.invoke(build_case_input(case), config=config)
    interrupt, = paused["__interrupt__"]
    assert interrupt.value["tool"] == _NOTIFICATION
    assert storage.search(("dealers", case.dealer_code, "notifications")) == []

    # Invocar la suite optativa con live_test y el destino autorizado habilita esta aprobación de prueba.
    result = graph.invoke(Command(resume={
        "decision": "approved", "reviewer_id": "live-e2e", "reviewer_note": "Entrega de certificación DEV.",
        "preview_sha256": interrupt.value["preview"]["preview_sha256"],
    }), config=config)
    message, = [item for item in result["messages"] if isinstance(item, ToolMessage)]
    sensitive = (email, chat_id, token, password, settings.smtp_user, settings.smtp_from)
    if any(value and value in message.content for value in sensitive):
        pytest.fail("El recibo contiene información privada.", pytrace=False)
    output = json.loads(message.content)
    receipts = output.get("receipts", [])
    if not (len(receipts) == 1 and receipts[0].get("channel") == channel and receipts[0].get("status") == "sent"):
        pytest.fail(f"El proveedor {channel} no confirmó la entrega supervisada.", pytrace=False)
