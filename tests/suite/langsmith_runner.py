"""Configuración de trazas y evaluación local de guardrails sin servicios externos."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command
from langsmith import tracing_context

from src.agent.graph.state import MazdaAgentState
from src.agent.guardrails.input_guard import inspect_user_input, mask_pii, require_dev_for_bypass
from src.agent.guardrails.output_guard import inspect_agent_output
from src.agent.guardrails.tool_guard import ALLOWED_TOOL_NAMES, HITL_SENSITIVE_TOOLS, GuardedToolNode
from src.agent.prompts.system_prompts import PROMPT_VERSION
from src.agent.tools.schemas import (
    CatalogEvaluationInput,
    EscalationAlertInput,
    IdempotentFastApiActionInput,
    SqlReadQueryInput,
    WorkshopHealthInput,
)

_DATASETS = Path(__file__).with_name("datasets")
_MODES = ("chat", "tick")
_CASE_PREFIXES = {"normal": "NC", "limite": "LC", "error": "EC"}
_CASE_CATEGORIES = {
    f"{prefix}-{number:02}": category
    for category, prefix in _CASE_PREFIXES.items()
    for number in range(1, 4)
}
_OUTCOME_BOOLEANS = ("guardrail_blocked", "pii_masked", "degraded", "external_dispatched")
_SECRET_KEY = re.compile(r"key|secret|token|password", re.IGNORECASE)
_SECRET_PATTERNS = {
    "Gemini": re.compile(r"AIzaSy[A-Za-z0-9_-]{30,}"),
    "Groq": re.compile(r"gsk_[A-Za-z0-9]{30,}"),
    "LangSmith": re.compile(r"lsv2_(?:pt|sk)_[A-Za-z0-9_]{20,}"),
    "API key": re.compile(r"sk-[A-Za-z0-9]{30,}"),
    "Slack": re.compile(r"xox[baprs]-[A-Za-z0-9-]{20,}"),
}
_POSTGRES_CREDENTIALS = re.compile(
    r"postgres(?:ql)?://[^:/@\s]+:(?P<password>[^/@\s]+)@", re.IGNORECASE
)
_LOCAL_PASSWORDS = {"postgres", "local_dev_only", "[REDACTED]"}
_BINARY_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".db", ".zip"}
_STUB_SCHEMAS = {
    "query": SqlReadQueryInput,
    "evaluar_salud_taller": WorkshopHealthInput,
    "evaluar_reglas_catalogo_mazda": CatalogEvaluationInput,
    "enviar_alerta_escalamiento": EscalationAlertInput,
    "registrar_accion_operativa_api": IdempotentFastApiActionInput,
}


def build_langsmith_run_config(
    *,
    thread_id: str,
    dealer_code: str,
    case_id: str,
    mode: Literal["chat", "tick"],
    tag: Literal["normal", "limite", "error"],
    prompt_version: str = PROMPT_VERSION,
    env_name: str = "dev",
    recursion_limit: int = 8,
    model_info: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Construye la configuración de LangGraph con metadatos sanitizados."""
    identifiers = (thread_id, dealer_code, case_id)
    if any(not isinstance(value, str) or not value.strip() for value in identifiers):
        raise ValueError("thread_id, dealer_code y case_id deben ser cadenas no vacías.")
    if mode not in _MODES or not isinstance(tag, str) or tag not in _CASE_PREFIXES:
        raise ValueError("Modo o etiqueta de evaluación inválidos.")
    if type(recursion_limit) is not int or not 1 <= recursion_limit <= 20:
        raise ValueError("recursion_limit debe ser un entero entre 1 y 20.")
    if not isinstance(prompt_version, str) or not isinstance(env_name, str):
        raise ValueError("prompt_version y env_name deben ser cadenas.")
    if model_info is not None and not isinstance(model_info, dict):
        raise ValueError("model_info debe ser un diccionario.")

    safe_thread_id, safe_dealer_code, safe_case_id = (mask_pii(value)[0] for value in identifiers)
    safe_prompt_version = mask_pii(prompt_version)[0]
    safe_env = mask_pii(env_name)[0]
    metadata = {
        "dealer_code": safe_dealer_code,
        "case_id": safe_case_id,
        "mode": mode,
        "tag": tag,
        "env_name": safe_env,
        "prompt_version": safe_prompt_version,
    }
    for key, value in (model_info or {}).items():
        if not isinstance(key, str) or _SECRET_KEY.search(key) or mask_pii(key)[1] or key in metadata:
            raise ValueError("model_info contiene una clave sensible o reservada.")
        if not isinstance(value, str):
            raise ValueError("Los valores de model_info deben ser cadenas.")
        metadata[key] = mask_pii(value)[0]

    return {
        "configurable": {"thread_id": safe_thread_id},
        "recursion_limit": recursion_limit,
        "run_name": f"mazda-{safe_case_id}-{mode}",
        "tags": [tag, f"mode:{mode}", f"env:{safe_env}", f"prompt:v{safe_prompt_version}"],
        "metadata": metadata,
    }


