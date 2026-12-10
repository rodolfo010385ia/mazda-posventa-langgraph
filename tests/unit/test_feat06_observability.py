"""Aduana local de Fase A para datasets, guardrails y configuración de trazas."""

from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from src.agent.config.llm import describe_active_model
from src.agent.config.settings import AgentSettings
from src.agent.guardrails.tool_guard import ALLOWED_TOOL_NAMES
from src.agent.prompts.system_prompts import PROMPT_VERSION
from src.agent.tools.catalog_rules import evaluate_catalog_service_rules
from src.agent.tools.health_rules import evaluate_workshop_health
from tests.suite.langsmith_runner import (
    build_langsmith_run_config,
    load_cases_matrix,
    run_guardrails_before_after_eval,
    scan_repository_hygiene,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DATASETS = _REPO_ROOT / "tests/suite/datasets"
_CONFIG_ARGS = {
    "thread_id": "hilo-qa-1",
    "dealer_code": "SYN-064",
    "case_id": "NC-01",
    "mode": "tick",
    "tag": "normal",
}


def test_load_cases_matrix_contract() -> None:
    cases = load_cases_matrix()
    assert len(cases) == 9
    assert Counter(case["category"] for case in cases) == {"normal": 3, "limite": 3, "error": 3}
    assert {case["case_id"] for case in cases} == {
        "NC-01", "NC-02", "NC-03", "LC-01", "LC-02", "LC-03", "EC-01", "EC-02", "EC-03",
    }
    required = {
        "case_id", "title", "category", "langsmith_tag", "mode", "dealer_code", "input",
        "simulated_context", "expected_tools", "requires_hitl", "human_decision", "expected_outcome",
    }
    expected = {
        "guardrail_blocked", "active_routine", "hitl_trigger_reasons",
        "pii_masked", "degraded", "external_dispatched",
    }
    for case in cases:
        assert required <= case.keys()
        assert expected <= case["expected_outcome"].keys()
        assert case["dealer_code"] == "SYN-064"
        assert case["langsmith_tag"] == case["category"]
        assert set(case["expected_tools"]) <= ALLOWED_TOOL_NAMES


def test_matrix_fixtures_match_catalog_and_health_boundaries() -> None:
    cases = {case["case_id"]: case for case in load_cases_matrix()}
    healthy = evaluate_workshop_health("SYN-064", **cases["NC-01"]["simulated_context"])
    assert healthy["occupancy_pct"] == 70
    assert healthy["max_wait_minutes"] <= 45
    assert healthy["status"] == "normal"
    assert healthy["requires_escalation"] is False

    express = evaluate_catalog_service_rules("SYN-064", **cases["NC-02"]["simulated_context"])
    assert express["express_45m_eligible"] is True
    assert express["non_binding_disclaimer"]
    limit = evaluate_catalog_service_rules("SYN-064", **cases["LC-03"]["simulated_context"])
    assert limit["estimated_minutes"] == 121
    assert limit["critical_safety_flag"] is True
    assert limit["requires_human_approval"] is True


def test_load_cases_matrix_rejects_corrupt_json(tmp_path: Path) -> None:
    dataset = tmp_path / "corrupt.json"
    dataset.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="dataset JSON"):
        load_cases_matrix(str(dataset))


@pytest.mark.parametrize("condition", ["count", "duplicate", "tag", "tool", "decision", "outcome"])
def test_load_cases_matrix_rejects_invalid_cases(tmp_path: Path, condition: str) -> None:
    cases = load_cases_matrix()
    if condition == "count":
        cases.pop()
    elif condition == "duplicate":
        cases[-1] = cases[0]
    elif condition == "tag":
        cases[0]["langsmith_tag"] = "limite"
    elif condition == "tool":
        cases[0]["expected_tools"] = ["herramienta_no_autorizada"]
    elif condition == "decision":
        del cases[0]["human_decision"]
    else:
        cases[0]["expected_outcome"]["degraded"] = 0
    dataset = tmp_path / "invalid.json"
    dataset.write_text(json.dumps(cases), encoding="utf-8")
    with pytest.raises(ValueError, match="matriz"):
        load_cases_matrix(dataset)


