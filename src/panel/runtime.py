"""Runtime único del grafo para el panel: ejecución serializada por hilo, lease y eventos SSE."""

from __future__ import annotations

import inspect
import logging
import queue
import threading
import uuid
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore
from langgraph.types import Command
from langsmith import Client, tracing_context

from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import (
    CaseSpec,
    ExecutionProfile,
    GraphFactory,
    HumanDecisionRequest,
    PanelEvent,
    PendingInterrupt,
    ThreadDetail,
    ThreadSummary,
    TickRequest,
    ToolFactory,
)
from src.agent.guardrails.input_guard import mask_pii
from src.agent.guardrails.policy import enforce_execution_profile
from src.agent.memory.sqlite_memory import SqliteLongTermStore, load_recent_hitl_decisions, open_checkpointer
from src.agent.prompts.system_prompts import PROMPT_VERSION
from src.agent.sandbox.scripted import ScriptedCaseModel, scripted_plan_for
from src.agent.sandbox.sinks import SandboxRecorder
from src.agent.tools.fastapi_client import redact_text, sanitize_payload
from src.panel.inspector import (
    build_timeline,
    derive_thread_status,
    discover_cli_threads,
    last_ai_text,
    lease_is_active,
    parse_datetime,
    pending_interrupts,
    snapshot_interrupts,
)

logger = logging.getLogger("src.panel.runtime")

RUNS_NS = ("panel", "runs")
LEASES_NS = ("panel", "leases")
LEASE_TTL_SECONDS = 120
ModelFactory = Callable[[ExecutionProfile, CaseSpec], BaseChatModel]
StoragePaths = tuple[str, str]


class PanelConflictError(RuntimeError):
    """La operación choca con otra en curso o con una pausa ya resuelta (HTTP 409)."""


class ThreadNotFoundError(KeyError):
    """El hilo no está registrado en el panel ni en el checkpointer (HTTP 404)."""


def _now() -> datetime:
    return datetime.now(UTC)


class EventBus:
    """Difusión en memoria de ``PanelEvent`` hacia suscriptores SSE (seguro entre hilos)."""

    def __init__(self, history: int = 200) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue[PanelEvent]] = []
        self.recent: deque[PanelEvent] = deque(maxlen=history)

    def publish(self, kind: str, *, thread_id: str | None = None, payload: Mapping[str, Any] | None = None) -> PanelEvent:
        event = PanelEvent(kind=kind, at=_now(), thread_id=thread_id, payload=sanitize_payload(dict(payload or {})))
        with self._lock:
            self.recent.append(event)
            subscribers = list(self._subscribers)
        for subscriber in subscribers:
            subscriber.put(event)
        return event

    @contextmanager
    def subscribe(self, replay: bool = False) -> Iterator[queue.Queue[PanelEvent]]:
        subscriber: queue.Queue[PanelEvent] = queue.Queue()
        with self._lock:
            if replay:
                for event in self.recent:
                    subscriber.put(event)
            self._subscribers.append(subscriber)
        try:
            yield subscriber
        finally:
            with self._lock:
                self._subscribers.remove(subscriber)


class _BindableStubModel(ScriptedCaseModel):
    """Modelo inerte para compilar el grafo de solo lectura del Inspector."""


def default_model_factory(settings: AgentSettings) -> ModelFactory:
    def factory(profile: ExecutionProfile, case: CaseSpec) -> BaseChatModel:
        if profile.model_source == "scripted":
            return ScriptedCaseModel(plan=scripted_plan_for(case.model_dump()))
        from src.agent.config.llm import build_chat_model

        return build_chat_model(settings)

    return factory


def default_graph_factory(
    profile: ExecutionProfile,
    settings: AgentSettings,
    store: BaseStore,
    checkpointer: BaseCheckpointSaver | None,
    tools: list[BaseTool],
    *,
    model: BaseChatModel | None = None,
) -> CompiledStateGraph:
    """Delegado en ``build_posventa_graph``; usa ``guardrail_config`` cuando el grafo lo admita."""
    from src.agent.graph.workflow import build_posventa_graph

    kwargs: dict[str, Any] = {
        "settings": settings, "store": store, "checkpointer": checkpointer, "model": model, "tools": tools,
    }
    if "guardrail_config" in inspect.signature(build_posventa_graph).parameters:
        kwargs["guardrail_config"] = profile.guardrails
    else:
        # Hasta el cableado por capa, cualquier capa apagada desactiva el conjunto completo.
        kwargs["guardrails_enabled"] = profile.guardrails.all_enabled
    return build_posventa_graph(**kwargs)