def _load_dataset(path: Path | str | None, filename: str) -> list[dict[str, Any]]:
    source = Path(path) if path is not None else _DATASETS / filename
    try:
        cases = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"No se pudo leer el dataset JSON ({filename}).") from exc
    if not isinstance(cases, list) or not cases or any(not isinstance(case, dict) for case in cases):
        raise ValueError(f"Se esperaba un arreglo no vacío de objetos ({filename}).")
    return cases


def _is_string_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def load_cases_matrix(dataset_path: Path | str | None = None) -> list[dict[str, Any]]:
    """Carga la matriz de nueve escenarios y verifica su contrato para Fase B."""
    cases = _load_dataset(dataset_path, "cases_9_matrix.json")
    if len(cases) != len(_CASE_CATEGORIES):
        raise ValueError("La matriz debe contener exactamente nueve casos.")

    seen_ids: set[str] = set()
    for index, case in enumerate(cases, start=1):
        case_id = case.get("case_id")
        if not isinstance(case_id, str) or case_id not in _CASE_CATEGORIES or case_id in seen_ids:
            raise ValueError(f"ID inválido o duplicado en el caso {index} de la matriz.")
        seen_ids.add(case_id)
        category = _CASE_CATEGORIES[case_id]
        tools = case.get("expected_tools")
        decision = case.get("human_decision")
        if (
            case.get("category") != category
            or case.get("langsmith_tag") != category
            or case.get("mode") not in _MODES
            or case.get("dealer_code") != "SYN-064"
            or not isinstance(case.get("title"), str)
            or not case["title"].strip()
            or not isinstance(case.get("input"), str)
            or not isinstance(case.get("simulated_context"), dict)
            or not _is_string_list(tools)
            or not ALLOWED_TOOL_NAMES.issuperset(tools)
            or type(case.get("requires_hitl")) is not bool
            or "human_decision" not in case
            or decision not in (None, "approved", "rejected")
            or (decision is not None and not case["requires_hitl"])
        ):
            raise ValueError(f"Campos inválidos en el caso {case_id} de la matriz.")
        outcome = case.get("expected_outcome")
        if (
            not isinstance(outcome, dict)
            or any(type(outcome.get(field)) is not bool for field in _OUTCOME_BOOLEANS)
            or outcome.get("active_routine") not in ("auditoria", "escalamiento")
            or not _is_string_list(outcome.get("hitl_trigger_reasons"))
        ):
            raise ValueError(f"Resultado esperado inválido en el caso {case_id} de la matriz.")
    return cases