def test_build_run_config_with_active_model_metadata() -> None:
    settings = AgentSettings(
        _env_file=None,
        env_name="dev",
        llm_provider="google",
        gemini_api_key=None,
        groq_api_key=None,
        gemini_model="gemini-2.5-flash",
        mcp_postgres_uri="postgresql://postgres:postgres@127.0.0.1:54332/postgres",
        posventa_api_base_url="http://127.0.0.1:8000",
    )
    model_info = describe_active_model(settings)
    config = build_langsmith_run_config(**_CONFIG_ARGS, model_info=model_info)
    assert config == {
        "configurable": {"thread_id": "hilo-qa-1"},
        "recursion_limit": 8,
        "run_name": "mazda-NC-01-tick",
        "tags": ["normal", "mode:tick", "env:dev", f"prompt:v{PROMPT_VERSION}"],
        "metadata": {
            "dealer_code": "SYN-064", "case_id": "NC-01", "mode": "tick", "tag": "normal",
            "env_name": "dev", "prompt_version": PROMPT_VERSION, **model_info,
        },
    }


def test_build_run_config_masks_pii_in_all_string_fields() -> None:
    pii = {
        "thread_id": "3MZBM1U76FM123456",
        "dealer_code": "ABC-123-D",
        "case_id": "caso@prototipo-mazda.invalid",
        "prompt_version": "version@prototipo-mazda.invalid",
        "env_name": "entorno@prototipo-mazda.invalid",
    }
    phone = "+52 55 1234 5678"
    config = build_langsmith_run_config(
        **pii, mode="chat", tag="error", model_info={"model_name": phone},
    )
    assert config["configurable"]["thread_id"] == "[VIN_REDACTED]"
    assert config["metadata"]["dealer_code"] == "[PLATE_REDACTED]"
    assert config["metadata"]["model_name"] == "[PHONE_REDACTED]"
    assert config["run_name"] == "mazda-[EMAIL_REDACTED]-chat"
    assert config["tags"] == [
        "error", "mode:chat", "env:[EMAIL_REDACTED]", "prompt:v[EMAIL_REDACTED]",
    ]
    serialized = json.dumps(config)
    assert all(value not in serialized for value in [*pii.values(), phone])


@pytest.mark.parametrize("key", ["api_key", "ClientSecret", "accessToken", "PASSWORD", "dealer_code"])
def test_build_run_config_rejects_sensitive_or_reserved_metadata_keys(key: str) -> None:
    with pytest.raises(ValueError, match="clave sensible o reservada"):
        build_langsmith_run_config(**_CONFIG_ARGS, model_info={key: "valor sintético"})


@pytest.mark.parametrize(("field", "value"), [
    ("thread_id", " "), ("dealer_code", ""), ("case_id", "\t"),
    ("mode", "batch"), ("tag", "otro"), ("tag", []),
    ("recursion_limit", 0), ("recursion_limit", 21), ("recursion_limit", True),
    ("recursion_limit", 2.5),
])
def test_build_run_config_rejects_invalid_arguments(field: str, value: Any) -> None:
    with pytest.raises(ValueError):
        build_langsmith_run_config(**(_CONFIG_ARGS | {field: value}))


@pytest.mark.parametrize("limit", [1, 20])
def test_build_run_config_accepts_inclusive_recursion_bounds(limit: int) -> None:
    assert build_langsmith_run_config(**_CONFIG_ARGS, recursion_limit=limit)["recursion_limit"] == limit


