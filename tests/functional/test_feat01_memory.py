"""Pruebas funcionales: reinicio de proceso en disco y concurrencia WAL."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from src.agent.memory.sqlite_memory import (
    SqliteLongTermStore,
    has_active_duplicate_escalation,
    load_recent_dealer_incidents,
    load_recent_hitl_decisions,
    open_checkpointer,
)

ROOT = Path(__file__).resolve().parents[2]

_WRITER = """
import sys
from typing import TypedDict
from langgraph.graph import END, START, StateGraph
from src.agent.memory.sqlite_memory import (
    SqliteLongTermStore, open_checkpointer, record_dealer_incident, record_hitl_audit_event,
)

class State(TypedDict):
    count: int

builder = StateGraph(State)
builder.add_node("inc", lambda state: {"count": state["count"] + 1})
builder.add_edge(START, "inc")
builder.add_edge("inc", END)

with open_checkpointer(sys.argv[1]) as saver:
    builder.compile(checkpointer=saver).invoke(
        {"count": 41}, {"configurable": {"thread_id": "thread-restart"}}
    )

store = SqliteLongTermStore(sys.argv[2])
record_dealer_incident(
    store, dealer_code="SYN-064", case_id="CASE-R",
    health_snapshot={"status": "critico", "requires_escalation": True},
    escalation_outcome="approved",
)
record_hitl_audit_event(
    store, dealer_code="SYN-064", case_id="CASE-R", thread_id="thread-restart",
    tool_name="enviar_alerta_escalamiento", decision="approved", reasons=["critical_subsystem"],
)
store.close()
"""


class _State(TypedDict):
    count: int


def _journal_mode(path: str) -> str:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA journal_mode;").fetchone()[0]
    finally:
        conn.close()


def test_state_survives_process_restart(tmp_path):
    checkpoints = str(tmp_path / "checkpoints.db")
    long_term = str(tmp_path / "long_term_store.db")
    subprocess.run(
        [sys.executable, "-c", _WRITER, checkpoints, long_term], cwd=ROOT, check=True, timeout=60
    )

    builder = StateGraph(_State)
    builder.add_node("inc", lambda state: {"count": state["count"] + 1})
    builder.add_edge(START, "inc")
    builder.add_edge("inc", END)
    with open_checkpointer(checkpoints) as saver:
        graph = builder.compile(checkpointer=saver)
        snapshot = graph.get_state({"configurable": {"thread_id": "thread-restart"}})
        assert snapshot.values == {"count": 42}

    store = SqliteLongTermStore(long_term)
    assert load_recent_dealer_incidents(store, "SYN-064")[0]["case_id"] == "CASE-R"
    assert load_recent_hitl_decisions(store, "SYN-064")[0]["thread_id"] == "thread-restart"
    assert has_active_duplicate_escalation(store, dealer_code="SYN-064", status="critico")
    store.close()

    assert _journal_mode(checkpoints) == "wal"
    assert _journal_mode(long_term) == "wal"


def test_concurrent_reads_and_writes_do_not_lock(tmp_path):
    db = str(tmp_path / "concurrent.db")
    store = SqliteLongTermStore(db)
    namespace = ("dealers", "SYN-064", "load")

    def worker(index: int) -> None:
        store.put(namespace, f"k{index}", {"i": index})
        assert store.get(namespace, f"k{index}").value == {"i": index}
        store.search(namespace, limit=20)

    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(worker, range(300)))  # propaga cualquier excepción del hilo

    assert len(store.search(namespace, limit=1000)) == 300
    assert _journal_mode(db) == "wal"
    store.close()
