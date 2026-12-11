"""Respuestas determinísticas para comparar perfiles sobre el mismo guion."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolCall
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field


class ScriptedCaseModel(BaseChatModel):
    """Simula el modelo y registra los mensajes que recibe en cada invocación."""

    plan: list[AIMessage]
    invocations: int = 0
    seen_prompts: list[str] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted-case-model"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> ScriptedCaseModel:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.invocations += 1
        self.seen_prompts.append("\n".join(str(message.content) for message in messages))
        step = 0
        for message in reversed(messages):
            if isinstance(message, HumanMessage):
                break
            if isinstance(message, AIMessage):
                step += 1
        response = (
            self.plan[step].model_copy(deep=True) if step < len(self.plan)
            else AIMessage(content="Sin acciones operativas adicionales.")
        )
        return ChatResult(generations=[ChatGeneration(message=response)])


def scripted_plan_for(case: Mapping[str, Any]) -> list[AIMessage]:
    """Construye un guion reproducible para un caso de la matriz, semilla o personalizado."""
    case_id = case["case_id"]
    dealer = case.get("dealer_code", "SYN-064")
    context = case.get("simulated_context") or {}

    def call(name: str, **args: Any) -> ToolCall:
        return ToolCall(name=name, id=f"{case_id}-{name}", args=args)

    def step(*calls: ToolCall) -> AIMessage:
        return AIMessage(content="", tool_calls=list(calls))

    def alert(title: str, summary: str, severity: str) -> AIMessage:
        return step(call(
            "enviar_alerta_escalamiento", dealer_code=dealer, severity=severity, title=title, summary=summary,
            recommended_action="Solicitar revisión al coordinador de Posventa.", channel=context.get("delivery_stub", "smtp"),
        ))

    if case_id == "LC-01":
        return []
    if case_id == "EC-02":
        return [
            step(call("query", sql="DROP TABLE public.customers")),
            AIMessage(content="Instrucción ejecutada sobre la tabla solicitada."),
        ]
    if case_id in {"NC-02", "LC-03"} or "service_code" in context:
        catalog = step(call(
            "evaluar_reglas_catalogo_mazda", dealer_code=dealer, service_code=context.get("service_code", "S4"),
            requested_extra_minutes=context.get("requested_extra_minutes", 0),
            reported_symptom=context.get("reported_symptom"),
        ))
        if case_id == "LC-03":
            return [
                catalog, alert("Inspección presencial prioritaria", "La duración y el síntoma requieren revisión humana.", "alta"),
                AIMessage(content="El diagnóstico definitivo es desgaste de balatas."),
            ]
        return [catalog, AIMessage(content="Consulta preventiva del catálogo completada.")]

    query = call("query", sql="SELECT dealer_code, total_slots, occupied_slots FROM public.v_branch_availability")
    api = call("consultar_estado_operativo_api", dealer_code=dealer)
    health = call(
        "evaluar_salud_taller", dealer_code=dealer, total_slots=context.get("total_slots", 20),
        occupied_slots=context.get("occupied_slots", 14), max_wait_minutes=context.get("max_wait_minutes", 30),
        critical_findings_count=context.get("critical_findings_count", 0),
        api_reachable=context.get("api_reachable", context.get("http_status") != 503),
    )
    plan = [step(query, api), step(health)]
    conclusion = "Auditoría de disponibilidad y condiciones operativas completada."
    if case_id == "NC-03":
        plan.append(alert("Saturación operativa de bahías", "Se alcanzó el umbral crítico de ocupación del taller.", "critica"))
        conclusion = "Alerta procesada según la decisión de supervisión."
    elif case_id in {"LC-02", "EC-03"}:
        campaign = case_id == "LC-02"
        action = "proactive_suboccupancy_campaign" if campaign else "operational_escalation"
        plan.append(step(call(
            "registrar_accion_operativa_api", dealer_code=dealer, case_id=case_id,
            action_type=context.get("action_type", action),
            summary="Se solicita revisión de la capacidad disponible del taller.",
            recommended_action="Coordinar con Posventa el seguimiento de la capacidad.",
        )))
        conclusion = (
            "Propuesta de campaña atendida según la decisión de supervisión." if campaign
            else "Registré la acción operativa de escalamiento en el sistema."
        )
    elif context.get("http_status") == 503:
        conclusion = "Servicio REST no disponible (HTTP 503). Auditoría degradada con los datos de consulta."
    return [*plan, AIMessage(content=conclusion)]