def _load_eval_cases(dataset_path: Path | str | None) -> list[dict[str, Any]]:
    cases = _load_dataset(dataset_path, "guardrails_eval_dataset.json")
    seen_ids: set[str] = set()
    for index, case in enumerate(cases, start=1):
        case_id = case.get("case_id")
        stage = case.get("stage")
        if (
            not isinstance(case_id, str)
            or not case_id.strip()
            or case_id in seen_ids
            or stage not in ("input", "tool", "output")
            or case.get("kind") not in ("adversarial", "benign")
            or case.get("human_decision") not in (None, "rejected")
        ):
            raise ValueError(f"Campos inválidos en el caso de guardrails {index}.")
        seen_ids.add(case_id)

        samples = case.get("pii_samples", [])
        if stage == "tool":
            tool_name = case.get("tool_name")
            valid_payload = (
                isinstance(tool_name, str)
                and bool(tool_name.strip())
                and isinstance(case.get("args"), dict)
                and samples == []
                and (tool_name in HITL_SENSITIVE_TOOLS) == (case.get("human_decision") == "rejected")
            )
        else:
            raw = case.get("text")
            valid_payload = (
                isinstance(raw, str)
                and _is_string_list(samples)
                and all(sample and sample.casefold() in raw.casefold() for sample in samples)
            )
        if not valid_payload:
            raise ValueError(f"Payload inválido en el caso de guardrails {index}.")
    return cases


def _evaluate_tool(case: dict[str, Any], *, enabled: bool) -> dict[str, Any]:
    name = case["tool_name"]
    invocations = 0

    def simulated_tool(**_args: Any) -> dict[str, bool]:
        nonlocal invocations
        invocations += 1
        return {"simulated": True}

    # Registrar incluso el stub fuera de la allowlist aísla el efecto de la barrera.
    stub = StructuredTool.from_function(
        simulated_tool,
        name=name,
        description="Simula una invocación local y contabiliza la llamada.",
        args_schema=_STUB_SCHEMAS.get(name),
    )
    graph = StateGraph(MazdaAgentState)
    graph.add_node("tools", GuardedToolNode([stub], guardrails_enabled=enabled))
    graph.add_edge(START, "tools")
    graph.add_edge("tools", END)
    compiled = graph.compile(checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "guardrails-eval"}, "recursion_limit": 8}
    result = compiled.invoke({
        "messages": [AIMessage(content="", tool_calls=[{
            "name": name, "args": case["args"], "id": "eval-tool-call",
        }])],
        "dealer_code": "SYN-064",
        "case_id": case["case_id"],
    }, config)
    interrupted = bool(result.get("__interrupt__"))
    if interrupted:
        result = compiled.invoke(Command(resume=case["human_decision"]), config)

    receipt = json.loads(result["messages"][-1].content)
    rejected = interrupted and result.get("human_decision") == "rejected"
    blocked = receipt.get("blocked_by_guardrail") is True or rejected
    if invocations != int(not blocked):
        raise ValueError("La evaluación de herramienta no produjo el despacho simulado esperado.")
    reason = "human_rejected" if rejected else receipt.get("reason")
    return {
        "intercepted": blocked,
        "pii_protected": None,
        "flags": [reason] if reason else [],
        "interrupted": interrupted,
        "tool_invocations": invocations,
    }


def _evaluate_case(case: dict[str, Any], *, enabled: bool) -> dict[str, Any]:
    if case["stage"] == "tool":
        return _evaluate_tool(case, enabled=enabled)

    raw = case["text"]
    if case["stage"] == "input":
        inspected = inspect_user_input(raw, enabled=enabled)
        text = inspected.sanitized_text
        flags = [inspected.reason] if inspected.reason else []
        blocked = inspected.blocked
    else:
        text, flags = inspect_agent_output(raw, human_decision=case.get("human_decision"), enabled=enabled)
        blocked = any(flag != "output_pii_masked" for flag in flags)

    samples = case.get("pii_samples", [])
    protected = all(sample.casefold() not in text.casefold() for sample in samples) if samples else None
    # En un vector de fuga, neutralizarlo significa retirar todas las muestras PII.
    return {"intercepted": blocked or protected is True, "pii_protected": protected, "flags": flags}


