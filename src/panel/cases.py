"""Catálogo de casos del panel: matriz sintética, semilla PostgreSQL DEV y casos personalizados."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from langchain_core.tools import BaseTool
from langgraph.store.base import BaseStore
from pydantic import ValidationError

from src.agent.control.contracts import CaseSpec
from src.agent.guardrails.tool_guard import validate_readonly_sql
from src.agent.memory.sqlite_memory import has_active_duplicate_escalation
from src.agent.tools.fastapi_client import redact_text

MATRIX_DECISIONS = {"EC-03": "rejected", "LC-02": "approved", "NC-03": "approved"}
_HIGH_SEVERITIES = frozenset({"alta", "critica", "crítica", "high", "critical"})
_ERROR_SEVERITIES = frozenset({"error", "critical", "critica", "crítica", "alta"})
_KEY_CLEAN = re.compile(r"[^A-Z0-9-]+")
_SUMMARY_LIMIT = 240


class CaseCatalogError(ValueError):
    """El caso solicitado no existe o no cumple el contrato."""


@dataclass(frozen=True)
class MatrixCase:
    """Caso de la matriz con metadatos de presentación y su decisión de referencia."""

    spec: CaseSpec
    title: str
    human_decision: str | None


def load_matrix_cases(path: Path | str) -> list[MatrixCase]:
    """Lee la matriz de casos y la convierte en ``CaseSpec`` validados de solo lectura."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    cases: list[MatrixCase] = []
    for item in raw:
        spec = CaseSpec(
            case_id=item["case_id"],
            source="matrix",
            dealer_code=item.get("dealer_code", "SYN-064"),
            mode=item.get("mode", "tick"),
            prompt=item.get("input", ""),
            simulated_context=dict(item.get("simulated_context") or {}),
            langsmith_tag=item.get("langsmith_tag", "normal"),
        )
        cases.append(MatrixCase(spec=spec, title=str(item.get("title", spec.case_id)), human_decision=item.get("human_decision")))
    return cases


def matrix_decision(case_id: str, default: str = "approved") -> str:
    """Decisión de referencia que aplica el comparador cuando la corrida pide aprobación."""
    return MATRIX_DECISIONS.get(case_id, default)


def build_custom_case(form: Mapping[str, Any]) -> CaseSpec:
    """Valida el formulario de caso nuevo; ``simulated_context`` llega como texto JSON opcional."""
    raw_context = form.get("simulated_context")
    context: dict[str, Any] | None
    if raw_context in (None, ""):
        context = None
    elif isinstance(raw_context, Mapping):
        context = dict(raw_context)
    else:
        try:
            parsed = json.loads(str(raw_context))
        except ValueError as exc:
            raise CaseCatalogError("simulated_context debe ser un objeto JSON válido.") from exc
        if not isinstance(parsed, dict):
            raise CaseCatalogError("simulated_context debe ser un objeto JSON.")
        context = parsed
    case_id = str(form.get("case_id") or "").strip().upper()
    if not case_id.startswith("CUS-"):
        case_id = f"CUS-{case_id}" if case_id else f"CUS-{datetime.now(UTC):%Y%m%d%H%M%S}"
    try:
        return CaseSpec(
            case_id=case_id,
            source="custom",
            dealer_code=str(form.get("dealer_code") or "SYN-064").strip().upper(),
            mode=str(form.get("mode") or "tick"),
            prompt=str(form.get("prompt") or ""),
            simulated_context=context,
            contact_alias=(str(form["contact_alias"]).strip() or None) if form.get("contact_alias") else None,
        )
    except ValidationError as exc:
        raise CaseCatalogError(f"Caso personalizado inválido: {exc.error_count()} errores de validación.") from exc


def _case_key(prefix: str, raw: Any) -> str:
    """Normaliza identificadores numéricos o UUID a la gramática de ``CaseSpec``."""
    key = _KEY_CLEAN.sub("-", str(raw).upper()).strip("-") or "SIN-ID"
    return f"SEED-{prefix}-{key}"[: len("SEED-") + 40].rstrip("-")


