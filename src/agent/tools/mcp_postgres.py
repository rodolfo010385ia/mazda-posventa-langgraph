"""Adaptador MCP de solo lectura para PostgreSQL (@modelcontextprotocol/server-postgres)."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import re
from typing import Any

from langchain_core.tools import StructuredTool
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from src.agent.config.settings import AgentSettings
from src.agent.guardrails.input_guard import mask_pii
from src.agent.tools.schemas import SqlReadQueryInput

_CREDENTIAL_URI_PATTERN = re.compile(r"postgresql(?:ql)?://[^\s'\"]+", re.IGNORECASE)


def _sanitize_error_message(raw_error: str) -> str:
    """Elimina credenciales de conexión antes de devolver errores al grafo o trazas."""
    redacted = _CREDENTIAL_URI_PATTERN.sub("postgresql://[REDACTED_URI]", raw_error)
    masked, _ = mask_pii(redacted)
    return masked[:500]


async def execute_mcp_readonly_query_async(sql: str, settings: AgentSettings) -> str:
    """Abre sesión MCP efímera por stdio contra server-postgres y ejecuta SELECT."""
    server_params = StdioServerParameters(
        command="npx",
        args=["-y", settings.mcp_postgres_package, settings.mcp_postgres_uri.get_secret_value()],
    )
    try:
        async with stdio_client(server_params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                mcp_tools = await load_mcp_tools(session)
                query_tool = next((t for t in mcp_tools if t.name == "query"), None)
                if query_tool is None:
                    return json.dumps(
                        {
                            "ok": False,
                            "error": "mcp_tool_not_found",
                            "detail": "El servidor MCP PostgreSQL no expuso la herramienta 'query'.",
                        },
                        ensure_ascii=False,
                    )
                raw_result: Any = await query_tool.ainvoke({"sql": sql})
                text_result = (
                    raw_result if isinstance(raw_result, str) else json.dumps(raw_result, ensure_ascii=False)
                )
                sanitized, _ = mask_pii(text_result)
                return sanitized
    except Exception as exc:  # noqa: BLE001
        return json.dumps(
            {
                "ok": False,
                "error": "mcp_connection_or_query_error",
                "detail": _sanitize_error_message(str(exc)),
            },
            ensure_ascii=False,
        )


def execute_mcp_readonly_query_sync(sql: str, settings: AgentSettings) -> str:
    """Puente síncrono seguro incluso si ya existe un event loop activo."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(execute_mcp_readonly_query_async(sql, settings))

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(asyncio.run, execute_mcp_readonly_query_async(sql, settings))
        return future.result()


def build_mcp_postgres_query_tool(settings: AgentSettings) -> StructuredTool:
    """Construye la herramienta 'query' respaldada por el protocolo MCP."""

    def _sync_fn(sql: str) -> str:
        return execute_mcp_readonly_query_sync(sql, settings)

    async def _async_fn(sql: str) -> str:
        return await execute_mcp_readonly_query_async(sql, settings)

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
