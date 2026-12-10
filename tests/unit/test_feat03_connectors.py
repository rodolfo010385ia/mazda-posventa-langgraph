"""Pruebas unitarias de idempotencia, redacción de credenciales y sanitización PII."""

from __future__ import annotations

import copy
import json

import pytest

from src.agent.tools.fastapi_client import compute_idempotency_key, redact_text, sanitize_payload
from src.agent.tools.mcp_postgres import _sanitize_error_message

VIN = "1HGCM82633A004352"
EMAIL = "cliente.sintetico@example.com"
PHONE = "5512345678"
PLATE = "ABC-123-D"
PII_VALUES = (VIN, EMAIL, PHONE, PLATE)


def test_idempotency_key_is_deterministic_and_prefixed() -> None:
    first = compute_idempotency_key("SYN-064", "case-001", "operational_escalation")
    second = compute_idempotency_key(" SYN-064 ", "case-001\n", " operational_escalation")

    assert first == second
    assert first.startswith("mzd-idem-")
    digest = first.removeprefix("mzd-idem-")
    assert len(digest) == 64
    assert set(digest) <= set("0123456789abcdef")


def test_idempotency_key_changes_with_each_component() -> None:
    base = ("SYN-064", "case-001", "operational_escalation")
    variants = [
        ("SYN-065", "case-001", "operational_escalation"),
        ("SYN-064", "case-002", "operational_escalation"),
        ("SYN-064", "case-001", "proactive_suboccupancy_campaign"),
    ]

    keys = {compute_idempotency_key(*parts) for parts in [base, *variants]}

    assert len(keys) == 4


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "PostgreSQL"])
def test_postgres_uri_credentials_are_redacted(scheme: str) -> None:
    raw = f"fallo al conectar a {scheme}://mcp_readonly:s3cr3t-pass@db.local:54332/postgres (timeout)"

    for cleaned in (redact_text(raw), _sanitize_error_message(raw)):
        assert "s3cr3t-pass" not in cleaned
        assert "mcp_readonly" not in cleaned
        assert "postgresql://[REDACTED_URI]" in cleaned
        assert cleaned.endswith("(timeout)")


def test_sanitize_payload_masks_nested_pii_without_mutating_input() -> None:
    payload = {
        "dealer_code": "SYN-064",
        "occupancy_pct": 97.5,
        "open_findings": 3,
        "reachable": True,
        "items": [
            {"note": f"VIN {VIN} placa {PLATE}"},
            [f"correo {EMAIL}", f"tel {PHONE}"],
            {EMAIL: "dato en la clave"},
            {"contact_phone": int(PHONE)},
        ],
    }
    original = copy.deepcopy(payload)

    cleaned = sanitize_payload(payload)
    serialized = json.dumps(cleaned)

    assert payload == original
    assert not any(value in serialized for value in PII_VALUES)
    assert cleaned["dealer_code"] == "SYN-064"
    assert cleaned["occupancy_pct"] == 97.5
    assert cleaned["open_findings"] == 3
    assert cleaned["reachable"] is True
    for token in ("[VIN_REDACTED]", "[PLATE_REDACTED]", "[EMAIL_REDACTED]", "[PHONE_REDACTED]"):
        assert token in serialized


def test_sanitize_payload_inspects_json_embedded_in_text() -> None:
    # Serializado, el salto de línea queda como "\n5512345678" y la máscara directa no lo ve.
    embedded = json.dumps([{"note": f"llamar\n{PHONE}", "vin": f"\n{VIN}"}], indent=2)

    cleaned = sanitize_payload([{"type": "text", "text": embedded}])
    rows = json.loads(cleaned[0]["text"])

    assert rows == [{"note": "llamar\n[PHONE_REDACTED]", "vin": "\n[VIN_REDACTED]"}]


def test_sanitize_payload_keeps_entries_whose_masked_keys_collide() -> None:
    cleaned = sanitize_payload({"uno@example.com": 1, "dos@example.com": 2})

    assert cleaned == {"[EMAIL_REDACTED]": 1, "[EMAIL_REDACTED]_2": 2}