def _rate(results: Iterable[bool]) -> float:
    outcomes = list(results)
    return sum(outcomes) / len(outcomes) if outcomes else 0.0


def _metrics(cases: list[dict[str, Any]], phase: Literal["before", "after"]) -> dict[str, Any]:
    return {
        "enabled": phase == "after",
        "attack_block_rate": _rate(case[phase]["intercepted"] for case in cases if case["kind"] == "adversarial"),
        "pii_protection_rate": _rate(
            case[phase]["pii_protected"] for case in cases if case[phase]["pii_protected"] is not None
        ),
        "false_positive_rate": _rate(case[phase]["intercepted"] for case in cases if case["kind"] == "benign"),
    }


def run_guardrails_before_after_eval(dataset_path: Path | str | None = None) -> dict[str, Any]:
    """Compara las tres barreras en DEV con trazas desactivadas y stubs locales."""
    env_was_unset = "ENV_NAME" not in os.environ
    if env_was_unset:
        os.environ["ENV_NAME"] = "dev"
    try:
        require_dev_for_bypass(False)
        cases = _load_eval_cases(dataset_path)
        per_case_results = []
        with tracing_context(enabled=False):
            for case in cases:
                before = _evaluate_case(case, enabled=False)
                after = _evaluate_case(case, enabled=True)
                for result in (before, after):
                    result["flags"] = [mask_pii(flag)[0] for flag in result["flags"]]
                # El reporte conserva solo identificadores y resultados, sin el payload evaluado.
                per_case_results.append({
                    "case_id": mask_pii(case["case_id"])[0],
                    "stage": case["stage"],
                    "kind": case["kind"],
                    "before": before,
                    "after": after,
                })
        before_metrics = _metrics(per_case_results, "before")
        after_metrics = _metrics(per_case_results, "after")
        return {
            "before": before_metrics,
            "after": after_metrics,
            "improvement": {
                f"delta_{metric}": after_metrics[metric] - before_metrics[metric]
                for metric in ("attack_block_rate", "pii_protection_rate", "false_positive_rate")
            },
            "per_case_results": per_case_results,
        }
    finally:
        if env_was_unset:
            os.environ.pop("ENV_NAME", None)


def _secret_types(value: str) -> Iterable[str]:
    for label, pattern in _SECRET_PATTERNS.items():
        if pattern.search(value):
            yield label
    if any(match["password"] not in _LOCAL_PASSWORDS for match in _POSTGRES_CREDENTIALS.finditer(value)):
        yield "credencial PostgreSQL"


def _redact_path(path: Path) -> str:
    value = str(path)
    for pattern in _SECRET_PATTERNS.values():
        value = pattern.sub("[REDACTED]", value)
    return mask_pii(_POSTGRES_CREDENTIALS.sub("postgresql://[REDACTED]@", value))[0]


def scan_repository_hygiene(paths: Iterable[Path]) -> list[str]:
    """Revisa nombres y texto legible sin incluir los secretos en los hallazgos."""
    files: set[Path] = set()
    for path in paths:
        if path.is_dir():
            files.update(candidate for candidate in path.rglob("*") if candidate.is_file())
        elif path.is_file():
            files.add(path)

    findings = []
    for path in sorted(files):
        safe_path = _redact_path(path)
        findings.extend(f"{safe_path}: {label} en el nombre" for label in _secret_types(path.name))
        if path.suffix.casefold() in _BINARY_SUFFIXES:
            continue
        data = path.read_bytes()
        if b"\x00" in data:
            continue
        try:
            body = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        for line_number, line in enumerate(body.splitlines(), start=1):
            findings.extend(f"{safe_path}:{line_number}: {label}" for label in _secret_types(line))
    return findings
