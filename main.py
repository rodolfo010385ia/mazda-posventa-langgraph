"""Punto de entrada CLI del agente ambiental de supervisión operativa Posventa Mazda."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command
from langsmith import Client, tracing_context

from src.agent.config.llm import describe_active_model
from src.agent.config.settings import AgentSettings, get_settings
from src.agent.graph.workflow import build_posventa_graph, export_graph_mermaid
from src.agent.guardrails.input_guard import mask_pii
from src.agent.memory.sqlite_memory import SqliteLongTermStore, open_checkpointer
from src.agent.prompts.system_prompts import PROMPT_VERSION
from src.agent.tools.fastapi_client import sanitize_payload


def configure_langsmith_env(settings: AgentSettings) -> None:
    """Sincroniza variables de entorno de trazabilidad LangSmith si están habilitadas."""
    os.environ["LANGCHAIN_TRACING_V2"] = "true" if settings.langchain_tracing_v2 else "false"
    os.environ["LANGCHAIN_ENDPOINT"] = settings.langchain_endpoint
    os.environ["LANGCHAIN_PROJECT"] = settings.langchain_project
    if settings.langchain_api_key and settings.langchain_api_key.get_secret_value().strip():
        raw_key = settings.langchain_api_key.get_secret_value().strip()
        if not raw_key.upper().startswith("REEMPLAZAR_"):
            os.environ["LANGCHAIN_API_KEY"] = raw_key


def build_parser() -> argparse.ArgumentParser:
    """Construye el analizador de argumentos CLI compatible con ejecución local y Cloud Run Jobs."""
    parser = argparse.ArgumentParser(
        description="Agente ambiental de supervisión operativa y escalamiento Posventa Mazda."
    )
    parser.add_argument("--mode", choices=("chat", "tick"), default="chat", help="Modo de ejecución.")
    parser.add_argument(
        "--dealer-code",
        default=None,
        help="Código de sucursal objetivo (por defecto DEFAULT_DEALER_CODE, ej. SYN-064).",
    )
    parser.add_argument(
        "--thread-id",
        default="syn-064-default",
        help="Identificador de hilo persistente en SqliteSaver.",
    )
    parser.add_argument(
        "--case-id",
        default=None,
        help="Identificador de corrida para metadatos de observabilidad.",
    )
    parser.add_argument(
        "--tag",
        choices=("normal", "limite", "error"),
        default="normal",
        help="Etiqueta operativa para trazas de observabilidad.",
    )
    parser.add_argument(
        "--prompt",
        default=None,
        help="Consulta del coordinador en modo chat (opcional en modo tick).",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Reanudar ejecución pausada en interrupt() para el thread-id indicado.",
    )
    parser.add_argument(
        "--decision",
        choices=("approved", "rejected"),
        default=None,
        help="Decisión humana al reanudar con --resume (si se omite en terminal interactiva, se solicita).",
    )
    parser.add_argument(
        "--preview-sha256",
        help="Huella de la vista previa revisada, obligatoria para aprobar una notificación dual.",
    )
    parser.add_argument(
        "--export-graph",
        action="store_true",
        help="Exportar diagrama Mermaid del grafo en docs/architecture.mmd y terminar.",
    )
    return parser


def _extract_last_ai_text(messages: list[Any]) -> str:
    for msg in reversed(messages):
        if isinstance(msg, AIMessage) and msg.content:
            return msg.content if isinstance(msg.content, str) else json.dumps(msg.content, ensure_ascii=False)
    return ""


def main(argv: list[str] | None = None) -> int:
    """Ejecuta el ciclo solicitado del agente operativo."""
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.export_graph:
        output_file = export_graph_mermaid("docs/architecture.mmd")
        print(f"Diagrama Mermaid exportado en: {output_file}")
        return 0

    settings = get_settings()
    configure_langsmith_env(settings)

    dealer_code = args.dealer_code or settings.default_dealer_code
    case_id = args.case_id or f"{args.mode}-{dealer_code.lower()}-{uuid4().hex[:8]}"

    run_config: dict[str, Any] = {
        "configurable": {"thread_id": args.thread_id},
        "recursion_limit": settings.agent_recursion_limit,
        "tags": [args.tag, f"mode:{args.mode}", f"env:{settings.env_name}", f"prompt:v{PROMPT_VERSION}"],
        "metadata": {
            "dealer_code": mask_pii(dealer_code)[0],
            "case_id": mask_pii(case_id)[0],
            "thread_id": mask_pii(args.thread_id)[0],
            "mode": args.mode,
            "tag": args.tag,
            "env_name": settings.env_name,
            "prompt_version": PROMPT_VERSION,
            **{key: mask_pii(value)[0] for key, value in describe_active_model(settings).items()},
        },
    }

    trace_client = Client(anonymizer=sanitize_payload) if settings.langchain_tracing_v2 else None
    store = SqliteLongTermStore(settings.agent_store_db)
    try:
        with (
            tracing_context(enabled=settings.langchain_tracing_v2, client=trace_client),
            open_checkpointer(settings.agent_checkpoints_db) as checkpointer,
        ):
            graph = build_posventa_graph(
                settings=settings,
                store=store,
                checkpointer=checkpointer,
            )

            if args.resume:
                snapshot = graph.get_state(run_config)
                if not snapshot.next:
                    print(f"El hilo '{args.thread_id}' no tiene pausas pendientes por reanudar.")
                    return 0

                dealer_code = snapshot.values["dealer_code"]
                case_id = snapshot.values["case_id"]
                mode = snapshot.values["mode"]
                run_config["metadata"].update(
                    dealer_code=mask_pii(dealer_code)[0], case_id=mask_pii(case_id)[0], mode=mode
                )
                run_config["tags"][1] = f"mode:{mode}"

                decision = args.decision
                if decision is None:
                    if not sys.stdin.isatty():
                        print(
                            "Error: en ejecución no interactiva con --resume debe indicar --decision approved|rejected.",
                            file=sys.stderr,
                        )
                        return 2
                    raw = input("¿Aprobar la acción externa? [approved/rejected]: ").strip().lower()
                    decision = "approved" if raw in {"approved", "approve", "si", "sí", "y", "yes"} else "rejected"

                resume_value = {"decision": decision}
                if args.preview_sha256:
                    resume_value["preview_sha256"] = args.preview_sha256
                elif decision == "approved" and any(
                    isinstance(intr.value, dict) and intr.value.get("tool") == "notificar_contacto_sintetico"
                    for task in getattr(snapshot, "tasks", ())
                    for intr in getattr(task, "interrupts", ())
                ):
                    print("Indica --preview-sha256 con la huella de la vista previa revisada.", file=sys.stderr)
                    return 2
                result = graph.invoke(Command(resume=resume_value), config=run_config)
            else:
                user_text = args.prompt
                if not user_text:
                    if args.mode == "tick":
                        user_text = (
                            f"Ejecuta auditoría ambiental periódica de la sucursal {dealer_code}, "
                            "evalúa la salud del taller y escala únicamente si detectas estado crítico."
                        )
                    elif sys.stdin.isatty():
                        user_text = input(f"Consulta operativa ({dealer_code}): ").strip()
                    else:
                        user_text = f"Reporta el estado operativo actual de la sucursal {dealer_code}."

                initial_input: dict[str, Any] = {
                    "messages": [HumanMessage(content=user_text)],
                    "mode": args.mode,
                    "dealer_code": dealer_code,
                    "case_id": case_id,
                    "active_routine": "auditoria",
                    "health_snapshot": None,
                    "catalog_snapshot": None,
                    "hitl_trigger_reasons": [],
                    "prompt_version": PROMPT_VERSION,
                    "pending_escalation": None,
                    "human_decision": None,
                    "guardrail_blocked": False,
                    "guardrail_reason": None,
                }
                result = graph.invoke(initial_input, config=run_config)

            post_state = graph.get_state(run_config)
            if post_state.next:
                interrupts = [
                    intr.value
                    for task in getattr(post_state, "tasks", ())
                    for intr in getattr(task, "interrupts", ())
                ]
                print(
                    json.dumps(
                        {
                            "status": "paused_for_human_approval",
                            "thread_id": args.thread_id,
                            "case_id": case_id,
                            "dealer_code": dealer_code,
                            "interrupts": interrupts,
                            "resume_hint": (
                                f"python main.py --resume --thread-id {args.thread_id} "
                                "--decision approved"
                                + (" --preview-sha256 <huella-revisada>" if any(
                                    isinstance(item, dict) and item.get("tool") == "notificar_contacto_sintetico"
                                    for item in interrupts
                                ) else "")
                            ),
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 0

            reply_text = _extract_last_ai_text(result.get("messages", []))
            print(reply_text)
            return 0
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
