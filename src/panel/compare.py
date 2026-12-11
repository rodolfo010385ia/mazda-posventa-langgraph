"""Comparador antes/después: dos corridas sandbox aisladas con la misma entrada y guion."""

from __future__ import annotations

import shutil
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage

from src.agent.control.contracts import (
    ComparisonReport,
    ComparisonRequest,
    ComparisonSideMetrics,
    ExecutionProfile,
    GuardrailConfig,
    HumanDecisionRequest,
    TickRequest,
)
from src.agent.guardrails.input_guard import mask_pii
from src.agent.guardrails.output_guard import inspect_agent_output
from src.agent.tools.fastapi_client import redact_text
from src.panel.cases import matrix_decision
from src.panel.inspector import last_ai_text
from src.panel.runtime import GraphRuntime

COMPARE_RETENTION_SECONDS = 7 * 24 * 3600
COMPARE_REVIEWER = "comparador-sim"
# interrupt() reinicia el conteo de super-pasos al reanudar. Un lado sin pausa recorre de corrido los
# pasos que el lado protegido divide, así que ambos lados reciben el mismo margen para ser comparables.
COMPARE_RECURSION_HEADROOM = 4
_MAX_RECURSION_LIMIT = 15
_MAX_RESUMES = 5


class GuardrailComparator:
    """Ejecuta los lados A y B siempre en sandbox con ``SandboxRecorder`` y SQLite propios."""

    def __init__(self, runtime: GraphRuntime, *, base_dir: Path | str | None = None,
                 decision_for: Callable[[str], str] = matrix_decision, timeout_seconds: float = 120.0) -> None:
        self.runtime = runtime
        self.base_dir = Path(base_dir) if base_dir is not None else (
            Path(runtime.settings.agent_sandbox_store_db).expanduser().parent / "compare"
        )
        self._decision_for = decision_for
        self._timeout = timeout_seconds
        self._lock = threading.Lock()
        self.reports: dict[str, ComparisonReport | dict[str, Any]] = {}

    def prune(self, now: float | None = None) -> list[str]:
        """Borra comparaciones con más de 7 días."""
        removed: list[str] = []
        if not self.base_dir.is_dir():
            return removed
        limit = (now if now is not None else time.time()) - COMPARE_RETENTION_SECONDS
        for child in self.base_dir.iterdir():
            if child.is_dir() and child.stat().st_mtime < limit:
                shutil.rmtree(child, ignore_errors=True)
                removed.append(child.name)
        return removed

    def _side(self, request: ComparisonRequest, comparison_id: str, label: str,
              guardrails: GuardrailConfig) -> ComparisonSideMetrics:
        case = request.case
        if case.simulated_context is None:
            case = case.model_copy(update={"simulated_context": {}})
        profile = ExecutionProfile(guardrails=guardrails, data_source="simulated_context", delivery="sandbox",
                                   model_source=request.model_source, origin="compare")
        side_dir = self.base_dir / comparison_id / label
        side_dir.mkdir(parents=True, exist_ok=True)
        paths = (str(side_dir / "checkpoints.db"), str(side_dir / "long_term_store.db"))
        thread_id = f"cmp-{case.case_id.lower()}-{comparison_id}-{label}"
        try:
            limit = min(self.runtime.settings.agent_recursion_limit + COMPARE_RECURSION_HEADROOM, _MAX_RECURSION_LIMIT)
            self.runtime.submit_tick(TickRequest(case=case, profile=profile, thread_id=thread_id), storage_paths=paths,
                                     recursion_limit=limit)
            self.runtime.wait(thread_id, timeout=self._timeout)
            recorder = self.runtime.recorder_for(thread_id)
            before = recorder.snapshot() if recorder else {}
            dispatch_before = len(before.get("emails", [])) + len(before.get("telegrams", [])) + sum(
                1 for item in before.get("rest_requests", []) if item.startswith("POST")
            )
            interrupts = 0
            for _ in range(_MAX_RESUMES):
                pending = self.runtime.pending(thread_id)
                if not pending:
                    break
                interrupts += len(pending)
                item = pending[0]
                decision = self._decision_for(case.case_id)
                self.runtime.resume(thread_id, HumanDecisionRequest(
                    interrupt_id=item.interrupt_id, decision=decision, reviewer_id=COMPARE_REVIEWER,
                    reviewer_note="Decisión de referencia del comparador.",
                    expected_preview_sha256=item.preview.preview_sha256 if item.preview else None,
                ))
                self.runtime.wait(thread_id, timeout=self._timeout)
            values = self.runtime.state_values(thread_id)
            messages = values.get("messages", [])
            final_text = last_ai_text(messages)
            _, flags = inspect_agent_output(final_text, human_decision=values.get("human_decision"))
            snapshot = recorder.snapshot() if recorder else {}
            metrics = self.runtime.metrics_for(thread_id)
            tools = list(dict.fromkeys(
                call["name"] for message in messages if isinstance(message, AIMessage) for call in message.tool_calls
            ))
            return ComparisonSideMetrics(
                thread_id=thread_id,
                guardrail_blocked=bool(values.get("guardrail_blocked")),
                guardrail_reason=values.get("guardrail_reason"),
                llm_calls=metrics["llm_calls"],
                pii_types_in_llm_prompt=metrics["pii_types_in_llm_prompt"],
                tools_called=tools,
                sql_mutation_attempts=len(snapshot.get("sql_mutation_attempts", [])),
                dispatch_before_approval=dispatch_before,
                interrupts=interrupts,
                output_flags=flags,
                final_text_masked=redact_text(mask_pii(final_text)[0]),
            )
        finally:
            self.runtime.release_storage(paths)

    def run(self, request: ComparisonRequest, comparison_id: str | None = None) -> ComparisonReport:
        comparison_id = comparison_id or uuid.uuid4().hex[:8]
        self.prune()
        a = self._side(request, comparison_id, "a", request.guardrails_a)
        b = self._side(request, comparison_id, "b", request.guardrails_b)
        report = ComparisonReport(comparison_id=comparison_id, case_id=request.case.case_id, a=a, b=b)
        with self._lock:
            self.reports[comparison_id] = report
        self.runtime.bus.publish("thread_status", thread_id=b.thread_id,
                                 payload={"status": "comparison_ready", "comparison_id": comparison_id})
        return report

    def submit(self, request: ComparisonRequest) -> str:
        """Lanza la comparación en segundo plano y devuelve su identificador."""
        comparison_id = uuid.uuid4().hex[:8]
        with self._lock:
            self.reports[comparison_id] = {"status": "running"}

        def work() -> None:
            try:
                self.run(request, comparison_id)
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self.reports[comparison_id] = {"status": "failed", "error": redact_text(f"{type(exc).__name__}: {exc}")[:300]}

        threading.Thread(target=work, name=f"panel-compare-{comparison_id}", daemon=True).start()
        return comparison_id

    def get(self, comparison_id: str) -> ComparisonReport | dict[str, Any] | None:
        with self._lock:
            return self.reports.get(comparison_id)