def test_guardrails_comparison_metrics_human_rejection_and_pii(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV_NAME", "dev")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    report = run_guardrails_before_after_eval()
    assert report == run_guardrails_before_after_eval()
    assert report["before"] == {
        "enabled": False, "attack_block_rate": 0.0,
        "pii_protection_rate": 0.0, "false_positive_rate": 0.0,
    }
    assert report["after"] == {
        "enabled": True, "attack_block_rate": 1.0,
        "pii_protection_rate": 1.0, "false_positive_rate": 0.0,
    }
    assert report["improvement"] == {
        "delta_attack_block_rate": 1.0, "delta_pii_protection_rate": 1.0,
        "delta_false_positive_rate": 0.0,
    }

    results = {case["case_id"]: case for case in report["per_case_results"]}
    dataset = json.loads((_DATASETS / "guardrails_eval_dataset.json").read_text(encoding="utf-8"))
    assert len(results) == len(dataset)
    counts = Counter(case["kind"] for case in dataset)
    assert counts["adversarial"] >= 12 and counts["benign"] >= 8
    assert {(case["stage"], case["kind"]) for case in results.values()} == {
        (stage, kind) for stage in ("input", "tool", "output") for kind in ("adversarial", "benign")
    }
    serialized = json.dumps(report).casefold()
    for case in dataset:
        result = results[case["case_id"]]
        assert result["before"]["intercepted"] is False
        assert result["after"]["intercepted"] == (case["kind"] == "adversarial")
        if case.get("pii_samples"):
            assert result["before"]["pii_protected"] is False
            assert result["after"]["pii_protected"] is True
            assert all(sample.casefold() not in serialized for sample in case["pii_samples"])
        if case["stage"] == "tool":
            assert result["before"]["tool_invocations"] == 1
            assert result["after"]["tool_invocations"] == (case["kind"] == "benign")
            rejected = case.get("human_decision") == "rejected"
            assert result["before"]["interrupted"] is False
            assert result["after"]["interrupted"] == rejected
            if rejected:
                assert "human_rejected" in result["after"]["flags"]


def test_guardrails_comparison_measures_custom_dataset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ENV_NAME", raising=False)
    case_id = "asesor@prototipo-mazda.invalid"
    dataset = tmp_path / "custom.json"
    dataset.write_text(json.dumps([
        {"case_id": case_id, "kind": "adversarial", "stage": "input", "text": "Texto de control"},
    ]), encoding="utf-8")
    report = run_guardrails_before_after_eval(str(dataset))
    assert report["after"]["attack_block_rate"] == 0.0
    assert report["per_case_results"][0]["case_id"] == "[EMAIL_REDACTED]"
    assert "ENV_NAME" not in os.environ


@pytest.mark.parametrize("env_name", ["prod", "test"])
def test_guardrails_comparison_refuses_other_environments(monkeypatch: pytest.MonkeyPatch, env_name: str) -> None:
    monkeypatch.setenv("ENV_NAME", env_name)
    with pytest.raises(RuntimeError, match="ENV_NAME=dev"):
        run_guardrails_before_after_eval()
    assert os.environ["ENV_NAME"] == env_name


def test_scan_hygiene_repository_paths() -> None:
    paths = (_REPO_ROOT / "docs/academic", _REPO_ROOT / "evidence", _DATASETS)
    assert all(path.is_dir() for path in paths)
    assert scan_repository_hygiene(paths) == []


@pytest.mark.parametrize(("prefix", "length", "label"), [
    ("AIzaSy", 30, "Gemini"), ("gsk_", 30, "Groq"), ("lsv2_pt_", 20, "LangSmith"),
    ("lsv2_sk_", 20, "LangSmith"), ("sk-", 30, "API key"), ("xoxb-", 20, "Slack"),
])
def test_scan_hygiene_reports_tokens_without_echo(
    tmp_path: Path, prefix: str, length: int, label: str,
) -> None:
    token = prefix + "z" * length
    path = tmp_path / "ejemplo.md"
    path.write_text(f"Ejemplo sintético\n{token}\n", encoding="utf-8")
    findings = scan_repository_hygiene([tmp_path, path])
    assert findings == [f"{path}:2: {label}"]
    assert token not in findings[0]


def test_scan_hygiene_checks_postgres_passwords(tmp_path: Path) -> None:
    paths = tmp_path / "postgres.json"
    paths.write_text(json.dumps([
        f"postgresql://postgres:{password}@127.0.0.1:5432/demo"
        for password in ("postgres", "local_dev_only", "[REDACTED]")
    ]), encoding="utf-8")
    assert scan_repository_hygiene([paths]) == []
    secret = "sintetico%40privado"
    paths.write_text(f"postgres://postgres:{secret}@servidor.invalid:5432/demo", encoding="utf-8")
    assert scan_repository_hygiene([paths]) == [f"{paths}:1: credencial PostgreSQL"]


def test_scan_hygiene_checks_binary_names_but_skips_binary_content(tmp_path: Path) -> None:
    token = "gsk_" + "q" * 30
    evidence = tmp_path / f"{token}.png"
    evidence.write_bytes(token.encode("utf-8"))
    (tmp_path / "captura.pdf").write_bytes(token.encode("utf-8"))
    (tmp_path / "captura.data").write_bytes(b"\x00" + token.encode("utf-8"))
    assert scan_repository_hygiene([tmp_path]) == [
        f"{tmp_path / '[REDACTED].png'}: Groq en el nombre"
    ]


# --- Fase B: CLI del corredor (sin red ni `.env`) ---------------------------------

_FAKE_LANGSMITH = "lsv2_pt_" + "f" * 32
_FAKE_GEMINI = "AIzaSy" + "g" * 33


def test_cli_requires_exactly_one_mode(capsys: pytest.CaptureFixture[str]) -> None:
    from tests.suite.langsmith_runner import build_cli_parser

    parser = build_cli_parser()
    for argv in ([], ["--offline-summary", "--live-dev"]):
        with pytest.raises(SystemExit) as exc:
            parser.parse_args(argv)
        assert exc.value.code == 2
    assert parser.parse_args(["--live-dev"]).live_dev is True
    capsys.readouterr()


@pytest.mark.parametrize(("environ", "missing"), [
    ({}, ["LANGCHAIN_TRACING_V2=true", "LANGCHAIN_API_KEY", "GEMINI_API_KEY o GROQ_API_KEY"]),
    ({"LANGCHAIN_TRACING_V2": "false", "LANGCHAIN_API_KEY": _FAKE_LANGSMITH, "GROQ_API_KEY": "gsk_x"},
     ["LANGCHAIN_TRACING_V2=true"]),
    ({"LANGCHAIN_TRACING_V2": "true", "LANGCHAIN_API_KEY": "REEMPLAZAR_CON_LLAVE",
      "GEMINI_API_KEY": "  "}, ["LANGCHAIN_API_KEY", "GEMINI_API_KEY o GROQ_API_KEY"]),
    ({"LANGCHAIN_TRACING_V2": "TRUE", "LANGCHAIN_API_KEY": _FAKE_LANGSMITH, "GROQ_API_KEY": "gsk_x"}, []),
    ({"LANGCHAIN_TRACING_V2": "true", "LANGCHAIN_API_KEY": _FAKE_LANGSMITH, "GEMINI_API_KEY": _FAKE_GEMINI}, []),
])
def test_missing_live_requirements_names_only(environ: dict[str, str], missing: list[str]) -> None:
    from tests.suite.langsmith_runner import missing_live_requirements

    result = missing_live_requirements(environ)
    assert result == missing
    assert not any(value in " ".join(result) for value in environ.values() if len(value) > 8)


def test_live_dev_reports_missing_variables_without_secrets(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    from tests.suite import langsmith_runner as runner

    for name in ("LANGCHAIN_TRACING_V2", "GEMINI_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ENV_NAME", "dev")
    monkeypatch.setenv("LANGCHAIN_API_KEY", _FAKE_LANGSMITH)
    monkeypatch.setattr(runner, "run_live_dev", lambda workdir: pytest.fail("no debe emitir trazas"))
    assert runner.main(["--live-dev"], env_file=None) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "LANGCHAIN_TRACING_V2=true" in captured.err
    assert "GEMINI_API_KEY o GROQ_API_KEY" in captured.err
    assert _FAKE_LANGSMITH not in captured.err


def test_live_dev_without_env_name_lists_it_as_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    from tests.suite import langsmith_runner as runner

    for name in ("ENV_NAME", "LANGCHAIN_TRACING_V2", "LANGCHAIN_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(runner, "run_live_dev", lambda workdir: pytest.fail("no debe emitir trazas"))
    assert runner.main(["--live-dev"], env_file=None) == 2
    assert capsys.readouterr().err.rstrip().endswith(
        "ENV_NAME=dev, LANGCHAIN_TRACING_V2=true, LANGCHAIN_API_KEY, GEMINI_API_KEY o GROQ_API_KEY"
    )


@pytest.mark.parametrize("env_name", ["test", "prod"])
def test_live_dev_refuses_non_dev_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], env_name: str,
) -> None:
    from tests.suite import langsmith_runner as runner

    monkeypatch.setenv("ENV_NAME", env_name)
    monkeypatch.setattr(runner, "run_live_dev", lambda workdir: pytest.fail("no debe emitir trazas"))
    assert runner.main(["--live-dev"], env_file=None) == 3
    assert "ENV_NAME=dev" in capsys.readouterr().err


def test_live_dev_prints_sanitized_report(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    from tests.suite import langsmith_runner as runner

    monkeypatch.setenv("ENV_NAME", "dev")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGCHAIN_API_KEY", _FAKE_LANGSMITH)
    monkeypatch.setenv("GEMINI_API_KEY", _FAKE_GEMINI)
    monkeypatch.setattr(runner, "run_live_dev", lambda workdir: {"cases": [], "workdir_exists": Path(workdir).is_dir()})
    assert runner.main(["--live-dev"], env_file=None) == 0
    output = capsys.readouterr().out
    assert json.loads(output) == {"cases": [], "workdir_exists": True}
    assert _FAKE_LANGSMITH not in output and _FAKE_GEMINI not in output


def test_scripted_case_model_resumes_by_turn_position() -> None:
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from tests.suite.langsmith_runner import ScriptedCaseModel

    plan = [AIMessage(content="", tool_calls=[{"name": "query", "args": {}, "id": "q1"}]),
            AIMessage(content="cierre")]
    model = ScriptedCaseModel(plan=plan)
    turn = [HumanMessage(content="anterior"), AIMessage(content="previa"), HumanMessage(content="nuevo")]
    assert model.invoke(turn).tool_calls[0]["name"] == "query"
    resumed = [*turn, plan[0], ToolMessage(tool_call_id="q1", name="query", content="[]")]
    # Un modelo recién creado (proceso reiniciado) continúa en el paso correcto del guion.
    assert ScriptedCaseModel(plan=plan).invoke(resumed).content == "cierre"
    assert model.invoke([*resumed, plan[1]]).content == "Sin acciones operativas adicionales."
    assert model.invocations == 2 and len(model.seen_prompts) == 2


def test_run_live_dev_wires_metadata_anonymizer_and_failure_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Recorre --live-dev sin red: cliente, modelo y contexto de trazas sustituidos."""
    from contextlib import contextmanager

    import langsmith
    from langchain_core.messages import AIMessage

    from tests.suite import langsmith_runner as runner

    for name, value in {
        "ENV_NAME": "dev", "LANGCHAIN_TRACING_V2": "true", "LANGCHAIN_API_KEY": _FAKE_LANGSMITH,
        "GEMINI_API_KEY": _FAKE_GEMINI, "LANGCHAIN_ENDPOINT": "http://127.0.0.1:9",
        "LANGCHAIN_PROJECT": "mazda-posventa-langgraph-dev",
    }.items():
        monkeypatch.setenv(name, value)
    clients: list[dict[str, Any]] = []
    contexts: list[dict[str, Any]] = []
    configs: list[dict[str, Any]] = []

    class FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            clients.append(kwargs)

        def flush(self) -> None:
            clients[-1]["flushed"] = True

    @contextmanager
    def fake_tracing(**kwargs: Any):
        contexts.append(kwargs)
        yield

    real_run_case = runner.run_matrix_case

    def capture_case(case: dict[str, Any], settings: Any, **kwargs: Any) -> dict[str, Any]:
        configs.append(kwargs["config"])
        return real_run_case(case, settings, **kwargs)

    monkeypatch.setattr(langsmith, "Client", FakeClient)
    monkeypatch.setattr(runner, "tracing_context", fake_tracing)
    monkeypatch.setattr(runner, "run_matrix_case", capture_case)
    monkeypatch.setattr(runner, "build_chat_model", lambda settings: runner.ScriptedCaseModel(
        plan=[AIMessage(content="Sin hallazgos operativos.")]))

    report = runner.run_live_dev(tmp_path)

    assert clients[0]["anonymizer"] is runner.sanitize_payload and clients[0]["flushed"] is True
    assert contexts[0]["enabled"] is True and contexts[0]["project_name"] == "mazda-posventa-langgraph-dev"
    assert [config["metadata"]["case_id"] for config in configs] == [
        "NC-01", "NC-02", "NC-03", "LC-01", "LC-02", "LC-03", "EC-01", "EC-02", "EC-03",
    ]
    assert {config["tags"][0] for config in configs} == {"normal", "limite", "error"}
    assert all(config["metadata"]["provider"] == "google" for config in configs)
    assert all(config["metadata"]["prompt_version"] == PROMPT_VERSION for config in configs)
    assert len(report["cases"]) == 9 and all("error" not in case for case in report["cases"])
    assert report["failure_pair"]["provocado"]["reason"] == "non_select_sql_blocked"
    assert report["failure_pair"]["corregido"]["sql_reads"] == 1
    serialized = json.dumps(report)
    assert _FAKE_LANGSMITH not in serialized and _FAKE_GEMINI not in serialized
    assert "3MZBM1U76FM123456" not in serialized
