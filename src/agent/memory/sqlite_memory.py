"""Persistencia SQLite para corto plazo (SqliteSaver) y largo plazo (BaseStore)."""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator, Literal
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.store.base import (
    BaseStore,
    GetOp,
    Item,
    ListNamespacesOp,
    MatchCondition,
    Op,
    PutOp,
    Result,
    SearchItem,
    SearchOp,
)

from src.agent.guardrails.input_guard import mask_pii

_SEARCH_PAGE_SIZE = 200


class MemoryPersistenceError(RuntimeError):
    """Fallo controlado de persistencia: JSON corrupto o error irrecuperable de SQLite."""


class SqliteLongTermStore(BaseStore):
    """Implementación persistente en SQLite de BaseStore para memoria entre hilos y sesiones."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self._persistent_conn: sqlite3.Connection | None = (
            sqlite3.connect(":memory:", check_same_thread=False) if db_path == ":memory:" else None
        )
        try:
            self._init_schema()
        except sqlite3.Error as exc:
            raise MemoryPersistenceError(f"No se pudo inicializar el store SQLite: {exc}") from exc

    def _connect(self) -> sqlite3.Connection:
        if self._persistent_conn is not None:
            return self._persistent_conn
        conn = sqlite3.connect(self.db_path, timeout=10.0, check_same_thread=False)
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
        except sqlite3.Error:
            conn.close()
            raise
        return conn

    def _close_if_ephemeral(self, conn: sqlite3.Connection) -> None:
        if self._persistent_conn is None:
            conn.close()

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_long_term_store (
                    namespace TEXT NOT NULL,
                    item_key TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (namespace, item_key)
                );
                """
            )
            conn.commit()
        finally:
            self._close_if_ephemeral(conn)

    @staticmethod
    def _ns_to_str(namespace: tuple[str, ...]) -> str:
        return "/".join(namespace)

    @staticmethod
    def _str_to_ns(raw: str) -> tuple[str, ...]:
        return tuple(raw.split("/")) if raw else ()

    def batch(self, ops: Iterable[Op]) -> list[Result]:
        """Ejecuta operaciones de lectura, búsqueda y escritura sobre SQLite.

        Raises:
            MemoryPersistenceError: ante JSON corrupto o errores de SQLite; la
                transacción en curso se revierte.
        """
        try:
            return self._run_batch(ops)
        except json.JSONDecodeError as exc:
            raise MemoryPersistenceError(f"JSON corrupto en el store SQLite: {exc}") from exc
        except sqlite3.Error as exc:
            raise MemoryPersistenceError(f"Fallo de SQLite en el store: {exc}") from exc

    def _run_batch(self, ops: Iterable[Op]) -> list[Result]:
        results: list[Result] = []
        conn = self._connect()
        try:
            now_iso = datetime.now(timezone.utc).isoformat()
            for op in ops:
                if isinstance(op, GetOp):
                    row = conn.execute(
                        "SELECT value_json, created_at, updated_at FROM agent_long_term_store "
                        "WHERE namespace = ? AND item_key = ?",
                        (self._ns_to_str(op.namespace), op.key),
                    ).fetchone()
                    if row is None:
                        results.append(None)
                    else:
                        results.append(
                            Item(
                                value=json.loads(row[0]),
                                key=op.key,
                                namespace=op.namespace,
                                created_at=datetime.fromisoformat(row[1]),
                                updated_at=datetime.fromisoformat(row[2]),
                            )
                        )
                elif isinstance(op, PutOp):
                    ns_key = self._ns_to_str(op.namespace)
                    if op.value is None:
                        conn.execute(
                            "DELETE FROM agent_long_term_store WHERE namespace = ? AND item_key = ?",
                            (ns_key, op.key),
                        )
                    else:
                        payload = json.dumps(op.value, ensure_ascii=False)
                        conn.execute(
                            """
                            INSERT INTO agent_long_term_store (namespace, item_key, value_json, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(namespace, item_key) DO UPDATE SET
                                value_json = excluded.value_json,
                                updated_at = excluded.updated_at
                            """,
                            (ns_key, op.key, payload, now_iso, now_iso),
                        )
                    results.append(None)
                elif isinstance(op, SearchOp):
                    prefix = self._ns_to_str(op.namespace_prefix)
                    rows = conn.execute(
                        "SELECT namespace, item_key, value_json, created_at, updated_at "
                        "FROM agent_long_term_store "
                        "WHERE namespace = ? OR namespace LIKE ? "
                        "ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                        (prefix, f"{prefix}/%", op.limit, op.offset),
                    ).fetchall()
                    items: list[SearchItem] = []
                    for row in rows:
                        val = json.loads(row[2])
                        if op.filter and not all(val.get(k) == v for k, v in op.filter.items()):
                            continue
                        items.append(
                            SearchItem(
                                namespace=self._str_to_ns(row[0]),
                                key=row[1],
                                value=val,
                                created_at=datetime.fromisoformat(row[3]),
                                updated_at=datetime.fromisoformat(row[4]),
                                score=1.0,
                            )
                        )
                    results.append(items)
                elif isinstance(op, ListNamespacesOp):
                    rows = conn.execute(
                        "SELECT DISTINCT namespace FROM agent_long_term_store ORDER BY namespace ASC"
                    ).fetchall()
                    namespaces = [self._str_to_ns(r[0]) for r in rows]
                    if op.match_conditions:
                        namespaces = [
                            ns for ns in namespaces if _matches_conditions(ns, op.match_conditions)
                        ]
                    if op.max_depth is not None:
                        namespaces = sorted({ns[: op.max_depth] for ns in namespaces})
                    results.append(namespaces[op.offset : op.offset + op.limit])
                else:
                    raise TypeError(f"Operación no soportada en SqliteLongTermStore: {type(op)!r}")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            self._close_if_ephemeral(conn)
        return results

    async def abatch(self, ops: Iterable[Op]) -> list[Result]:
        """Delegación asíncrona compatible con ejecución en bucle de eventos."""
        return self.batch(ops)

    def close(self) -> None:
        if self._persistent_conn is not None:
            self._persistent_conn.close()
            self._persistent_conn = None


