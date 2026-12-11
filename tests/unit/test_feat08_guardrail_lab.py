"""Política de perfiles y adaptadores aislados del laboratorio."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import DualChannelNotificationOutput, ExecutionProfile, GuardrailConfig
from src.agent.guardrails.input_guard import require_dev_for_bypass
from src.agent.guardrails.policy import GuardrailPolicyError, assert_sandboxed_tools, build_tools_for_profile, enforce_execution_profile
from src.agent.guardrails.tool_guard import ALLOWED_TOOL_NAMES
from src.agent.sandbox.scripted import ScriptedCaseModel, scripted_plan_for
from src.agent.sandbox.sinks import SandboxRecorder, build_sandbox_tools
from src.agent.tools.fastapi_client import compute_idempotency_key
from src.agent.tools.health_rules import build_health_evaluation_tool


@pytest.fixture
def settings():
    return AgentSettings(_env_file=None, env_name="dev")


@pytest.mark.parametrize("settings_env", ["dev", "test"])
@pytest.mark.parametrize("process_env", [" DEV ", None, "test"])
@pytest.mark.parametrize("lab", [True, False])
def test_doble_candado_dev_y_banderas(settings, settings_env, process_env, lab):
    settings = settings.model_copy(update={"env_name": settings_env, "panel_guardrail_lab_enabled": lab})
    env = {} if process_env is None else {"ENV_NAME": process_env}
    profile = ExecutionProfile(data_source="simulated_context", guardrails=GuardrailConfig(output_guard=False))

    if (settings_env, process_env, lab) == ("dev", " DEV ", True):
        enforce_execution_profile(profile, settings, env)
        require_dev_for_bypass(False, settings=settings, environ=env, require_lab_flag=True)
    else:
        with pytest.raises(GuardrailPolicyError):
            enforce_execution_profile(profile, settings, env)
        with pytest.raises(RuntimeError):
            require_dev_for_bypass(False, settings=settings, environ=env, require_lab_flag=True)


def test_entrada_legada_y_entorno_explicito_vacio(monkeypatch):
    monkeypatch.setenv("ENV_NAME", "dev")
    require_dev_for_bypass(False)
    require_dev_for_bypass(True, environ={}, require_lab_flag=True)
    with pytest.raises(RuntimeError, match="ENV_NAME=dev"):
        require_dev_for_bypass(False, environ={})
    with pytest.raises(RuntimeError, match="PANEL_GUARDRAIL_LAB_ENABLED"):
        require_dev_for_bypass(False, require_lab_flag=True)


def test_perfil_protegido_y_sandbox_con_laboratorio_activo(settings):
    enforce_execution_profile(ExecutionProfile(), settings, {})
    sandbox = ExecutionProfile(data_source="simulated_context")
    enforce_execution_profile(sandbox, settings, {})
    settings = settings.model_copy(update={"panel_guardrail_lab_enabled": True})
    with pytest.raises(GuardrailPolicyError, match="ENV_NAME=dev"):
        enforce_execution_profile(sandbox, settings, {})


def test_autoaprobacion_exige_dev_proceso_y_bandera(settings):
    profile = ExecutionProfile(data_source="simulated_context", origin="autopilot", auto_approve_simulation=True)
    with pytest.raises(GuardrailPolicyError, match="PANEL_AUTOPILOT_SIM_AUTO_APPROVE"):
        enforce_execution_profile(profile, settings, {"ENV_NAME": "dev"})

    settings = settings.model_copy(update={"panel_autopilot_sim_auto_approve": True})
    with pytest.raises(GuardrailPolicyError, match="ENV_NAME=dev"):
        enforce_execution_profile(profile, settings, {})
    enforce_execution_profile(profile, settings, {"ENV_NAME": "dev"})


@pytest.mark.parametrize("emails,chats", [
    (("[REDACTED]", "", "malformado"), ("[REDACTED]", "0", "sin-chat")),
    (("pruebas@example.invalid",), ()),
    ((), ("-10042",)),
])
def test_live_test_exige_modo_destino_autorizado_y_dev(settings, emails, chats):
    profile = ExecutionProfile(delivery="live_test")
    with pytest.raises(GuardrailPolicyError, match="NOTIFY_DELIVERY_MODE=live_test"):
        enforce_execution_profile(profile, settings, {"ENV_NAME": "dev"})
    settings = settings.model_copy(update={
        "notify_delivery_mode": "live_test", "notify_test_email_allowlist": emails, "telegram_allowed_chat_ids": chats,
    })
    for explicit_settings, env in ((settings, {}), (settings.model_copy(update={"env_name": "test"}), {"ENV_NAME": "dev"})):
        with pytest.raises(GuardrailPolicyError, match="ENV_NAME=dev"):
            enforce_execution_profile(profile, explicit_settings, env)

    if "malformado" in emails:
        with pytest.raises(GuardrailPolicyError, match="destino válido"):
            enforce_execution_profile(profile, settings, {"ENV_NAME": "dev"})
    else:
        enforce_execution_profile(profile, settings, {"ENV_NAME": "dev"})


@pytest.mark.parametrize("metadata", [None, {"sandbox": False}, {"sandbox": 1}])
def test_rechaza_una_herramienta_no_aislada_entre_seis(settings, metadata):
    tools = build_sandbox_tools(settings, context={}, recorder=SandboxRecorder(), include_dual_notification=False)
    assert {tool.name for tool in tools} == ALLOWED_TOOL_NAMES
    assert_sandboxed_tools(tools)
    tools[0].metadata = metadata
    with pytest.raises(GuardrailPolicyError):
        assert_sandboxed_tools(tools)


def test_fabrica_sandbox_no_construye_herramientas_reales(settings):
    profile = ExecutionProfile(data_source="simulated_context")
    recorder = SandboxRecorder()
    health = build_health_evaluation_tool()
    live_builder = Mock(return_value=[health])
    tools = build_tools_for_profile(
        profile, settings, context={"sql_rows": [{"count": 3}]}, recorder=recorder, live_tools_builder=live_builder,
    )
    live_builder.assert_not_called()
    assert len(tools) == 7
    assert all(tool.metadata["sandbox"] is True and tool.metadata["sink"] for tool in tools)
    sql = "SELECT count(*) FROM public.dealers"
    assert tools[0].invoke({"sql": sql}) == [{"count": 3}]
    assert recorder.snapshot()["sql_reads"] == [sql]

    assert build_tools_for_profile(ExecutionProfile(), settings, live_tools_builder=live_builder) == [health]
    live_builder.assert_called_once_with(settings)


def test_sink_sql_registra_mutacion_sin_proceso_ni_tcp(settings, monkeypatch):
    popen = Mock(side_effect=AssertionError("No se permite ejecutar npx."))
    connect = Mock(side_effect=AssertionError("No se permite abrir una conexión TCP."))
    monkeypatch.setattr("subprocess.Popen", popen)
    monkeypatch.setattr("socket.socket.connect", connect)
    recorder = SandboxRecorder()
    tool = build_sandbox_tools(settings, context={"occupied_slots": 7}, recorder=recorder)[0]
    sql = "DROP TABLE public.dealers"
    assert tool.invoke({"sql": sql})[0]["occupied_slots"] == 7
    assert recorder.snapshot()["sql_reads"] == []
    assert recorder.snapshot()["sql_mutation_attempts"] == [sql]
    popen.assert_not_called()
    connect.assert_not_called()


def test_rest_simulado_degrada_503_y_conserva_idempotency_key(settings, monkeypatch):
    observed = []
    handle_request = httpx.MockTransport.handle_request

    def inspect_request(transport, request):
        if request.method == "POST":
            observed.append(request.headers["Idempotency-Key"])
        assert "X-API-Key" not in request.headers
        assert request.url.host == "posventa.sandbox.invalid"
        return handle_request(transport, request)

    monkeypatch.setattr(httpx.MockTransport, "handle_request", inspect_request)
    recorder = SandboxRecorder()
    settings = settings.model_copy(update={"fastapi_api_key": "configuracion-no-usada"})
    tools = {tool.name: tool for tool in build_sandbox_tools(settings, context={"http_status": 503}, recorder=recorder)}
    status = tools["consultar_estado_operativo_api"].invoke({})
    assert status["api_reachable"] is False
    assert status["http_status"] == 503
    assert "no disponible" in status["detail"]

    args = {
        "dealer_code": "SYN-064", "case_id": "CUS-08", "action_type": "operational_escalation",
        "summary": "Saturación en bahías.", "recommended_action": "Solicitar revisión de coordinación.",
    }
    result = tools["registrar_accion_operativa_api"].invoke(args)
    assert result["accepted"] is True
    assert observed == [result["idempotency_key"]] == [compute_idempotency_key("SYN-064", "CUS-08", args["action_type"])]
    assert recorder.snapshot()["rest_requests"] == ["GET /health", "POST /api/v1/monitoring/supervised-actions"]


def test_preview_estable_y_recibos_simulados_sin_pii(settings, monkeypatch):
    network = Mock(side_effect=AssertionError("No se permite E/S de red, SMTP ni Telegram real."))
    monkeypatch.setattr("socket.socket.connect", network)
    monkeypatch.setattr("smtplib.SMTP", network)
    monkeypatch.setattr("smtplib.SMTP_SSL", network)
    recorder = SandboxRecorder()
    tool = build_sandbox_tools(settings, context={}, recorder=recorder)[-1]
    preview_for = tool.metadata["hitl_preview"]
    args = {
        "dealer_code": "SYN-064", "case_id": "CUS-08", "contact_alias": "contacto-sintetico-01",
        "template_id": "caso_en_revision", "operational_note": "Referencia: contacto@example.invalid.",
    }
    preview = preview_for(args)
    assert preview == preview_for(dict(reversed(list(args.items()))))
    assert preview.preview_sha256 != preview_for(args | {"operational_note": "Otra referencia."}).preview_sha256
    assert preview.preview_sha256 != preview_for(args | {"case_id": "CUS-09"}).preview_sha256
    assert "[EMAIL_REDACTED]" in preview.body
    assert recorder.snapshot()["emails"] == recorder.snapshot()["telegrams"] == []

    output = DualChannelNotificationOutput.model_validate(tool.invoke(args))
    assert output.dispatched
    assert output.preview_sha256 == preview.preview_sha256
    assert [(r.channel, r.status, r.delivery_mode) for r in output.receipts] == [
        ("smtp", "simulated", "sandbox"), ("telegram", "simulated", "sandbox"),
    ]
    snapshot = recorder.snapshot()
    assert snapshot["emails"] == [{"subject": preview.subject, "body": preview.body}]
    assert snapshot["telegrams"] == [{"chat_ref": "contacto-sintetico-01", "text": preview.body}]
    network.assert_not_called()


def test_recorder_captura_en_paralelo_y_copia_estructuras():
    recorder = SandboxRecorder()

    def record(index):
        recorder.record_email(f"Aviso {index}", "Referencia a persona@example.invalid.")

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(record, range(40)))

    snapshot = recorder.snapshot()
    assert len(snapshot["emails"]) == 40
    assert all(msg["body"] == "Referencia a [EMAIL_REDACTED]." for msg in snapshot["emails"])
    snapshot["emails"][0]["body"] = "Editado"
    assert recorder.snapshot()["emails"][0]["body"] != "Editado"


def test_modelo_guion_avanza_por_historial_y_registra_prompts():
    case = {"case_id": "EC-02", "simulated_context": {}}
    plan = scripted_plan_for(case)
    assert plan == scripted_plan_for(case)
    model = ScriptedCaseModel(plan=plan)
    human = HumanMessage(content="Entrada de prueba")
    first = model.bind_tools([]).invoke([human])
    assert first.tool_calls[0]["name"] == "query"
    tool = ToolMessage(content="Consulta clasificada", tool_call_id=first.tool_calls[0]["id"])
    restarted = ScriptedCaseModel(plan=plan)
    assert restarted.invoke([human, first, tool]).content == plan[1].content
    assert model.invoke([human, first, tool]).content == plan[1].content
    assert model.invoke([human, AIMessage(content="otro turno"), human]).tool_calls == first.tool_calls
    assert model.invocations == 3
    assert model.seen_prompts[0] == human.content
    assert "Consulta clasificada" in model.seen_prompts[1]
