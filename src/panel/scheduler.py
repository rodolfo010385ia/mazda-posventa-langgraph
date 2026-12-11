"""Piloto Automático: barridos periódicos que arrancan siempre en pausa y respetan la gobernanza HITL."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from langchain_core.tools import BaseTool

from src.agent.control.contracts import (
    AutopilotConfig,
    CaseSpec,
    ExecutionProfile,
    HumanDecisionRequest,
    TickRequest,
)
from src.agent.guardrails.policy import GuardrailPolicyError, enforce_execution_profile
from src.panel.cases import MatrixCase, SeedCaseDiscovery
from src.panel.runtime import GraphRuntime, PanelConflictError

logger = logging.getLogger("src.panel.scheduler")

AUTOPILOT_NS = ("panel", "autopilot")
AUTOPILOT_KEY = "state"
RESTART_PAUSE_REASON = "pausado por reinicio"
AUTO_REVIEWER = "autopilot-sim"
_MAX_AUTO_RESUMES = 5


def matrix_profile(base: ExecutionProfile) -> ExecutionProfile:
    """La fuente ``matrix`` se confina siempre al sandbox, con las tres capas encendidas."""
    return ExecutionProfile(
        data_source="simulated_context", delivery="sandbox", origin="autopilot",
        model_source=base.model_source, auto_approve_simulation=base.auto_approve_simulation,
    )


def seed_profile(_base: ExecutionProfile) -> ExecutionProfile:
    """La semilla lee datos DEV reales; nunca auto-aprueba ni desactiva capas."""
    return ExecutionProfile(data_source="live_dev", delivery="sandbox", origin="autopilot", model_source="llm")


class AutopilotScheduler:
    """Hilo daemon con ``threading.Event``; el estado se persiste en ``("panel", "autopilot")``."""

    def __init__(
        self,
        runtime: GraphRuntime,
        *,
        matrix_cases: Sequence[MatrixCase] = (),
        discovery_factory: Callable[[], SeedCaseDiscovery] | None = None,
        query_tool_factory: Callable[[], BaseTool] | None = None,
        environ: Mapping[str, str] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.runtime = runtime
        self.settings = runtime.settings
        self._matrix = list(matrix_cases)
        self._discovery_factory = discovery_factory
        self._query_tool_factory = query_tool_factory
        self._environ = os.environ if environ is None else environ
        self._clock = clock
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.paused_reason: str | None = None
        self.last_sweep: dict[str, Any] | None = None
        self.config = self._load_config()

    # -------------------------------------------------------------- persistencia
    def _load_config(self) -> AutopilotConfig:
        defaults = AutopilotConfig(
            interval_seconds=self.settings.panel_autopilot_interval_seconds,
            max_cases_per_sweep=self.settings.panel_autopilot_max_cases_per_sweep,
        )
        item = self.runtime.meta_store.get(AUTOPILOT_NS, AUTOPILOT_KEY)
        if item is None:
            return defaults
        try:
            stored = AutopilotConfig.model_validate(item.value.get("config", {}))
        except ValueError:
            return defaults
        self.last_sweep = item.value.get("last_sweep")
        if stored.enabled:
            self.paused_reason = RESTART_PAUSE_REASON
        config = stored.model_copy(update={"enabled": False})
        self._persist(config)
        return config

    def _persist(self, config: AutopilotConfig | None = None) -> None:
        self.runtime.meta_store.put(AUTOPILOT_NS, AUTOPILOT_KEY, {
            "config": (config or self.config).model_dump(mode="json"),
            "paused_reason": self.paused_reason,
            "last_sweep": self.last_sweep,
            "updated_at": self._clock().isoformat(),
        })

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "config": self.config.model_dump(mode="json"),
                "running": bool(self._thread and self._thread.is_alive()),
                "paused_reason": self.paused_reason,
                "last_sweep": self.last_sweep,
            }

    # -------------------------------------------------------------- control
    def configure(self, config: AutopilotConfig) -> AutopilotConfig:
        """Aplica la configuración tras validar la política de cada perfil que usará."""
        profiles = []
        if "seed" in config.sources:
            profiles.append(seed_profile(config.profile))
        if "matrix" in config.sources:
            profiles.append(matrix_profile(config.profile))
        if config.profile.auto_approve_simulation:
            profiles.append(config.profile)
        for profile in profiles:
            enforce_execution_profile(profile, self.settings, self._environ)
        with self._lock:
            self.config = config
            if config.enabled:
                self.paused_reason = None
            self._persist()
        self._wake.set()
        return config

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="panel-autopilot", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(timeout=self.config.interval_seconds)
            self._wake.clear()
            if self._stop.is_set():
                break
            if self.config.enabled:
                try:
                    self.sweep()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("barrido del piloto fallido: %s", type(exc).__name__)

    # -------------------------------------------------------------- barrido
    def seed_discovery(self) -> SeedCaseDiscovery:
        if self._discovery_factory is not None:
            return self._discovery_factory()
        if self._query_tool_factory is not None:
            query_tool = self._query_tool_factory()
        else:
            from src.agent.tools.mcp_postgres import build_mcp_postgres_query_tool

            query_tool = build_mcp_postgres_query_tool(self.settings, timeout_seconds=15.0)
        active = self.runtime.active_case_keys()
        return SeedCaseDiscovery(
            query_tool=query_tool, default_dealer_code=self.settings.default_dealer_code,
            store=self.runtime.meta_store, is_case_active=lambda dealer, case: (dealer, case) in active,
        )

    def _thread_id(self, case: CaseSpec) -> str:
        window = self._clock().strftime("%Y%m%d%H")
        return f"ap-{case.dealer_code.lower()}-{case.case_id.lower()}-{window}"[:83]

    def _candidates(self, config: AutopilotConfig) -> list[tuple[CaseSpec, ExecutionProfile]]:
        candidates: list[tuple[CaseSpec, ExecutionProfile]] = []
        remaining = config.max_cases_per_sweep
        active = self.runtime.active_case_keys()
        if "seed" in config.sources:
            discovery = self.seed_discovery()
            original = discovery.is_case_active
            discovery.is_case_active = lambda dealer, case: (dealer, case) in active or original(dealer, case)
            for case in discovery.discover(max_cases=remaining):
                candidates.append((case, seed_profile(config.profile)))
            remaining -= len(candidates)
        if "matrix" in config.sources and remaining > 0:
            for item in self._matrix:
                if (item.spec.dealer_code, item.spec.case_id) in active:
                    continue
                candidates.append((item.spec, matrix_profile(config.profile)))
                remaining -= 1
                if remaining <= 0:
                    break
        return candidates[: config.max_cases_per_sweep]

    def sweep(self, *, wait: bool = False) -> list[str]:
        """Ejecuta un barrido; con ``wait=True`` espera cada corrida (usado por pruebas y auto-aprobación)."""
        with self._lock:
            config = self.config
        started: list[str] = []
        for case, profile in self._candidates(config):
            thread_id = self._thread_id(case)
            if self.runtime.get_record(thread_id) is not None:
                continue
            try:
                self.runtime.submit_tick(TickRequest(case=case, profile=profile, thread_id=thread_id))
            except (GuardrailPolicyError, PanelConflictError, ValueError) as exc:
                logger.warning("caso omitido por el piloto case_id=%s motivo=%s", case.case_id, type(exc).__name__)
                continue
            started.append(thread_id)
            if wait or profile.auto_approve_simulation:
                self.runtime.wait(thread_id)
                if profile.auto_approve_simulation:
                    self._auto_approve(thread_id, profile)
        awaiting = sum(1 for thread_id in started if self.runtime.pending(thread_id))
        self.last_sweep = {"at": self._clock().isoformat(), "cases": len(started), "awaiting_human": awaiting,
                           "threads": started}
        with self._lock:
            self._persist()
        self.runtime.bus.publish("autopilot_tick", payload=self.last_sweep)
        return started

    def _auto_approve(self, thread_id: str, profile: ExecutionProfile) -> None:
        """Solo simulación: perfil sandbox válido, candados de política y bandera de entorno."""
        try:
            enforce_execution_profile(profile, self.settings, self._environ)
        except GuardrailPolicyError:
            return
        if not (profile.auto_approve_simulation and profile.storage == "sandbox" and profile.delivery == "sandbox"):
            return
        for _ in range(_MAX_AUTO_RESUMES):
            pending = self.runtime.pending(thread_id)
            if not pending:
                return
            item = pending[0]
            self.runtime.resume(thread_id, HumanDecisionRequest(
                interrupt_id=item.interrupt_id, decision="approved", reviewer_id=AUTO_REVIEWER,
                reviewer_note="Auto-aprobación de simulación en sandbox.",
                expected_preview_sha256=item.preview.preview_sha256 if item.preview else None,
            ))
            self.runtime.wait(thread_id)
