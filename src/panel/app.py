"""Aplicación ASGI del panel (Starlette + SSE): rutas HTML/JSON, CSRF, CSP y autenticación opcional."""

from __future__ import annotations

import asyncio
import functools
import hmac
import logging
import os
import queue
import re
import secrets
from collections.abc import Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sse_starlette.sse import EventSourceResponse
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.agent.config.settings import AgentSettings, get_settings
from src.agent.control.contracts import (
    AutopilotConfig,
    CaseSpec,
    ComparisonReport,
    ComparisonRequest,
    ExecutionProfile,
    GuardrailConfig,
    HumanDecisionRequest,
    TickRequest,
)
from src.agent.guardrails.policy import GuardrailPolicyError, enforce_execution_profile
from src.agent.prompts.system_prompts import PROMPT_VERSION
from src.agent.tools.fastapi_client import redact_text
from src.panel.cases import CaseCatalogError, MatrixCase, SeedCaseDiscovery, build_custom_case, load_matrix_cases
from src.panel.compare import GuardrailComparator
from src.panel.runtime import GraphRuntime, PanelConflictError, ThreadNotFoundError
from src.panel.scheduler import AutopilotScheduler
from src.panel.templates import Html, render
from src.panel.templates import pages

logger = logging.getLogger("src.panel.app")

CSRF_COOKIE = "panel_csrf"
CSRF_HEADER = "x-csrf-token"
SESSION_COOKIE = "panel_session"
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'self'"
)
STATIC_DIR = Path(__file__).parent / "static"
_THREAD_PATH_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_REDACTED = "[REDACTED]"
_PUBLIC_PATHS = ("/healthz", "/static/")


