"""Adaptador MCP de solo lectura para PostgreSQL (@modelcontextprotocol/server-postgres)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager, asynccontextmanager
import json
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from src.agent.config.settings import AgentSettings
from src.agent.tools.fastapi_client import redact_text, sanitize_payload
from src.agent.tools.schemas import SqlReadQueryInput

SessionFactory = Callable[[AgentSettings], AbstractAsyncContextManager[Any]]
ToolLoader = Callable[[Any], Awaitable[list[BaseTool]]]


def _sanitize_error_message(raw_error: str) -> str:
    """Elimina credenciales de conexión antes de devolver errores al grafo o trazas."""
    return redact_text(raw_error)[:500]


def _error_response(error: str, detail: str) -> str:
    return json.dumps({"ok": False, "error": error, "detail": detail}, ensure_ascii=False)


@asynccontextmanager
async def _stdio_session(settings: AgentSettings) -> AsyncIterator[ClientSession]:
    """Sesión MCP efímera por stdio contra server-postgres."""
    server_params = StdioServerParameters(
        command="npx",
        args=["-y", settings.mcp_postgres_package, settings.mcp_postgres_uri.get_secret_value()],
    )
    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            yield session


async def _run_query(
    sql: str,
    settings: AgentSettings,
    session_factory: SessionFactory,
    tool_loader: ToolLoader,
) -> str:
    uri = settings.mcp_postgres_uri.get_secret_value()

    def _clean(text: str) -> str:
        return redact_text(text.replace(uri, "postgresql://[REDACTED_URI]"))

    try:
        async with session_factory(settings) as session:
            await session.initialize()
            mcp_tools = await tool_loader(session)
            query_tool = next((t for t in mcp_tools if t.name == "query"), None)
            if query_tool is None:
                return _error_response(
                    "mcp_tool_not_found",
                    "El servidor MCP PostgreSQL no expuso la herramienta 'query'.",
                )
            raw_result: Any = await query_tool.ainvoke({"sql": sql})
            sanitized = sanitize_payload(raw_result, _clean)
            if isinstance(sanitized, str):
                return sanitized
            return json.dumps(sanitized, ensure_ascii=False, default=lambda item: _clean(str(item)))
    except Exception as exc:  # noqa: BLE001
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            # El cierre de la sesión durante un timeout no debe reportarse como error de conexión.
            raise asyncio.CancelledError from None
        return _error_response("mcp_connection_or_query_error", _clean(str(exc))[:500])


async def execute_mcp_readonly_query_async(
    sql: str,
    settings: AgentSettings,
    *,
    timeout_seconds: float | None = None,
    tool_loader: ToolLoader | None = None,
    session_factory: SessionFactory | None = None,
) -> str:
    """Ejecuta SELECT vía MCP con un límite de tiempo para la sesión completa."""
    limit = settings.http_timeout_seconds if timeout_seconds is None else timeout_seconds
    try:
        return await asyncio.wait_for(
            _run_query(
                sql,
                settings,
                session_factory or _stdio_session,
                tool_loader or load_mcp_tools,
            ),
            timeout=limit,
        )
    except TimeoutError:
        return _error_response(
            "mcp_query_timeout",
            f"La consulta MCP superó el límite de {limit:g} s y fue cancelada.",
        )


def execute_mcp_readonly_query_sync(
    sql: str,
    settings: AgentSettings,
    *,
    timeout_seconds: float | None = None,
    tool_loader: ToolLoader | None = None,
    session_factory: SessionFactory | None = None,
) -> str:
    """Puente síncrono seguro incluso si ya existe un event loop activo."""

    def _run() -> str:
        return asyncio.run(
            execute_mcp_readonly_query_async(
                sql,
                settings,
                timeout_seconds=timeout_seconds,
                tool_loader=tool_loader,
                session_factory=session_factory,
            )
        )

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _run()

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_run).result()


def build_mcp_postgres_query_tool(
    settings: AgentSettings,
    *,
    timeout_seconds: float | None = None,
    tool_loader: ToolLoader | None = None,
    session_factory: SessionFactory | None = None,
) -> StructuredTool:
    """Construye la herramienta 'query' respaldada por el protocolo MCP."""
    options: dict[str, Any] = {
        "timeout_seconds": timeout_seconds,
        "tool_loader": tool_loader,
        "session_factory": session_factory,
    }

    def _sync_fn(sql: str) -> str:
        return execute_mcp_readonly_query_sync(sql, settings, **options)

    async def _async_fn(sql: str) -> str:
        return await execute_mcp_readonly_query_async(sql, settings, **options)

    return StructuredTool.from_function(
        func=_sync_fn,
        coroutine=_async_fn,
        name="query",
        description=(
            "Ejecuta una consulta SQL de solo lectura (SELECT) mediante protocolo MCP sobre "
            "las vistas y tablas operativas sin PII de la sucursal Posventa."
        ),
        args_schema=SqlReadQueryInput,
    )
