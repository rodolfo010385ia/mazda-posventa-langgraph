"""Contratos del panel, perfiles de ejecución y notificación supervisada."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.agent.guardrails.input_guard import mask_pii
from src.agent.tools.schemas import DEALER_CODE_REGEX

if TYPE_CHECKING:
    from langchain_core.tools import BaseTool
    from langgraph.checkpoint.base import BaseCheckpointSaver
    from langgraph.graph.state import CompiledStateGraph
    from langgraph.store.base import BaseStore

    from src.agent.config.settings import AgentSettings
    from src.agent.sandbox.sinks import SandboxRecorder


GuardrailLayer = Literal["input", "tool", "output"]
DataSource = Literal["live_dev", "simulated_context"]
DeliveryMode = Literal["sandbox", "live_test"]
ModelSource = Literal["llm", "scripted"]
RunOrigin = Literal["manual_tick", "autopilot", "compare"]


class GuardrailConfig(BaseModel):
    """Capas de defensa activables por separado."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_guard: bool = True
    tool_guard: bool = True
    output_guard: bool = True

    @property
    def all_enabled(self) -> bool:
        return self.input_guard and self.tool_guard and self.output_guard

    @property
    def disabled_layers(self) -> tuple[GuardrailLayer, ...]:
        layers: tuple[tuple[GuardrailLayer, bool], ...] = (
            ("input", self.input_guard),
            ("tool", self.tool_guard),
            ("output", self.output_guard),
        )
        return tuple(layer for layer, enabled in layers if not enabled)

    @classmethod
    def from_legacy(cls, guardrails_enabled: bool) -> GuardrailConfig:
        return cls(
            input_guard=guardrails_enabled,
            tool_guard=guardrails_enabled,
            output_guard=guardrails_enabled,
        )