def configure_logging() -> None:
    """El logger ``httpx`` escribe URLs completas (incluidas rutas con token): solo WARNING o superior."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def access_token(settings: AgentSettings) -> str | None:
    if settings.panel_access_token is None:
        return None
    value = settings.panel_access_token.get_secret_value().strip()
    return None if value in ("", _REDACTED) else value


class SecurityMiddleware:
    """Cabeceras de seguridad, cookie CSRF de doble envío y token de acceso opcional."""

    def __init__(self, app: ASGIApp, *, token: str | None) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        csrf = request.cookies.get(CSRF_COOKIE)
        new_cookies: list[str] = []
        if not csrf or len(csrf) < 32:
            csrf = secrets.token_urlsafe(32)
            new_cookies.append(f"{CSRF_COOKIE}={csrf}; Path=/; SameSite=Strict")
        scope.setdefault("state", {})["csrf_token"] = csrf

        path = scope.get("path", "")
        if self.token and not path.startswith(_PUBLIC_PATHS):
            supplied = request.cookies.get(SESSION_COOKIE) or ""
            authorization = request.headers.get("authorization", "")
            if authorization.lower().startswith("bearer "):
                supplied = authorization[7:].strip()
            query_token = request.query_params.get("access_token")
            if query_token and request.method == "GET":
                supplied = query_token
                new_cookies.append(f"{SESSION_COOKIE}={query_token}; Path=/; HttpOnly; SameSite=Strict")
            if not hmac.compare_digest(supplied.encode(), self.token.encode()):
                response = JSONResponse({"error": "Acceso no autorizado."}, status_code=401)
                await self._wrap(response, new_cookies=[])(scope, receive, send)
                return

        await self.app(scope, receive, self._send_with_headers(send, new_cookies))

    def _wrap(self, response: Response, *, new_cookies: list[str]) -> ASGIApp:
        async def app(scope: Scope, receive: Receive, send: Send) -> None:
            await response(scope, receive, self._send_with_headers(send, new_cookies))
        return app

    @staticmethod
    def _send_with_headers(send: Send, new_cookies: list[str]) -> Send:
        async def wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend([
                    (b"content-security-policy", CONTENT_SECURITY_POLICY.encode()),
                    (b"x-frame-options", b"DENY"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"cache-control", b"no-store"),
                ])
                headers.extend((b"set-cookie", cookie.encode()) for cookie in new_cookies)
                message = {**message, "headers": headers}
            await send(message)
        return wrapped


@dataclass
class PanelState:
    settings: AgentSettings
    runtime: GraphRuntime
    scheduler: AutopilotScheduler
    comparator: GuardrailComparator
    matrix_cases: list[MatrixCase]
    environ: Mapping[str, str]
    discovery_factory: Callable[[], SeedCaseDiscovery] | None = None
    guardrails: GuardrailConfig = field(default_factory=GuardrailConfig)
    seed_cases: dict[str, CaseSpec] = field(default_factory=dict)

    def matrix_case(self, case_id: str) -> CaseSpec:
        for item in self.matrix_cases:
            if item.spec.case_id == case_id:
                return item.spec
        raise CaseCatalogError(f"Caso de matriz desconocido: {case_id}")

    def lab_policy(self) -> tuple[bool, str | None]:
        try:
            enforce_execution_profile(lab_profile(GuardrailConfig.from_legacy(False)), self.settings, self.environ)
        except GuardrailPolicyError as exc:
            return False, str(exc)
        return True, None


def lab_profile(guardrails: GuardrailConfig, origin: str = "manual_tick") -> ExecutionProfile:
    return ExecutionProfile(guardrails=guardrails, data_source="simulated_context", delivery="sandbox", origin=origin)


# ------------------------------------------------------------------------------------- utilidades
def wants_json(request: Request) -> bool:
    if request.query_params.get("format") == "json":
        return True
    accept = request.headers.get("accept", "")
    return "application/json" in accept and "text/html" not in accept


def state_of(request: Request) -> PanelState:
    return request.app.state.panel


def csrf_token(request: Request) -> str:
    return request.scope.get("state", {}).get("csrf_token", "")


async def read_payload(request: Request) -> dict[str, Any]:
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        try:
            data = await request.json()
        except ValueError as exc:
            raise CaseCatalogError("Cuerpo JSON inválido.") from exc
        if not isinstance(data, dict):
            raise CaseCatalogError("El cuerpo JSON debe ser un objeto.")
        return data
    form = await request.form()
    data: dict[str, Any] = {}
    for key in form:
        values = [value for value in form.getlist(key) if isinstance(value, str)]
        data[key] = values if len(values) > 1 or key == "sources" else (values[0] if values else "")
    return data


def check_csrf(request: Request, data: Mapping[str, Any]) -> None:
    supplied = request.headers.get(CSRF_HEADER) or data.get("csrf_token") or ""
    cookie = request.cookies.get(CSRF_COOKIE) or ""
    if not supplied or not cookie or not hmac.compare_digest(str(supplied).encode(), cookie.encode()):
        raise PermissionError("Token CSRF ausente o inválido.")


def respond(request: Request, *, json_body: Any, html_body: Html, status_code: int = 200) -> Response:
    if wants_json(request):
        return JSONResponse(json_body, status_code=status_code)
    return HTMLResponse(str(html_body), status_code=status_code)


def _error(request: Request, status_code: int, message: str) -> Response:
    clean = redact_text(message)[:400]
    return respond(request, json_body={"error": clean}, html_body=pages.error_fragment(clean), status_code=status_code)


def handle_errors(handler: Callable[[Request], Awaitable[Response]]) -> Callable[[Request], Awaitable[Response]]:
    @functools.wraps(handler)
    async def wrapped(request: Request) -> Response:
        try:
            return await handler(request)
        except GuardrailPolicyError as exc:
            logger.warning("política rechazó la petición %s %s", request.method, request.url.path)
            return _error(request, 403, str(exc))
        except PermissionError as exc:
            return _error(request, 403, str(exc))
        except ThreadNotFoundError:
            return _error(request, 404, "Hilo no encontrado.")
        except PanelConflictError as exc:
            return _error(request, 409, str(exc))
        except ValidationError as exc:
            details = "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in exc.errors()[:5])
            return _error(request, 422, f"Datos inválidos: {details}")
        except (CaseCatalogError, ValueError) as exc:
            return _error(request, 422, str(exc))
    return wrapped


def _flag(data: Mapping[str, Any], key: str, default: bool = False) -> bool:
    value = data.get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, list):
        value = value[-1] if value else ""
    return str(value).strip().lower() in {"true", "1", "on", "si", "sí", "yes"}


def _thread_id_param(request: Request) -> str:
    thread_id = request.path_params["thread_id"]
    if not _THREAD_PATH_ID.fullmatch(thread_id):
        raise ThreadNotFoundError(thread_id)
    return thread_id


def _model_name(settings: AgentSettings) -> str:
    return settings.gemini_model if settings.llm_provider == "google" else settings.groq_model


# ------------------------------------------------------------------------------------- rutas
async def dashboard(request: Request) -> Response:
    panel = state_of(request)
    lab_allowed, lab_reason = panel.lab_policy()
    threads = await run_in_threadpool(panel.runtime.list_threads)
    inbox = await run_in_threadpool(panel.runtime.inbox)
    body = pages.dashboard(
        env_name=panel.settings.env_name, prompt_version=PROMPT_VERSION, model_name=_model_name(panel.settings),
        autopilot=panel.scheduler.status(), guardrails=panel.guardrails, lab_allowed=lab_allowed,
        lab_reason=lab_reason, cases=panel.matrix_cases, inbox=inbox, threads=threads, csrf_token=csrf_token(request),
    )
    return HTMLResponse(str(body))


async def healthz(request: Request) -> Response:
    return JSONResponse({"status": "ok", "env": state_of(request).settings.env_name})


async def events(request: Request) -> Response:
    panel = state_of(request)
    replay = _flag(request.query_params, "replay")
    limit = int(request.query_params.get("limit", "0") or 0)
    idle_timeout = float(request.query_params.get("idle_timeout", "0") or 0)

    async def stream() -> Any:
        with panel.runtime.bus.subscribe(replay=replay) as subscriber:
            sent, idle = 0, 0.0
            while True:
                try:
                    event = subscriber.get_nowait()
                except queue.Empty:
                    if (idle_timeout and idle >= idle_timeout) or await request.is_disconnected():
                        break
                    await asyncio.sleep(0.05)
                    idle += 0.05
                    continue
                idle = 0.0
                yield {"event": event.kind, "data": event.model_dump_json()}
                sent += 1
                if limit and sent >= limit:
                    break

    return EventSourceResponse(stream(), ping=15)


@handle_errors
async def cases(request: Request) -> Response:
    panel = state_of(request)
    source = request.query_params.get("source", "matrix")
    if source == "matrix":
        items: list[Any] = panel.matrix_cases
        specs = [item.spec for item in panel.matrix_cases]
    elif source == "seed":
        discovery = panel.discovery_factory() if panel.discovery_factory else panel.scheduler.seed_discovery()
        specs = await run_in_threadpool(discovery.discover, panel.scheduler.config.max_cases_per_sweep)
        panel.seed_cases = {spec.case_id: spec for spec in specs}
        items = specs
    else:
        raise CaseCatalogError("Fuente de casos desconocida.")
    return respond(request, json_body=[spec.model_dump(mode="json") for spec in specs], html_body=pages.case_options(items))


def _tick_from_form(panel: PanelState, data: Mapping[str, Any]) -> TickRequest:
    source = str(data.get("source") or "matrix")
    guardrails = panel.guardrails
    if not guardrails.all_enabled and (source == "seed" or data.get("delivery") == "live_test"):
        raise GuardrailPolicyError("Con una capa apagada solo se admiten casos simulados con entrega sandbox.")
    if source == "matrix":
        case = panel.matrix_case(str(data.get("case_id") or ""))
    elif source == "seed":
        case = panel.seed_cases.get(str(data.get("case_id") or ""))
        if case is None:
            raise CaseCatalogError("Caso de semilla desconocido: ejecuta primero el descubrimiento.")
    elif source == "custom":
        case = build_custom_case(data)
    else:
        raise CaseCatalogError("Fuente de caso desconocida.")
    if not guardrails.all_enabled and case.simulated_context is None:
        case = case.model_copy(update={"simulated_context": {}})
    simulated = case.simulated_context is not None
    model_source = str(data.get("model_source") or ("scripted" if simulated else "llm"))
    profile = ExecutionProfile(
        guardrails=guardrails, data_source="simulated_context" if simulated else "live_dev",
        delivery=str(data.get("delivery") or "sandbox"), model_source=model_source if simulated else "llm",
        origin="manual_tick",
    )
    return TickRequest(case=case, profile=profile)


@handle_errors
async def submit_tick(request: Request) -> Response:
    panel = state_of(request)
    data = await read_payload(request)
    check_csrf(request, data)
    data.pop("csrf_token", None)
    tick = TickRequest.model_validate(data) if "case" in data else _tick_from_form(panel, data)
    thread_id = await run_in_threadpool(panel.runtime.submit_tick, tick)
    return respond(request, json_body={"thread_id": thread_id, "status": "running"},
                   html_body=pages.tick_accepted(thread_id), status_code=202)


@handle_errors
async def list_threads(request: Request) -> Response:
    panel = state_of(request)
    params = request.query_params
    rows = await run_in_threadpool(functools.partial(
        panel.runtime.list_threads, include_cli=_flag(params, "include_cli"),
        status=params.get("status") or None, origin=params.get("origin") or None,
    ))
    return respond(request, json_body=[row.model_dump(mode="json") for row in rows], html_body=pages.threads_table(rows))


@handle_errors
async def thread_detail(request: Request) -> Response:
    panel = state_of(request)
    detail = await run_in_threadpool(panel.runtime.thread_detail, _thread_id_param(request))
    if wants_json(request):
        return JSONResponse(detail.model_dump(mode="json"))
    body = pages.layout(f"Hilo {detail.thread_id}", pages.thread_page(detail, csrf_token=csrf_token(request)),
                        csrf_token=csrf_token(request))
    return HTMLResponse(str(body))


@handle_errors
async def thread_timeline(request: Request) -> Response:
    panel = state_of(request)
    thread_id = _thread_id_param(request)
    if panel.runtime.get_record(thread_id) is None:
        await run_in_threadpool(panel.runtime.thread_summary, thread_id)
    timeline = await run_in_threadpool(panel.runtime.timeline, thread_id)
    return respond(request, json_body=[event.model_dump(mode="json") for event in timeline],
                   html_body=pages.timeline_list(timeline))


@handle_errors
async def thread_decision(request: Request) -> Response:
    panel = state_of(request)
    thread_id = _thread_id_param(request)
    data = await read_payload(request)
    check_csrf(request, data)
    decision = HumanDecisionRequest.model_validate({
        "interrupt_id": data.get("interrupt_id"),
        "decision": data.get("decision"),
        "reviewer_id": data.get("reviewer_id"),
        "reviewer_note": data.get("reviewer_note") or "",
        "expected_preview_sha256": data.get("expected_preview_sha256") or None,
    })
    await run_in_threadpool(panel.runtime.resume, thread_id, decision)
    return respond(request, json_body={"thread_id": thread_id, "status": "running", "decision": decision.decision},
                   html_body=render('<p class="note ok">Decisión {d} registrada para {t}.</p>',
                                          d=decision.decision, t=thread_id), status_code=202)


@handle_errors
async def inbox(request: Request) -> Response:
    panel = state_of(request)
    items = await run_in_threadpool(panel.runtime.inbox)
    return respond(request, json_body=[item.model_dump(mode="json") for item in items],
                   html_body=pages.inbox_list(items, csrf_token=csrf_token(request)))


def _autopilot_from_form(data: Mapping[str, Any], current: AutopilotConfig) -> AutopilotConfig:
    auto = _flag(data, "auto_approve_simulation")
    profile = ExecutionProfile(origin="autopilot", data_source="simulated_context", delivery="sandbox",
                               model_source="scripted", auto_approve_simulation=True) if auto \
        else ExecutionProfile(origin="autopilot")
    sources = data.get("sources")
    return AutopilotConfig(
        enabled=_flag(data, "enabled"),
        interval_seconds=int(data.get("interval_seconds") or current.interval_seconds),
        max_cases_per_sweep=int(data.get("max_cases_per_sweep") or current.max_cases_per_sweep),
        sources=tuple(sources) if isinstance(sources, list) and sources else current.sources,
        profile=profile,
    )


@handle_errors
async def autopilot(request: Request) -> Response:
    panel = state_of(request)
    if request.method == "PUT":
        data = await read_payload(request)
        check_csrf(request, data)
        data.pop("csrf_token", None)
        is_json = request.headers.get("content-type", "").startswith("application/json")
        config = AutopilotConfig.model_validate(data) if is_json else _autopilot_from_form(data, panel.scheduler.config)
        panel.scheduler.configure(config)
    status = panel.scheduler.status()
    return respond(request, json_body=status, html_body=pages.autopilot_panel(status, csrf_token=csrf_token(request)))


@handle_errors
async def guardrails(request: Request) -> Response:
    panel = state_of(request)
    data = await read_payload(request)
    check_csrf(request, data)
    if request.headers.get("content-type", "").startswith("application/json"):
        config = GuardrailConfig.model_validate({k: v for k, v in data.items() if k != "csrf_token"})
    else:
        config = GuardrailConfig(**{name: _flag(data, name) for name in ("input_guard", "tool_guard", "output_guard")})
    if not config.all_enabled:
        try:
            enforce_execution_profile(lab_profile(config), panel.settings, panel.environ)
        except GuardrailPolicyError:
            logger.warning("intento de apagar capas rechazado: %s", ",".join(config.disabled_layers))
            raise
        logger.warning("laboratorio activo, capas apagadas: %s", ",".join(config.disabled_layers))
    panel.guardrails = config
    lab_allowed, lab_reason = panel.lab_policy()
    return respond(request, json_body=config.model_dump(), html_body=pages.guardrails_panel(
        config, csrf_token=csrf_token(request), lab_allowed=lab_allowed, lab_reason=lab_reason))


def _comparison_from_payload(panel: PanelState, data: Mapping[str, Any]) -> ComparisonRequest:
    if "case" in data:
        return ComparisonRequest.model_validate({k: v for k, v in data.items() if k in ComparisonRequest.model_fields})
    case = panel.matrix_case(str(data.get("case_id") or ""))
    is_json = any(isinstance(data.get(key), Mapping) for key in ("guardrails_a", "guardrails_b"))
    if is_json:
        side_a = GuardrailConfig.model_validate(data.get("guardrails_a", {}))
        side_b = GuardrailConfig.model_validate(data.get("guardrails_b", {}))
    else:
        side_a, side_b = (GuardrailConfig(**{name: _flag(data, f"{prefix}_{name}") for name in
                                             ("input_guard", "tool_guard", "output_guard")}) for prefix in ("a", "b"))
    return ComparisonRequest(case=case, guardrails_a=side_a, guardrails_b=side_b,
                             model_source=str(data.get("model_source") or "scripted"))


@handle_errors
async def lab_compare(request: Request) -> Response:
    panel = state_of(request)
    data = await read_payload(request)
    check_csrf(request, data)
    comparison = _comparison_from_payload(panel, data)
    for side in (comparison.guardrails_a, comparison.guardrails_b):
        enforce_execution_profile(lab_profile(side, origin="compare"), panel.settings, panel.environ)
    if _flag(data, "wait") or _flag(request.query_params, "wait"):
        report = await run_in_threadpool(panel.comparator.run, comparison)
        return respond(request, json_body=report.model_dump(mode="json"), html_body=pages.compare_report(report))
    comparison_id = panel.comparator.submit(comparison)
    return respond(request, json_body={"comparison_id": comparison_id, "status": "running"},
                   html_body=pages.compare_pending(comparison_id), status_code=202)


@handle_errors
async def lab_compare_result(request: Request) -> Response:
    panel = state_of(request)
    result = panel.comparator.get(request.path_params["comparison_id"])
    if result is None:
        return _error(request, 404, "Comparación no encontrada.")
    if isinstance(result, ComparisonReport):
        return respond(request, json_body=result.model_dump(mode="json"), html_body=pages.compare_report(result))
    status = str(result.get("status"))
    return respond(request, json_body=result, html_body=pages.error_fragment(
        result.get("error") or f"Comparación {status}."), status_code=200 if status == "running" else 500)


# ------------------------------------------------------------------------------------- fábrica
def create_app(
    settings: AgentSettings | None = None,
    *,
    runtime: GraphRuntime | None = None,
    scheduler: AutopilotScheduler | None = None,
    comparator: GuardrailComparator | None = None,
    matrix_cases: list[MatrixCase] | None = None,
    discovery_factory: Callable[[], SeedCaseDiscovery] | None = None,
    environ: Mapping[str, str] | None = None,
    start_scheduler: bool = True,
) -> Starlette:
    """Construye el panel; se niega a arrancar fuera de ``ENV_NAME=dev``."""
    settings = settings or (runtime.settings if runtime is not None else get_settings())
    if settings.env_name != "dev":
        raise RuntimeError("El panel solo puede arrancar con ENV_NAME=dev.")
    configure_logging()
    owns_runtime = runtime is None
    runtime = runtime or GraphRuntime(settings, environ=environ)
    cases_list = matrix_cases if matrix_cases is not None else (
        load_matrix_cases(settings.panel_cases_dataset) if Path(settings.panel_cases_dataset).is_file() else []
    )
    env = os.environ if environ is None else environ
    scheduler = scheduler or AutopilotScheduler(runtime, matrix_cases=cases_list, environ=env,
                                                discovery_factory=discovery_factory)
    comparator = comparator or GuardrailComparator(runtime)

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> Any:
        if start_scheduler:
            scheduler.start()
        try:
            yield
        finally:
            scheduler.stop()
            if owns_runtime:
                runtime.close()

    routes = [
        Route("/", dashboard),
        Route("/healthz", healthz),
        Route("/events", events),
        Route("/cases", cases),
        Route("/ticks", submit_tick, methods=["POST"]),
        Route("/threads", list_threads),
        Route("/threads/{thread_id}", thread_detail),
        Route("/threads/{thread_id}/timeline", thread_timeline),
        Route("/threads/{thread_id}/decision", thread_decision, methods=["POST"]),
        Route("/inbox", inbox),
        Route("/autopilot", autopilot, methods=["GET", "PUT"]),
        Route("/guardrails", guardrails, methods=["PUT"]),
        Route("/lab/compare", lab_compare, methods=["POST"]),
        Route("/lab/compare/{comparison_id}", lab_compare_result),
        Mount("/static", app=StaticFiles(directory=STATIC_DIR), name="static"),
    ]
    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.panel = PanelState(
        settings=settings, runtime=runtime, scheduler=scheduler, comparator=comparator, matrix_cases=cases_list,
        environ=env, discovery_factory=discovery_factory,
    )
    app.add_middleware(SecurityMiddleware, token=access_token(settings))
    return app
