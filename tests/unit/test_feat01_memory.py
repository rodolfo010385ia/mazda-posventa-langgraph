"""Pruebas unitarias de persistencia SQLite, auditoría HITL y semillas SQL."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import sqlite3

from langgraph.store.base import MatchCondition, ListNamespacesOp
import pytest

from src.agent.memory.sqlite_memory import (
    MemoryPersistenceError,
    SqliteLongTermStore,
    has_active_duplicate_escalation,
    load_recent_hitl_decisions,
    open_checkpointer,
    record_hitl_audit_event,
)

ROOT = Path(__file__).resolve().parents[2]
SEED_DIR = ROOT / "infra" / "seed"
INCIDENTS = ("dealers", "SYN-064", "incidents")


@pytest.fixture
def store():
    instance = SqliteLongTermStore(":memory:")
    yield instance
    instance.close()


def _audit(store, case_id="CASE-1", decision="approved", **extra):
    return record_hitl_audit_event(
        store,
        dealer_code="SYN-064",
        case_id=case_id,
        thread_id="thread-1",
        tool_name="enviar_alerta_escalamiento",
        decision=decision,
        reasons=["saturation_gte_95"],
        **extra,
    )


def _incident(store, key, *, minutes_ago, status="critico", requires_escalation=True):
    moment = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    store.put(
        INCIDENTS,
        key,
        {"status": status, "requires_escalation": requires_escalation, "timestamp": moment.isoformat()},
    )


def test_put_get_update_delete(store):
    ns = ("dealers", "SYN-064", "notes")
    store.put(ns, "a", {"n": 1})
    first = store.get(ns, "a")
    assert first.value == {"n": 1}
    store.put(ns, "a", {"n": 2})
    second = store.get(ns, "a")
    assert second.value == {"n": 2}
    assert second.created_at == first.created_at
    store.delete(ns, "a")  # PutOp con value=None
    assert store.get(ns, "a") is None


def test_search_with_filter_and_namespace_isolation(store):
    store.put(("dealers", "SYN-064", "notes"), "a", {"kind": "x"})
    store.put(("dealers", "SYN-064", "notes"), "b", {"kind": "y"})
    store.put(("dealers", "SYN-065", "notes"), "c", {"kind": "x"})
    found = store.search(("dealers", "SYN-064"), filter={"kind": "x"})
    assert [item.key for item in found] == ["a"]


def test_list_namespaces_prefix_suffix_max_depth(store):
    store.put(("dealers", "SYN-064", "incidents"), "a", {})
    store.put(("dealers", "SYN-064", "hitl_audit"), "b", {})
    store.put(("system", "config"), "c", {})

    assert len(store.list_namespaces(prefix=("dealers",))) == 2
    assert store.list_namespaces(suffix=("incidents",)) == [("dealers", "SYN-064", "incidents")]
    assert store.list_namespaces(max_depth=1) == [("dealers",), ("system",)]
    [raw] = store.batch(
        [ListNamespacesOp(match_conditions=(MatchCondition("prefix", ("system",)),))]
    )
    assert raw == [("system", "config")]


@pytest.mark.parametrize("operation", ["get", "search"])
def test_corrupt_json_raises_controlled_error(tmp_path, operation):
    db = str(tmp_path / "store.db")
    store = SqliteLongTermStore(db)
    store.put(("ns",), "k", {"ok": True})
    conn = sqlite3.connect(db)
    conn.execute("UPDATE agent_long_term_store SET value_json = '{corrupto'")
    conn.commit()
    conn.close()
    with pytest.raises(MemoryPersistenceError):
        store.get(("ns",), "k") if operation == "get" else store.search(("ns",))


def test_sqlite_failure_raises_controlled_error(tmp_path):
    db = tmp_path / "no_es_sqlite.db"
    db.write_bytes(b"esto no es una base de datos" * 100)
    with pytest.raises(MemoryPersistenceError):
        SqliteLongTermStore(str(db))
    with pytest.raises(MemoryPersistenceError):
        with open_checkpointer(str(db)):
            pass


def test_failed_batch_is_rolled_back(store):
    store.put(("ns",), "k", {"n": 1})
    store._persistent_conn.execute(
        "CREATE TRIGGER boom BEFORE INSERT ON agent_long_term_store "
        "WHEN NEW.item_key = 'bad' BEGIN SELECT RAISE(ABORT, 'boom'); END"
    )
    from langgraph.store.base import PutOp

    with pytest.raises(MemoryPersistenceError):
        store.batch([PutOp(("ns",), "good", {}), PutOp(("ns",), "bad", {})])
    assert store.get(("ns",), "good") is None


def test_hitl_audit_keeps_every_decision_newest_first(store):
    first = _audit(store, decision="rejected")
    _audit(store, decision="approved")
    decisions = load_recent_hitl_decisions(store, "SYN-064")
    assert [d["decision"] for d in decisions] == ["approved", "rejected"]
    assert datetime.fromisoformat(first["timestamp"]).utcoffset() == timedelta(0)
    assert len(load_recent_hitl_decisions(store, "SYN-064", limit=1)) == 1
    assert load_recent_hitl_decisions(store, "SYN-064", limit=0) == []
    assert load_recent_hitl_decisions(store, "SYN-065") == []


def test_hitl_audit_masks_note_and_rejects_unknown_decision(store):
    event = _audit(store, reviewer_note="avisar a persona@example.com")
    assert "persona@example.com" not in event["reviewer_note"]
    with pytest.raises(ValueError):
        _audit(store, decision="quizas")


def test_duplicate_escalation_window(store):
    check = lambda **kw: has_active_duplicate_escalation(
        store, dealer_code="SYN-064", status="critico", **kw
    )
    assert check() is False
    _incident(store, "old", minutes_ago=45)
    assert check() is False
    assert check(cooldown_minutes=60) is True
    _incident(store, "no-esc", minutes_ago=1, requires_escalation=False)
    _incident(store, "other", minutes_ago=1, status="alerta")
    assert check() is False
    _incident(store, "recent", minutes_ago=29)
    assert check() is True


def test_duplicate_escalation_scans_beyond_first_page(store):
    _incident(store, "match", minutes_ago=5)
    for index in range(250):
        _incident(store, f"noise-{index}", minutes_ago=1, status="normal", requires_escalation=False)
    assert has_active_duplicate_escalation(store, dealer_code="SYN-064", status="critico")


def _sql(name: str) -> str:
    """Sentencias SQL sin comentarios, en minúsculas."""
    return re.sub(r"--[^\n]*", "", (SEED_DIR / name).read_text(encoding="utf-8")).lower()


def test_seed_contains_syn064_and_full_catalog():
    schema = _sql("01_schema_and_seed_syn064.sql")
    assert "'syn-064'" in schema
    for number in range(1, 13):
        assert f"'s{number}'" in schema


def test_seed_has_no_pii_identifiers():
    both = _sql("01_schema_and_seed_syn064.sql") + _sql("02_mcp_readonly_role.sql")
    assert re.search(r"(?<![a-z])(customers?|users?|vin|phones?|emails?|plates?)(?![a-z])", both) is None


def test_readonly_role_only_receives_read_privileges():
    role = _sql("02_mcp_readonly_role.sql")
    assert "create role mcp_readonly" in role
    assert "login password 'local_dev_only'" in role
    assert "revoke create on schema public from mcp_readonly" in role
    granted = {" ".join(p.split()) for p in re.findall(r"\bgrant\s+(.+?)\s+on\b", role, re.DOTALL)}
    assert granted == {"connect", "usage", "select"}


@pytest.mark.parametrize("name", ["01_schema_and_seed_syn064.sql", "02_mcp_readonly_role.sql"])
def test_seed_scripts_are_guarded_to_local_database(name):
    assert "current_database() <> 'mazda_posventa_seed'" in _sql(name)
    assert "54322" in (SEED_DIR / name).read_text(encoding="utf-8")