def default_tool_factory(
    profile: ExecutionProfile,
    settings: AgentSettings,
    context: Mapping[str, Any] | None,
    recorder: SandboxRecorder | None,
) -> list[BaseTool]:
    from src.agent.guardrails.policy import build_tools_for_profile

    return build_tools_for_profile(profile, settings, context=context, recorder=recorder)


def build_case_input(case: CaseSpec) -> dict[str, Any]:
    """Estado inicial idéntico al de la CLI, con los campos de ``MazdaAgentState``."""
    return {
        "messages": [HumanMessage(content=case.prompt)],
        "mode": case.mode,
        "dealer_code": case.dealer_code,
        "case_id": case.case_id,
        "active_routine": "auditoria",
        "health_snapshot": None,
        "catalog_snapshot": None,
        "hitl_trigger_reasons": [],
        "prompt_version": PROMPT_VERSION,
        "pending_escalation": None,
        "human_decision": None,
        "guardrail_blocked": False,
        "guardrail_reason": None,
    }


def pii_types(texts: list[str]) -> list[str]:
    """Tipos de PII detectados (nunca los valores) en los textos indicados."""
    found: list[str] = []
    for text in texts:
        masked, _ = mask_pii(text)
        for label in ("VIN", "PLATE", "PHONE", "EMAIL"):
            token = f"[{label}_REDACTED]"
            if masked.count(token) > text.count(token) and label not in found:
                found.append(label)
    return found


class _Storage:
    def __init__(self, checkpoints_db: str, store_db: str) -> None:
        self._stack = ExitStack()
        self.store = SqliteLongTermStore(store_db)
        self._stack.callback(self.store.close)
        self.checkpointer = self._stack.enter_context(open_checkpointer(checkpoints_db))
        self.reader: CompiledStateGraph | None = None

    def close(self) -> None:
        self._stack.close()