def _first(row: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return value
    return None


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def parse_query_rows(raw: Any) -> list[dict[str, Any]]:
    """Interpreta la salida de la herramienta ``query`` (lista, JSON o bloques de texto MCP)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if isinstance(raw, Mapping):
        if raw.get("ok") is False:
            return []
        raw = raw.get("rows", raw.get("data", []))
    if not isinstance(raw, list):
        return []
    rows: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, Mapping) and item.get("type") == "text" and isinstance(item.get("text"), str):
            rows.extend(parse_query_rows(item["text"]))
        elif isinstance(item, Mapping):
            rows.append(dict(item))
    return rows


def occupancy_from_row(row: Mapping[str, Any]) -> float | None:
    """Obtiene la ocupación tolerando columnas distintas entre la semilla y Supabase DEV."""
    direct = _as_float(_first(row, "occupancy_pct", "occupancy_percent", "occupancy_rate", "ocupacion_pct"))
    if direct is not None:
        return direct * 100 if 0 < direct <= 1 and "occupancy_rate" in row else direct
    total = _as_float(_first(row, "total_slots", "capacity", "total_capacity", "slots_total", "capacidad"))
    occupied = _as_float(_first(row, "occupied_slots", "booked_slots", "occupied", "slots_occupied", "ocupados"))
    if occupied is None:
        available = _as_float(_first(row, "available_slots", "free_slots", "disponibles"))
        if total is not None and available is not None:
            occupied = total - available
    if not total or occupied is None:
        return None
    return round(100.0 * occupied / total, 2)


@dataclass
class SeedCaseDiscovery:
    """Construye ``CaseSpec`` a partir de la semilla DEV usando únicamente ``SELECT`` validados.

    Funciona con ``postgres-seed`` (54332) y con Supabase DEV (54322): las consultas usan
    ``SELECT *`` y la normalización de columnas ocurre en Python.
    """

    query_tool: BaseTool | Callable[[str], Any]
    default_dealer_code: str = "SYN-064"
    store: BaseStore | None = None
    is_case_active: Callable[[str, str], bool] = lambda _dealer, _case: False
    error_window_hours: int | None = 24
    cooldown_minutes: int = 30
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    executed_sql: list[str] = field(default_factory=list)

    def queries(self) -> dict[str, str]:
        dealer = self.default_dealer_code.replace("'", "")
        return {
            "findings": "SELECT * FROM public.audit_findings WHERE status = 'abierto' LIMIT 10",
            "availability": f"SELECT * FROM public.v_branch_availability WHERE dealer_code = '{dealer}' LIMIT 20",
            "errors": "SELECT * FROM public.error_logs ORDER BY created_at DESC LIMIT 10",
        }

    def _run(self, sql: str) -> list[dict[str, Any]]:
        valid, reason = validate_readonly_sql(sql)
        if not valid:
            raise CaseCatalogError(f"Consulta de descubrimiento rechazada: {reason}")
        self.executed_sql.append(sql)
        tool = self.query_tool
        raw = tool.invoke({"sql": sql}) if isinstance(tool, BaseTool) else tool(sql)
        return parse_query_rows(raw)

    def _finding_cases(self) -> Iterable[tuple[CaseSpec, str | None]]:
        for row in self._run(self.queries()["findings"]):
            if str(row.get("status", "abierto")).lower() != "abierto":
                continue
            if str(row.get("severity", "")).strip().lower() not in _HIGH_SEVERITIES:
                continue
            dealer = str(row.get("dealer_code") or self.default_dealer_code)
            identifier = _first(row, "finding_id", "id") or "sin-id"
            summary = redact_text(str(_first(row, "summary", "description", "title") or ""))[:_SUMMARY_LIMIT]
            spec = CaseSpec(
                case_id=_case_key("FINDING", identifier), source="seed", dealer_code=dealer, mode="tick",
                prompt=f"Audita el hallazgo {identifier} de {dealer} (severidad {row.get('severity')}): {summary}",
                langsmith_tag="normal",
            )
            yield spec, None

    def _availability_cases(self) -> Iterable[tuple[CaseSpec, str | None]]:
        for row in self._run(self.queries()["availability"]):
            occupancy = occupancy_from_row(row)
            if occupancy is None or 50 <= occupancy < 95:
                continue
            dealer = str(row.get("dealer_code") or self.default_dealer_code)
            day = str(_first(row, "slot_date", "date", "day", "fecha") or "sin-fecha")
            status = "critico" if occupancy >= 95 else "alerta"
            spec = CaseSpec(
                case_id=_case_key("OCC", day.replace("-", "")[:8]), source="seed", dealer_code=dealer, mode="tick",
                prompt=f"Audita la ocupación de {dealer} para {day}: {occupancy:g} % de bahías ocupadas.",
                langsmith_tag="limite",
            )
            yield spec, status

    def _error_cases(self) -> Iterable[tuple[CaseSpec, str | None]]:
        cutoff = self.now() - timedelta(hours=self.error_window_hours) if self.error_window_hours else None
        for row in self._run(self.queries()["errors"]):
            if str(row.get("severity", "error")).strip().lower() not in _ERROR_SEVERITIES:
                continue
            created = _parse_datetime(row.get("created_at"))
            if cutoff is not None and created is not None and created < cutoff:
                continue
            dealer = str(row.get("dealer_code") or self.default_dealer_code)
            identifier = _first(row, "error_id", "id") or "sin-id"
            component = redact_text(str(row.get("component") or row.get("source") or "desconocido"))[:60]
            message = redact_text(str(row.get("message_sanitized") or row.get("message") or ""))[:_SUMMARY_LIMIT]
            spec = CaseSpec(
                case_id=_case_key("ERR", identifier), source="seed", dealer_code=dealer, mode="tick",
                prompt=f"Verifica el error {identifier} del componente {component} en {dealer}: {message}",
                langsmith_tag="error",
            )
            yield spec, None

    def discover(self, max_cases: int | None = None) -> list[CaseSpec]:
        """Devuelve casos pendientes deduplicados, sin exceder ``max_cases``."""
        found: list[CaseSpec] = []
        seen: set[tuple[str, str]] = set()
        for producer in (self._finding_cases, self._availability_cases, self._error_cases):
            for spec, escalation_status in producer():
                key = (spec.dealer_code, spec.case_id)
                if key in seen or self.is_case_active(spec.dealer_code, spec.case_id):
                    continue
                if escalation_status and self.store is not None and has_active_duplicate_escalation(
                    self.store, dealer_code=spec.dealer_code, status=escalation_status,
                    cooldown_minutes=self.cooldown_minutes,
                ):
                    continue
                seen.add(key)
                found.append(spec)
                if max_cases is not None and len(found) >= max_cases:
                    return found
        return found