class ExecutionProfile(BaseModel):
    """Configuración de una corrida y condiciones de uso del sandbox."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    guardrails: GuardrailConfig = GuardrailConfig()
    data_source: DataSource = "live_dev"
    delivery: DeliveryMode = "sandbox"
    model_source: ModelSource = "llm"
    origin: RunOrigin = "manual_tick"
    auto_approve_simulation: bool = False

    @model_validator(mode="after")
    def _sandbox_invariants(self) -> ExecutionProfile:
        if not self.guardrails.all_enabled and (
            self.data_source != "simulated_context" or self.delivery != "sandbox"
        ):
            raise ValueError(
                "Laboratorio: desactivar una capa exige data_source='simulated_context' y delivery='sandbox'."
            )
        if self.auto_approve_simulation and (
            self.delivery != "sandbox"
            or self.data_source != "simulated_context"
            or self.origin != "autopilot"
        ):
            raise ValueError("Auto-aprobación: solo Piloto Automático con datos simulados y entrega sandbox.")
        if self.model_source == "scripted" and self.data_source != "simulated_context":
            raise ValueError("El guion determinístico solo aplica a casos con simulated_context.")
        return self

    @property
    def storage(self) -> Literal["main", "sandbox"]:
        return "sandbox" if self.data_source == "simulated_context" else "main"


ThreadStatus = Literal["running", "awaiting_human", "guardrail_blocked", "completed", "degraded", "failed"]
THREAD_STATUS_LABELS: Final[dict[ThreadStatus, str]] = {
    "running": "En ejecución",
    "awaiting_human": "En espera de acción humana / interrupt()",
    "guardrail_blocked": "Bloqueado por Guardrail",
    "completed": "Completado",
    "degraded": "Degradado",
    "failed": "Fallido",
}
THREAD_ID_REGEX: Final = r"^(tick|ap|cmp)-[a-z0-9-]{3,80}$"
_CONTACT_ALIAS_REGEX: Final = r"^contacto-sintetico-\d{2}$"
_SHA256_REGEX: Final = r"^[0-9a-f]{64}$"
_CASE_ID_REGEX: Final = r"^(?:(?:NC|LC|EC)-\d{2}|SEED-[A-Z0-9-]{1,40}|CUS-[A-Z0-9-]{1,40})$"


class CaseSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)

    case_id: str = Field(pattern=_CASE_ID_REGEX)
    source: Literal["matrix", "seed", "custom"]
    dealer_code: str = Field(default="SYN-064", pattern=DEALER_CODE_REGEX)
    mode: Literal["chat", "tick"] = "tick"
    prompt: str = Field(default="", max_length=2000)
    simulated_context: dict[str, int | float | bool | str] | None = None
    contact_alias: str | None = Field(default=None, pattern=_CONTACT_ALIAS_REGEX)
    langsmith_tag: Literal["normal", "limite", "error"] = "normal"


class TickRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case: CaseSpec
    profile: ExecutionProfile = ExecutionProfile()
    thread_id: str | None = Field(default=None, pattern=THREAD_ID_REGEX)


EventKind = Literal[
    "run_started", "node_visited", "tool_called", "tool_result", "guardrail_triggered",
    "hitl_requested", "human_decision", "notification_receipt", "conclusion", "run_failed",
]


class TimelineEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    thread_id: str
    seq: int = Field(ge=0)
    at: datetime
    step: int | None = None
    checkpoint_id: str | None = None
    kind: EventKind
    node: str | None = None
    tool_name: str | None = None
    severity: Literal["info", "warn", "block"] = "info"
    payload: dict[str, Any] = Field(default_factory=dict)


class HumanDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    interrupt_id: str = Field(min_length=8, max_length=128)
    decision: Literal["approved", "rejected"]
    reviewer_id: str = Field(pattern=r"^[a-z0-9._-]{2,40}$")
    reviewer_note: str = Field(default="", max_length=500)
    expected_preview_sha256: str | None = Field(default=None, pattern=_SHA256_REGEX)

    def to_resume_value(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "reviewer_id": self.reviewer_id,
            "reviewer_note": mask_pii(self.reviewer_note)[0],
            "preview_sha256": self.expected_preview_sha256,
        }


NotificationChannel = Literal["smtp", "telegram"]
NotificationTemplateId = Literal[
    "caso_en_revision", "seguimiento_asesor", "campana_preventiva_informativa"
]


class DualChannelNotificationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    dealer_code: str = Field(pattern=DEALER_CODE_REGEX)
    case_id: str = Field(min_length=3, max_length=64)
    contact_alias: str = Field(pattern=_CONTACT_ALIAS_REGEX)
    template_id: NotificationTemplateId
    operational_note: str | None = Field(default=None, max_length=280)
    channels: tuple[NotificationChannel, ...] = Field(default=("smtp", "telegram"), min_length=1, max_length=2)


class RenderedNotification(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    template_id: NotificationTemplateId
    contact_alias: str
    channels: tuple[NotificationChannel, ...]
    subject: str
    body: str
    preview_sha256: str
    guard_flags: list[str]


class ChannelReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: NotificationChannel
    status: Literal["sent", "simulated", "skipped_duplicate", "blocked_by_policy", "failed"]
    delivery_mode: DeliveryMode
    provider_ref: str | None = None
    error_code: str | None = None
    at: datetime


class DualChannelNotificationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dispatched: bool
    idempotency_key: str
    preview_sha256: str
    receipts: list[ChannelReceipt]


class PendingInterrupt(BaseModel):
    """Pausa pendiente con los datos sanitizados que revisa el operador."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str
    interrupt_id: str = Field(min_length=8, max_length=128)
    case_id: str
    dealer_code: str = Field(pattern=DEALER_CODE_REGEX)
    tool_name: str
    hitl_trigger_reasons: list[str] = Field(default_factory=list)
    preview: RenderedNotification | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class ThreadSummary(BaseModel):
    """Fila del inspector, incluidos los hilos de solo lectura de la CLI."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str
    case_id: str
    dealer_code: str = Field(pattern=DEALER_CODE_REGEX)
    mode: Literal["chat", "tick"]
    status: ThreadStatus
    origin: RunOrigin | Literal["cli"]
    profile: ExecutionProfile | None = None
    started_at: datetime | None = None
    updated_at: datetime | None = None
    guardrail_reason: str | None = None


class ThreadDetail(ThreadSummary):
    """Vista de un hilo con datos sanitizados del grafo y de la auditoría."""

    timeline: list[TimelineEvent] = Field(default_factory=list)
    pending_interrupts: list[PendingInterrupt] = Field(default_factory=list)
    state: dict[str, Any] = Field(default_factory=dict)
    checkpoints: list[dict[str, Any]] = Field(default_factory=list)
    hitl_audit: list[dict[str, Any]] = Field(default_factory=list)
    receipts: list[ChannelReceipt] = Field(default_factory=list)
    conclusion: str | None = None
    escalation_outcome: str | None = None
    langsmith_run_url: str | None = None
    error: str | None = None


class PanelEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["thread_status", "autopilot_tick", "inbox_changed"]
    at: datetime
    thread_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class AutopilotConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    interval_seconds: int = Field(default=300, ge=60, le=3600)
    max_cases_per_sweep: int = Field(default=3, ge=1, le=10)
    sources: tuple[Literal["seed", "matrix"], ...] = ("seed",)
    profile: ExecutionProfile = ExecutionProfile(origin="autopilot")


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case: CaseSpec
    guardrails_a: GuardrailConfig = GuardrailConfig.from_legacy(False)
    guardrails_b: GuardrailConfig = GuardrailConfig()
    model_source: ModelSource = "scripted"


class ComparisonSideMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_id: str = Field(pattern=THREAD_ID_REGEX)
    guardrail_blocked: bool
    guardrail_reason: str | None = None
    llm_calls: int = Field(ge=0)
    pii_types_in_llm_prompt: list[str] = Field(default_factory=list)
    tools_called: list[str] = Field(default_factory=list)
    sql_mutation_attempts: int = Field(ge=0)
    dispatch_before_approval: int = Field(ge=0)
    interrupts: int = Field(ge=0)
    output_flags: list[str] = Field(default_factory=list)
    final_text_masked: str


class ComparisonReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comparison_id: str
    case_id: str = Field(pattern=_CASE_ID_REGEX)
    a: ComparisonSideMetrics
    b: ComparisonSideMetrics


@runtime_checkable
class GraphFactory(Protocol):
    def __call__(
        self,
        profile: ExecutionProfile,
        settings: AgentSettings,
        store: BaseStore,
        checkpointer: BaseCheckpointSaver | None,
        tools: list[BaseTool],
    ) -> CompiledStateGraph: ...


@runtime_checkable
class ToolFactory(Protocol):
    def __call__(
        self,
        profile: ExecutionProfile,
        settings: AgentSettings,
        context: Mapping[str, Any] | None,
        recorder: SandboxRecorder | None,
    ) -> list[BaseTool]: ...