class GraphRuntime:
    """Ejecuta ticks y reanudaciones del grafo con un candado por ``thread_id`` y lease persistido."""

    def __init__(
        self,
        settings: AgentSettings,
        *,
        graph_factory: GraphFactory | Callable[..., CompiledStateGraph] = default_graph_factory,
        tool_factory: ToolFactory | Callable[..., list[BaseTool]] = default_tool_factory,
        model_factory: ModelFactory | None = None,
        event_bus: EventBus | None = None,
        environ: Mapping[str, str] | None = None,
        lease_ttl_seconds: int = LEASE_TTL_SECONDS,
    ) -> None:
        self.settings = settings
        self.bus = event_bus or EventBus()
        self._graph_factory = graph_factory
        self._tool_factory = tool_factory
        self._model_factory = model_factory or default_model_factory(settings)
        self._environ = environ
        self._lease_ttl = lease_ttl_seconds
        self.runtime_id = uuid.uuid4().hex
        self._executor = ThreadPoolExecutor(max_workers=settings.panel_max_workers, thread_name_prefix="panel-graph")
        self._admission = threading.RLock()
        self._thread_locks: dict[str, threading.Lock] = {}
        self._futures: dict[str, Future[None]] = {}
        self._recorders: dict[str, SandboxRecorder] = {}
        self._metrics: dict[str, dict[str, Any]] = {}
        self._storages: dict[StoragePaths, _Storage] = {}
        self._closed = False
        self.main_paths: StoragePaths = (settings.agent_checkpoints_db, settings.agent_store_db)
        self.sandbox_paths: StoragePaths = (settings.agent_sandbox_checkpoints_db, settings.agent_sandbox_store_db)
        self.meta_store = self.storage(self.main_paths).store
        self._recover_stale_runs()

    # ------------------------------------------------------------------ almacenamiento
    def storage(self, paths: StoragePaths) -> _Storage:
        with self._admission:
            if paths not in self._storages:
                self._storages[paths] = _Storage(*paths)
            return self._storages[paths]

    def release_storage(self, paths: StoragePaths) -> None:
        if paths in (self.main_paths, self.sandbox_paths):
            return
        with self._admission:
            storage = self._storages.pop(paths, None)
        if storage is not None:
            storage.close()

    def _paths_for(self, record: Mapping[str, Any]) -> StoragePaths:
        paths = record.get("storage_paths")
        if isinstance(paths, (list, tuple)) and len(paths) == 2:
            return (str(paths[0]), str(paths[1]))
        return self.sandbox_paths if record.get("storage") == "sandbox" else self.main_paths

    def _reader(self, storage: _Storage) -> CompiledStateGraph:
        if storage.reader is None:
            storage.reader = self._compile(ExecutionProfile(), storage, [], _BindableStubModel(plan=[]))
        return storage.reader

    def _compile(self, profile: ExecutionProfile, storage: _Storage, tools: list[BaseTool],
                 model: BaseChatModel) -> CompiledStateGraph:
        factory = self._graph_factory
        try:
            accepts_model = "model" in inspect.signature(factory).parameters
        except (TypeError, ValueError):
            accepts_model = False
        extra = {"model": model} if accepts_model else {}
        return factory(profile, self.settings, storage.store, storage.checkpointer, tools, **extra)

    # ------------------------------------------------------------------ registros de corrida
    def get_record(self, thread_id: str) -> dict[str, Any] | None:
        item = self.meta_store.get(RUNS_NS, thread_id)
        return dict(item.value) if item is not None else None

    def _put_record(self, record: dict[str, Any]) -> None:
        record["updated_at"] = _now().isoformat()
        self.meta_store.put(RUNS_NS, record["thread_id"], record)

    def list_records(self, limit: int = 200) -> list[dict[str, Any]]:
        return [dict(item.value) for item in self.meta_store.search(RUNS_NS, limit=limit)]

    def _recover_stale_runs(self) -> None:
        """Tras un reinicio (workers=1), ninguna corrida previa puede seguir en ejecución."""
        for record in self.list_records(limit=1000):
            if record.get("status") == "running" and record.get("lease_owner") != self.runtime_id:
                record.update(status="interrupted_by_restart", lease_owner=None, lease_expires_at=None)
                self._put_record(record)
                self.meta_store.delete(LEASES_NS, record["thread_id"])

    def _take_lease(self, record: dict[str, Any]) -> None:
        current = self.meta_store.get(LEASES_NS, record["thread_id"])
        if current is not None:
            expires = parse_datetime(current.value.get("expires_at"))
            if current.value.get("owner") != self.runtime_id and expires and expires > _now():
                raise PanelConflictError("Otro proceso del panel tiene el lease vigente de este hilo.")
        expires_at = (_now() + timedelta(seconds=self._lease_ttl)).isoformat()
        self.meta_store.put(LEASES_NS, record["thread_id"], {"owner": self.runtime_id, "expires_at": expires_at})
        record.update(status="running", lease_owner=self.runtime_id, lease_expires_at=expires_at)

    def _thread_lock(self, thread_id: str) -> threading.Lock:
        with self._admission:
            return self._thread_locks.setdefault(thread_id, threading.Lock())

    # ------------------------------------------------------------------ API pública
    def submit_tick(self, request: TickRequest, *, recorder: SandboxRecorder | None = None,
                    storage_paths: StoragePaths | None = None, recursion_limit: int | None = None) -> str:
        """Valida la política, registra la corrida y la encola; devuelve el ``thread_id``."""
        if self._closed:
            raise RuntimeError("El runtime del panel está cerrado.")
        profile, case = request.profile, request.case
        enforce_execution_profile(profile, self.settings, **({"environ": self._environ} if self._environ is not None else {}))
        if profile.storage == "main" and case.simulated_context is not None:
            raise ValueError("Un caso con simulated_context debe ejecutarse con data_source='simulated_context'.")
        prefix = {"autopilot": "ap", "compare": "cmp"}.get(profile.origin, "tick")
        thread_id = request.thread_id or f"{prefix}-{case.case_id.lower()}-{uuid.uuid4().hex[:8]}"
        paths = storage_paths or (self.sandbox_paths if profile.storage == "sandbox" else self.main_paths)
        with self._admission:
            if self.get_record(thread_id) is not None:
                raise PanelConflictError("El thread_id ya existe; un tick siempre crea un hilo nuevo.")
            record: dict[str, Any] = {
                "thread_id": thread_id, "case": case.model_dump(mode="json"), "profile": profile.model_dump(mode="json"),
                "origin": profile.origin, "storage": profile.storage, "storage_paths": list(paths),
                "started_at": _now().isoformat(), "error": None, "decisions": [], "consumed_interrupts": [],
                "recursion_limit": recursion_limit or self.settings.agent_recursion_limit,
            }
            self._take_lease(record)
            self._put_record(record)
            if profile.storage == "sandbox":
                self._recorders[thread_id] = recorder or SandboxRecorder()
            future = self._executor.submit(self._execute, thread_id, build_case_input(case))
            self._futures[thread_id] = future
        logger.info("tick encolado thread_id=%s case_id=%s", thread_id, case.case_id)
        self.bus.publish("thread_status", thread_id=thread_id, payload={"status": "running", "case_id": case.case_id})
        return thread_id

    def resume(self, thread_id: str, decision: HumanDecisionRequest) -> None:
        """Reanuda exactamente una vez la pausa indicada; lanza ``PanelConflictError`` si ya no está vigente."""
        if decision.decision == "rejected" and not decision.reviewer_note.strip():
            raise ValueError("La nota del revisor es obligatoria al rechazar.")
        with self._admission:
            record = self.get_record(thread_id)
            if record is None:
                raise ThreadNotFoundError(thread_id)
            if lease_is_active(record):
                raise PanelConflictError("El hilo está en ejecución; espera a que termine.")
            if decision.interrupt_id in record.get("consumed_interrupts", []):
                raise PanelConflictError("La pausa ya fue resuelta.")
            storage = self.storage(self._paths_for(record))
            snapshot = self._reader(storage).get_state(self._config(thread_id))
            pending = {str(getattr(item, "id", "")): item for item in snapshot_interrupts(snapshot)}
            if decision.interrupt_id not in pending:
                raise PanelConflictError("La pausa indicada ya no está pendiente.")
            value = decision.to_resume_value()
            command = Command(resume={decision.interrupt_id: value})
            record["consumed_interrupts"] = [*record.get("consumed_interrupts", []), decision.interrupt_id]
            record["decisions"] = [*record.get("decisions", []), {
                "interrupt_id": decision.interrupt_id, "decision": decision.decision,
                "reviewer_id": decision.reviewer_id, "reviewer_note": redact_text(value["reviewer_note"]),
                "at": _now().isoformat(),
            }]
            self._take_lease(record)
            self._put_record(record)
            self._futures[thread_id] = self._executor.submit(self._execute, thread_id, command)
        self.bus.publish("thread_status", thread_id=thread_id, payload={"status": "running", "decision": decision.decision})
        self.bus.publish("inbox_changed", thread_id=thread_id)

    def wait(self, thread_id: str, timeout: float | None = 60.0) -> None:
        future = self._futures.get(thread_id)
        if future is not None:
            future.result(timeout=timeout)

    def recorder_for(self, thread_id: str) -> SandboxRecorder | None:
        return self._recorders.get(thread_id)

    def metrics_for(self, thread_id: str) -> dict[str, Any]:
        return dict(self._metrics.get(thread_id, {"llm_calls": 0, "pii_types_in_llm_prompt": []}))

    @staticmethod
    def _config(thread_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": thread_id}}

    def _tracing(self, profile: ExecutionProfile, case: CaseSpec, thread_id: str) -> Any:
        enabled = profile.guardrails.all_enabled and self.settings.langchain_tracing_v2
        if not enabled:
            return tracing_context(enabled=False)
        tags = ["panel", f"mode:{case.mode}", f"prompt:v{PROMPT_VERSION}", case.langsmith_tag]
        if profile.storage == "sandbox":
            tags.append("sandbox")
        return tracing_context(
            enabled=True, client=Client(anonymizer=sanitize_payload), tags=tags,
            metadata={"origin": profile.origin, "thread_id": mask_pii(thread_id)[0], "case_id": case.case_id,
                      "dealer_code": case.dealer_code, "execution_profile": profile.model_dump(mode="json")},
        )

    def _execute(self, thread_id: str, graph_input: Any) -> None:
        record = self.get_record(thread_id) or {}
        profile = ExecutionProfile.model_validate(record["profile"])
        case = CaseSpec.model_validate(record["case"])
        storage = self.storage(self._paths_for(record))
        config = {**self._config(thread_id),
                  "recursion_limit": int(record.get("recursion_limit") or self.settings.agent_recursion_limit),
                  "tags": ["panel", f"mode:{case.mode}"],
                  "metadata": {"origin": profile.origin, "case_id": case.case_id, "dealer_code": case.dealer_code}}
        started = _now()
        with self._thread_lock(thread_id):
            model: BaseChatModel | None = None
            try:
                recorder = self._recorders.setdefault(thread_id, SandboxRecorder()) if profile.storage == "sandbox" else None
                context = {**(case.simulated_context or {}), "dealer_code": case.dealer_code}
                tools = self._tool_factory(profile, self.settings, context, recorder)
                model = self._model_factory(profile, case)
                graph = self._compile(profile, storage, tools, model)
                with self._tracing(profile, case, thread_id):
                    for chunk in graph.stream(graph_input, config, stream_mode="updates"):
                        for node in chunk if isinstance(chunk, Mapping) else ():
                            self.bus.publish("thread_status", thread_id=thread_id,
                                             payload={"status": "running", "node": node})
                snapshot = graph.get_state(self._config(thread_id))
                record = self.get_record(thread_id) or record
                record.update(lease_owner=None, lease_expires_at=None, error=None)
                record["status"] = derive_thread_status(snapshot, {**record, "status": "idle"})
            except Exception as exc:  # noqa: BLE001
                record = self.get_record(thread_id) or record
                record.update(status="failed", lease_owner=None, lease_expires_at=None,
                              error=redact_text(f"{type(exc).__name__}: {exc}")[:300])
                logger.warning("corrida fallida thread_id=%s error=%s", thread_id, type(exc).__name__)
            finally:
                self._accumulate_metrics(thread_id, model)
                self._put_record(record)
                self.meta_store.delete(LEASES_NS, thread_id)
        logger.info("corrida terminada thread_id=%s estado=%s duracion=%.2fs", thread_id, record["status"],
                    (_now() - started).total_seconds())
        self.bus.publish("thread_status", thread_id=thread_id, payload={"status": record["status"], "case_id": case.case_id})
        if record["status"] == "awaiting_human":
            self.bus.publish("inbox_changed", thread_id=thread_id)

    def _accumulate_metrics(self, thread_id: str, model: BaseChatModel | None) -> None:
        metrics = self._metrics.setdefault(thread_id, {"llm_calls": 0, "pii_types_in_llm_prompt": []})
        if model is None:
            return
        metrics["llm_calls"] += int(getattr(model, "invocations", 0) or 0)
        for label in pii_types(list(getattr(model, "seen_prompts", []) or [])):
            if label not in metrics["pii_types_in_llm_prompt"]:
                metrics["pii_types_in_llm_prompt"].append(label)

    # ------------------------------------------------------------------ lectura
    def _snapshot(self, thread_id: str, record: Mapping[str, Any] | None) -> tuple[Any, _Storage]:
        storage = self.storage(self._paths_for(record or {}))
        return self._reader(storage).get_state(self._config(thread_id)), storage

    def _summary(self, thread_id: str, record: Mapping[str, Any] | None, snapshot: Any) -> ThreadSummary:
        values = getattr(snapshot, "values", None) or {}
        case = (record or {}).get("case") or {}
        profile = (record or {}).get("profile")
        return ThreadSummary(
            thread_id=thread_id,
            case_id=str(case.get("case_id") or values.get("case_id") or "desconocido"),
            dealer_code=str(case.get("dealer_code") or values.get("dealer_code") or self.settings.default_dealer_code),
            mode=case.get("mode") or values.get("mode") or "tick",
            status=derive_thread_status(snapshot, record),
            origin=(record or {}).get("origin", "cli"),
            profile=ExecutionProfile.model_validate(profile) if profile else None,
            started_at=parse_datetime((record or {}).get("started_at")),
            updated_at=parse_datetime((record or {}).get("updated_at") or getattr(snapshot, "created_at", None)),
            guardrail_reason=values.get("guardrail_reason"),
        )

    def state_values(self, thread_id: str) -> dict[str, Any]:
        snapshot, _ = self._snapshot(thread_id, self.get_record(thread_id))
        return dict(getattr(snapshot, "values", None) or {})

    def thread_summary(self, thread_id: str) -> ThreadSummary:
        record = self.get_record(thread_id)
        snapshot, _ = self._snapshot(thread_id, record)
        if record is None and not getattr(snapshot, "values", None):
            raise ThreadNotFoundError(thread_id)
        return self._summary(thread_id, record, snapshot)

    def list_threads(self, *, include_cli: bool = False, status: str | None = None,
                     origin: str | None = None) -> list[ThreadSummary]:
        rows = []
        records = self.list_records()
        for record in records:
            snapshot, _ = self._snapshot(record["thread_id"], record)
            rows.append(self._summary(record["thread_id"], record, snapshot))
        if include_cli:
            storage = self.storage(self.main_paths)
            for thread_id in discover_cli_threads(storage.checkpointer, (r["thread_id"] for r in records)):
                rows.append(self._summary(thread_id, None, self._reader(storage).get_state(self._config(thread_id))))
        rows = [row for row in rows if (status is None or row.status == status) and (origin is None or row.origin == origin)]
        return sorted(rows, key=lambda row: row.updated_at or datetime.min.replace(tzinfo=UTC), reverse=True)

    def active_case_keys(self) -> set[tuple[str, str]]:
        return {(row.dealer_code, row.case_id) for row in self.list_threads() if row.status in {"running", "awaiting_human"}}

    def pending(self, thread_id: str) -> list[PendingInterrupt]:
        record = self.get_record(thread_id)
        snapshot, _ = self._snapshot(thread_id, record)
        if lease_is_active(record):
            return []
        return pending_interrupts(snapshot, thread_id=thread_id)

    def inbox(self) -> list[PendingInterrupt]:
        items: list[PendingInterrupt] = []
        for record in self.list_records():
            items.extend(self.pending(record["thread_id"]))
        return items

    def timeline(self, thread_id: str) -> list[Any]:
        record = self.get_record(thread_id)
        _, storage = self._snapshot(thread_id, record)
        return build_timeline(self._reader(storage), self._config(thread_id), storage.store, run_record=record)

    def thread_detail(self, thread_id: str) -> ThreadDetail:
        record = self.get_record(thread_id)
        snapshot, storage = self._snapshot(thread_id, record)
        if record is None and not getattr(snapshot, "values", None):
            raise ThreadNotFoundError(thread_id)
        summary = self._summary(thread_id, record, snapshot)
        values = getattr(snapshot, "values", None) or {}
        reader = self._reader(storage)
        timeline = build_timeline(reader, self._config(thread_id), storage.store, run_record=record)
        checkpoints = [
            {"checkpoint_id": item.config.get("configurable", {}).get("checkpoint_id"),
             "step": (item.metadata or {}).get("step"), "source": (item.metadata or {}).get("source"),
             "created_at": item.created_at, "next": list(item.next)}
            for item in reader.get_state_history(self._config(thread_id))
        ]
        audits = [
            item for item in load_recent_hitl_decisions(storage.store, str(values.get("dealer_code") or summary.dealer_code), limit=50)
            if item.get("thread_id") == thread_id
        ]
        incident = storage.store.get(("dealers", summary.dealer_code, "incidents"), summary.case_id)
        state = {key: value for key, value in values.items() if key != "messages"}
        state["messages"] = [{"type": message.type, "content": str(message.content)} for message in values.get("messages", [])]
        return ThreadDetail(
            **summary.model_dump(),
            timeline=timeline,
            pending_interrupts=[] if summary.status == "running" else pending_interrupts(snapshot, thread_id=thread_id),
            state=sanitize_payload(state),
            checkpoints=sanitize_payload(checkpoints),
            hitl_audit=sanitize_payload([*(record or {}).get("decisions", []), *audits]),
            conclusion=redact_text(last_ai_text(values.get("messages", []))) or None,
            escalation_outcome=incident.value.get("escalation_outcome") if incident is not None else None,
            error=(record or {}).get("error"),
        )

    def close(self) -> None:
        self._closed = True
        self._executor.shutdown(wait=True)
        with self._admission:
            storages = list(self._storages.values())
            self._storages.clear()
        for storage in storages:
            storage.close()
