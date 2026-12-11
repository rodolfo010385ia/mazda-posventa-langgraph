"""Verificación local de la herramienta query con MCP Streamable HTTP y PostgreSQL semilla."""

from __future__ import annotations

from contextlib import asynccontextmanager, closing
from getpass import getpass
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import quote, urlunsplit

import httpx
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langsmith import tracing_context
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response
import uvicorn

from src.agent.config.settings import AgentSettings
from src.agent.graph.workflow import build_posventa_graph
from src.agent.guardrails.tool_guard import validate_readonly_sql
from src.agent.memory.sqlite_memory import SqliteLongTermStore, load_recent_dealer_incidents, open_checkpointer
from src.agent.tools.mcp_postgres import build_mcp_postgres_query_tool
from src.panel.cases import parse_query_rows
from tests.suite.langsmith_runner import ScriptedCaseModel

HOST, PORT = "127.0.0.1", 8766
ENDPOINT = f"http://{HOST}:{PORT}/mcp"
PACKAGE = "@modelcontextprotocol/server-postgres@0.6.2"
DEALER = "SYN-064"
SQL = (
    "SELECT dealer_code, SUM(total_slots)::int AS total_slots, "
    "SUM(occupied_slots)::int AS occupied_slots, current_user AS rol, "
    "current_setting('transaction_read_only') AS solo_lectura "
    "FROM public.v_branch_availability WHERE dealer_code = 'SYN-064' GROUP BY dealer_code"
)


def serve() -> None:
    password = quote(os.environ["MCP_SEED_PASSWORD"], safe="")
    local_uri = urlunsplit((
        "postgresql", f"mcp_readonly:{password}@127.0.0.1:54332", "/mazda_posventa_seed", "", "",
    ))
    token = os.environ["MCP_PROBE_TOKEN"]
    mcp = FastMCP("mazda-postgres-dev", host=HOST, port=PORT, json_response=True, stateless_http=True)

    @mcp.tool()
    async def query(sql: str) -> CallToolResult:
        """Delega una lectura validada al MCP de PostgreSQL semilla."""
        if not validate_readonly_sql(sql)[0]:
            raise ValueError("Solo se permiten lecturas operativas.")
        params = StdioServerParameters(command="npx", args=["--offline", "-y", PACKAGE, local_uri])
        with open(os.devnull, "w", encoding="utf-8") as private_stderr:
            async with stdio_client(params, errlog=private_stderr) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    return await session.call_tool("query", {"sql": sql})

    app = mcp.streamable_http_app()

    async def authenticate(request, call_next):
        supplied = request.headers.get("Authorization", "").encode("latin-1")
        if not secrets.compare_digest(supplied, f"Bearer {token}".encode("ascii")):
            return Response(status_code=401)
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=authenticate)
    uvicorn.run(app, host=HOST, port=PORT, access_log=False, log_level="error")


def wait_for_server(server: subprocess.Popen) -> None:
    deadline = time.monotonic() + 10
    while server.poll() is None and time.monotonic() < deadline:
        try:
            with socket.create_connection((HOST, PORT), timeout=0.25):
                return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("El servidor MCP HTTP no arrancó en el puerto DEV 8766.")


def verify(token: str, unauthenticated_status: int) -> None:
    expected = {"initialize", "tools/list", "tools/call"}
    requests: dict[str, int] = {}

    async def record_response(response: httpx.Response) -> None:
        if response.request.method == "POST":
            method = json.loads(response.request.content).get("method")
            if method in expected:
                requests[method] = response.status_code

    @asynccontextmanager
    async def http_session(_settings):
        async with httpx.AsyncClient(
            headers={"Authorization": f"Bearer {token}"}, trust_env=False,
            event_hooks={"response": [record_response]}, timeout=15,
        ) as client:
            async with streamable_http_client(ENDPOINT, http_client=client) as (reader, writer, _):
                async with ClientSession(reader, writer) as session:
                    yield session

    settings = AgentSettings(_env_file=None, env_name="dev", langchain_tracing_v2=False)
    query_tool = build_mcp_postgres_query_tool(settings, session_factory=http_session, timeout_seconds=20)
    model = ScriptedCaseModel(plan=[
        AIMessage(content="", tool_calls=[{"name": "query", "id": "mcp-http-select", "args": {"sql": SQL}}]),
        AIMessage(content="Consulta de disponibilidad concluida."),
    ])
    with TemporaryDirectory(prefix="mazda-mcp-dev-") as folder:
        with (closing(SqliteLongTermStore(str(Path(folder) / "store.db"))) as store,
              open_checkpointer(str(Path(folder) / "checkpoints.db")) as saver,
              tracing_context(enabled=False)):
            graph = build_posventa_graph(settings=settings, store=store, checkpointer=saver, model=model, tools=[query_tool])
            config = {"configurable": {"thread_id": "mcp-http-dev"}, "recursion_limit": 8}
            result = graph.invoke({
                "messages": [HumanMessage(content="Consulta la disponibilidad agregada de SYN-064.")],
                "dealer_code": DEALER, "case_id": "MCP-HTTP-DEV", "mode": "chat", "active_routine": "auditoria",
            }, config=config)
            response, = [msg for msg in result["messages"] if isinstance(msg, ToolMessage) and msg.name == "query"]
            row, = parse_query_rows(response.content)
            assert row["dealer_code"] == DEALER and row["rol"] == "mcp_readonly" and row["solo_lectura"] == "on"
            assert 0 <= row["occupied_slots"] <= row["total_slots"] and row["total_slots"] > 0
            assert set(requests) == expected and all(status == 200 for status in requests.values())
            assert not graph.get_state(config).next and load_recent_dealer_incidents(store, DEALER)

    print(f"Servidor MCP independiente: {ENDPOINT}")
    print("Transporte: Streamable HTTP · Datos sintéticos · Modelo guionizado")
    print(f"POST /mcp sin autorización → HTTP {unauthenticated_status}")
    for method in ("initialize", "tools/list", "tools/call"):
        print(f"POST /mcp · {method:<10} → HTTP {requests[method]}")
    print(f"query → {DEALER}: {row['total_slots']} espacios, {row['occupied_slots']} ocupados")
    print(f"PostgreSQL 127.0.0.1:54332 · rol {row['rol']} · transaction_read_only={row['solo_lectura']}")
    print("LangGraph: flujo cerrado y auditoría guardada en SQLite.")


def main() -> None:
    if sys.argv[1:] == ["--server"]:
        serve()
        return
    token = secrets.token_urlsafe(32)
    password = os.environ.get("MCP_SEED_PASSWORD") or getpass("Contraseña del rol de la semilla DEV: ")
    with subprocess.Popen(
        [sys.executable, "-m", "docs.academic.prueba_mcp_http_dev", "--server"],
        env={**os.environ, "MCP_SEED_PASSWORD": password, "MCP_PROBE_TOKEN": token},
    ) as server:
        try:
            wait_for_server(server)
            with httpx.Client(trust_env=False, timeout=4) as client:
                unauthenticated_status = client.post(ENDPOINT, json={}).status_code
            assert unauthenticated_status == 401
            verify(token, unauthenticated_status)
        finally:
            server.terminate()
            try:
                server.wait(timeout=8)
            except subprocess.TimeoutExpired:
                server.kill()


if __name__ == "__main__":
    main()