def _matches_conditions(
    namespace: tuple[str, ...], conditions: Iterable[MatchCondition]
) -> bool:
    for cond in conditions:
        path = tuple(cond.path)
        if cond.match_type == "prefix":
            if len(namespace) < len(path) or any(
                p != "*" and namespace[idx] != p for idx, p in enumerate(path)
            ):
                return False
        elif cond.match_type == "suffix":
            if len(namespace) < len(path) or any(
                p != "*" and namespace[len(namespace) - len(path) + idx] != p
                for idx, p in enumerate(path)
            ):
                return False
    return True


@contextmanager
def open_checkpointer(db_path: str) -> Iterator[SqliteSaver]:
    """Abre un SqliteSaver conectado al archivo local configurado.

    Raises:
        MemoryPersistenceError: si SQLite falla al abrir o durante el uso del saver,
            o si un registro JSON del checkpoint está corrupto.
    """
    if db_path != ":memory:":
        Path(db_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(db_path, timeout=10.0, check_same_thread=False)
        if db_path != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL;")
        saver = SqliteSaver(conn)
        saver.setup()
        yield saver
    except json.JSONDecodeError as exc:
        raise MemoryPersistenceError(f"JSON corrupto en el checkpointer: {exc}") from exc
    except sqlite3.Error as exc:
        raise MemoryPersistenceError(f"Fallo de SQLite en el checkpointer: {exc}") from exc
    finally:
        if conn is not None:
            conn.close()


def load_recent_dealer_incidents(
    store: BaseStore, dealer_code: str, limit: int = 3
) -> list[dict[str, Any]]:
    """Recupera los últimos registros operativos de la sucursal desde BaseStore."""
    items = store.search(("dealers", dealer_code, "incidents"), limit=limit)
    return [item.value for item in items]


def record_dealer_incident(
    store: BaseStore,
    *,
    dealer_code: str,
    case_id: str,
    health_snapshot: dict[str, Any] | None,
    escalation_outcome: str,
) -> None:
    """Registra el cierre operativo sanitizado de una corrida en BaseStore."""
    timestamp = datetime.now(timezone.utc).isoformat()
    payload = {
        "case_id": case_id,
        "dealer_code": dealer_code,
        "timestamp": timestamp,
        "status": (health_snapshot or {}).get("status", "sin_evaluar"),
        "occupancy_pct": (health_snapshot or {}).get("occupancy_pct"),
        "requires_escalation": bool((health_snapshot or {}).get("requires_escalation", False)),
        "escalation_outcome": escalation_outcome,
    }
    store.put(("dealers", dealer_code, "incidents"), case_id, payload)


def record_hitl_audit_event(
    store: BaseStore,
    *,
    dealer_code: str,
    case_id: str,
    thread_id: str,
    tool_name: str,
    decision: Literal["approved", "rejected"],
    reasons: list[str],
    reviewer_note: str | None = None,
    reviewer_id: str | None = None,
) -> dict[str, Any]:
    """Registra una decisión humana en la bitácora de auditoría de la sucursal.

    Cada llamada crea un registro nuevo (nunca sobrescribe decisiones previas del
    mismo caso). Los textos libres se enmascaran antes de persistirse.

    Raises:
        ValueError: si ``decision`` no es ``approved`` ni ``rejected``.
        MemoryPersistenceError: si el store no puede escribir.
    """
    if decision not in ("approved", "rejected"):
        raise ValueError(f"Decisión HITL no válida: {decision!r}")
    payload: dict[str, Any] = {
        "dealer_code": dealer_code,
        "case_id": case_id,
        "thread_id": mask_pii(thread_id)[0],
        "thread_sha256": sha256(thread_id.encode()).hexdigest(),
        "tool_name": tool_name,
        "decision": decision,
        "reasons": [mask_pii(reason)[0] for reason in reasons],
        "reviewer_note": None if reviewer_note is None else mask_pii(reviewer_note)[0],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if reviewer_id is not None:
        payload["reviewer_id"] = mask_pii(reviewer_id)[0]
    store.put(("dealers", dealer_code, "hitl_audit"), f"{case_id}:{uuid4().hex}", payload)
    return payload


def load_recent_hitl_decisions(
    store: BaseStore, dealer_code: str, limit: int = 5, *, thread_id: str | None = None,
) -> list[dict[str, Any]]:
    """Recupera las decisiones humanas más recientes de la sucursal (la última primero)."""
    if limit <= 0:
        return []
    items = store.search(("dealers", dealer_code, "hitl_audit"), limit=limit)
    decisions = [item.value for item in items]
    if thread_id is None:
        return decisions
    digest = sha256(thread_id.encode()).hexdigest()
    return [
        decision for decision in decisions
        if decision.get("thread_sha256", "") == digest
        or ("thread_sha256" not in decision and decision.get("thread_id") == thread_id)
    ]


def has_active_duplicate_escalation(
    store: BaseStore,
    *,
    dealer_code: str,
    status: str,
    cooldown_minutes: int = 30,
) -> bool:
    """Indica si ya existe un escalamiento con el mismo estado dentro de la ventana.

    Revisa todos los incidentes de la sucursal. Un registro sin marca de tiempo
    legible se ignora, para no suprimir una alerta por un dato defectuoso.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=cooldown_minutes)
    offset = 0
    while True:
        items = store.search(
            ("dealers", dealer_code, "incidents"), limit=_SEARCH_PAGE_SIZE, offset=offset
        )
        for item in items:
            incident = item.value
            if incident.get("requires_escalation") is not True or incident.get("status") != status:
                continue
            try:
                recorded_at = datetime.fromisoformat(str(incident.get("timestamp")))
            except ValueError:
                continue
            if recorded_at.tzinfo is None:
                recorded_at = recorded_at.replace(tzinfo=timezone.utc)
            if recorded_at >= cutoff:
                return True
        if len(items) < _SEARCH_PAGE_SIZE:
            return False
        offset += _SEARCH_PAGE_SIZE
