"""Componentes HTML del panel en español; todo valor dinámico pasa por ``esc``/``render``."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from src.agent.control.contracts import (
    THREAD_STATUS_LABELS,
    ComparisonReport,
    GuardrailConfig,
    PendingInterrupt,
    ThreadDetail,
    ThreadSummary,
    TimelineEvent,
)
from src.panel.cases import MatrixCase
from src.panel.templates import Html, attrs, esc, join, pretty_json, render

STATUS_ICONS = {
    "running": "⏳", "awaiting_human": "✋", "guardrail_blocked": "⛔",
    "degraded": "⚠", "completed": "✔", "failed": "✖",
}
EVENT_ICONS = {
    "run_started": "▸", "node_visited": "●", "tool_called": "🔧", "tool_result": "↩",
    "guardrail_triggered": "🛡", "hitl_requested": "✋", "human_decision": "👤",
    "notification_receipt": "📨", "conclusion": "■", "run_failed": "✖",
}
LAYER_LABELS = (("input_guard", "Input Guard"), ("tool_guard", "Tool Guard"), ("output_guard", "Output Guard"))


def layout(title: str, body: Html, *, csrf_token: str) -> Html:
    return render(
        '<!DOCTYPE html>\n<html lang="es"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="csrf-token" content="{csrf}"><title>{title}</title>'
        '<link rel="stylesheet" href="/static/panel.css"></head>'
        '<body>{body}<script src="/static/panel.js" defer></script></body></html>',
        title=title, body=body, csrf=csrf_token,
    )


def hidden_csrf(csrf_token: str) -> Html:
    return render('<input type="hidden" name="csrf_token" value="{token}">', token=csrf_token)


def status_badge(status: str) -> Html:
    return render('<span class="badge status-{status}">{icon} {label}</span>', status=status,
                  icon=STATUS_ICONS.get(status, "•"), label=THREAD_STATUS_LABELS.get(status, status))


def profile_label(summary: ThreadSummary) -> str:
    if summary.profile is None:
        return "—"
    if not summary.profile.guardrails.all_enabled:
        return "laboratorio"
    return "sandbox" if summary.profile.storage == "sandbox" else "protegido"


# ----------------------------------------------------------------------------- cabecera
def header(*, env_name: str, prompt_version: str, model_name: str) -> Html:
    return render(
        '<header class="topbar"><h1>MAZDA POSVENTA · Supervisión Operativa</h1>'
        '<span class="pill env">ENV: {env}</span><span class="pill">Prompt {prompt}</span>'
        '<span class="pill">Modelo: {model}</span></header>',
        env=env_name.upper(), prompt=prompt_version, model=model_name,
    )


def autopilot_panel(status: Mapping[str, Any], *, csrf_token: str) -> Html:
    config = status["config"]
    enabled = bool(config.get("enabled"))
    last = status.get("last_sweep") or {}
    sources = set(config.get("sources", []))
    summary = (
        render("Último barrido {at} · {cases} casos · {awaiting} en espera humana",
               at=last.get("at", "—"), cases=last.get("cases", 0), awaiting=last.get("awaiting_human", 0))
        if last else esc("Sin barridos todavía.")
    )
    reason = render('<p class="note warn">{reason}</p>', reason=status["paused_reason"]) if status.get("paused_reason") else Html("")
    return render(
        '<section class="card" id="autopilot"><h2>Piloto Automático</h2>'
        '<form data-panel-form data-method="PUT" action="/autopilot" data-target="#autopilot">{csrf}'
        '<label><input type="radio" name="enabled" value="true" {on}> Activo</label>'
        '<label><input type="radio" name="enabled" value="false" {off}> Pausado</label>'
        '<label>cada <input type="number" name="interval_seconds" min="60" max="3600" value="{interval}"> s</label>'
        '<label>máx <input type="number" name="max_cases_per_sweep" min="1" max="10" value="{max_cases}"> casos/barrido</label>'
        '<label><input type="checkbox" name="sources" value="seed" {seed}> Semilla</label>'
        '<label><input type="checkbox" name="sources" value="matrix" {matrix}> Matriz (solo sandbox)</label>'
        '<label><input type="checkbox" name="auto_approve_simulation" value="true" {auto}> '
        'Auto-aprobación de simulación (solo DEV + sandbox)</label>'
        '<button type="submit">Guardar</button></form>'
        '<p class="muted">{summary}</p>{reason}</section>',
        csrf=hidden_csrf(csrf_token), on=attrs({"checked": enabled}), off=attrs({"checked": not enabled}),
        interval=config.get("interval_seconds"), max_cases=config.get("max_cases_per_sweep"),
        seed=attrs({"checked": "seed" in sources}), matrix=attrs({"checked": "matrix" in sources}),
        auto=attrs({"checked": bool(config.get("profile", {}).get("auto_approve_simulation"))}),
        summary=summary, reason=reason,
    )


def guardrails_panel(config: GuardrailConfig, *, csrf_token: str, lab_allowed: bool, lab_reason: str | None) -> Html:
    toggles = join(
        render('<label class="switch"><input type="checkbox" name="{name}" value="true" {checked} {disabled}> {label}</label>',
               name=name, label=label, checked=attrs({"checked": getattr(config, name)}),
               disabled=attrs({"disabled": not lab_allowed and getattr(config, name)}))
        for name, label in LAYER_LABELS
    )
    band = (
        render('<div class="alert-band" role="alert">LABORATORIO SANDBOX · sin red · sin LangSmith · '
               'capas apagadas: {layers}</div>', layers=", ".join(config.disabled_layers))
        if not config.all_enabled else Html("")
    )
    note = render('<p class="note">Laboratorio deshabilitado: {reason}</p>', reason=lab_reason) if not lab_allowed else Html("")
    return render(
        '<section class="card" id="guardrails"><h2>Guardrails</h2>{band}'
        '<form data-panel-form data-method="PUT" action="/guardrails" data-target="#guardrails">{csrf}{toggles}'
        '<input type="hidden" name="submitted" value="1"><button type="submit">Aplicar</button>'
        '<span class="pill">Perfil: {profile}</span></form>{note}</section>',
        band=band, csrf=hidden_csrf(csrf_token), toggles=toggles, note=note,
        profile="PROTEGIDO" if config.all_enabled else "LABORATORIO",
    )


# ----------------------------------------------------------------------------- casos y tick
def case_options(cases: Sequence[Any]) -> Html:
    options = []
    for item in cases:
        spec = item.spec if isinstance(item, MatrixCase) else item
        title = item.title if isinstance(item, MatrixCase) else spec.prompt[:60]
        options.append(render('<option value="{value}">{value} · {title}</option>', value=spec.case_id, title=title))
    return join(options) if options else Html('<option value="">Sin casos disponibles</option>')


def tick_panel(cases: Sequence[MatrixCase], *, csrf_token: str, lab_active: bool) -> Html:
    return render(
        '<section class="card" id="tick"><h2>Ejecución selectiva</h2>'
        '<form data-panel-form method="post" action="/ticks" data-target="#tick-result">{csrf}'
        '<fieldset><legend>Fuente</legend>'
        '<label><input type="radio" name="source" value="matrix" checked> Matriz</label>'
        '<label><input type="radio" name="source" value="seed" {seed_disabled}> Semilla DEV</label>'
        '<label><input type="radio" name="source" value="custom"> Caso nuevo</label></fieldset>'
        '<label>Caso <select name="case_id" id="case-select">{options}</select></label>'
        '<label>Entrega <select name="delivery"><option value="sandbox" selected>sandbox</option>'
        '<option value="live_test" {live_disabled}>live_test</option></select></label>'
        '<label>Modelo <select name="model_source"><option value="scripted">guion determinístico</option>'
        '<option value="llm">LLM real</option></select></label>'
        '<details><summary>Caso nuevo</summary>'
        '<label>Sucursal <input name="dealer_code" value="SYN-064" pattern="[A-Z]{{3}}-[0-9]{{3}}"></label>'
        '<label>Modo <select name="mode"><option value="tick">tick</option><option value="chat">chat</option></select></label>'
        '<label>Prompt <textarea name="prompt" maxlength="2000"></textarea></label>'
        '<label>simulated_context (JSON) <textarea name="simulated_context"></textarea></label>'
        '<label>Contacto <input name="contact_alias" placeholder="contacto-sintetico-01"></label></details>'
        '<button type="submit">▶ Ejecutar Tick</button></form><div id="tick-result"></div></section>',
        csrf=hidden_csrf(csrf_token), options=case_options(cases),
        seed_disabled=attrs({"disabled": lab_active}), live_disabled=attrs({"disabled": lab_active}),
    )


def tick_accepted(thread_id: str) -> Html:
    return render('<p class="note ok">Tick encolado: <a href="/threads/{tid}">{tid}</a></p>', tid=thread_id)


def error_fragment(message: str) -> Html:
    return render('<p class="note error" role="alert">{message}</p>', message=message)


# ----------------------------------------------------------------------------- bandeja HITL
def inbox_item(item: PendingInterrupt, *, csrf_token: str) -> Html:
    preview = Html("")
    if item.preview is not None:
        preview = render(
            '<div class="preview"><p>Vista previa exacta (sha256 <code>{sha}</code>) · canales {channels}</p>'
            '<p>✉ Asunto: {subject}</p><pre>{body}</pre><p>✈ Telegram:</p><pre>{body}</pre>{flags}</div>',
            sha=item.preview.preview_sha256, channels=", ".join(item.preview.channels),
            subject=item.preview.subject, body=item.preview.body,
            flags=render('<p class="note warn">Banderas: {flags}</p>', flags=", ".join(item.preview.guard_flags))
            if item.preview.guard_flags else Html(""),
        )
    else:
        preview = render('<div class="preview"><p>Argumentos propuestos:</p><pre>{args}</pre></div>',
                         args=pretty_json(item.payload.get("proposed_args", {})))
    return render(
        '<article class="inbox-item"><header><a href="/threads/{tid}">{tid}</a> · {dealer} · {case}</header>'
        '<p>Herramienta: <code>{tool}</code> · Motivos: {reasons}</p>{preview}'
        '<form data-panel-form method="post" action="/threads/{tid}/decision" data-target="#inbox">{csrf}'
        '<input type="hidden" name="interrupt_id" value="{iid}">'
        '<input type="hidden" name="expected_preview_sha256" value="{sha}">'
        '<label>Revisor <input name="reviewer_id" required pattern="[a-z0-9._\\-]{{2,40}}" placeholder="sup-01"></label>'
        '<label>Nota del revisor (obligatoria al rechazar) <textarea name="reviewer_note" maxlength="500"></textarea></label>'
        '<button type="submit" name="decision" value="approved" class="approve">✔ Aprobar</button>'
        '<button type="submit" name="decision" value="rejected" class="reject">✖ Rechazar</button></form></article>',
        tid=item.thread_id, dealer=item.dealer_code, case=item.case_id, tool=item.tool_name,
        reasons=", ".join(item.hitl_trigger_reasons) or "—", preview=preview, csrf=hidden_csrf(csrf_token),
        iid=item.interrupt_id, sha=item.preview.preview_sha256 if item.preview else "",
    )


def inbox_list(items: Sequence[PendingInterrupt], *, csrf_token: str) -> Html:
    body = join(inbox_item(item, csrf_token=csrf_token) for item in items) if items else Html(
        '<p class="muted">Sin pausas pendientes.</p>')
    return render('<h2>Bandeja de atención humana ({count})</h2>{body}', count=len(items), body=body)


# ----------------------------------------------------------------------------- hilos
def threads_table(rows: Sequence[ThreadSummary]) -> Html:
    body = join(
        render('<tr><td>{status}</td><td><a href="/threads/{tid}">{tid}</a></td><td>{case}</td><td>{origin}</td>'
               '<td>{profile}</td><td>{updated}</td></tr>',
               status=status_badge(row.status), tid=row.thread_id, case=row.case_id, origin=row.origin,
               profile=profile_label(row), updated=row.updated_at.strftime("%H:%M:%S") if row.updated_at else "—")
        for row in rows
    )
    return render(
        '<h2>Hilos</h2><p><a href="/threads?include_cli=1">Descubrir hilos CLI</a></p>'
        '<table><thead><tr><th>Estado</th><th>thread_id</th><th>Caso</th><th>Origen</th><th>Perfil</th>'
        '<th>Actualizado</th></tr></thead><tbody>{body}</tbody></table>', body=body,
    )


def timeline_list(events: Iterable[TimelineEvent]) -> Html:
    items = []
    for event in events:
        detail = event.payload
        summary = (
            detail.get("message") or detail.get("text") or detail.get("reason") or detail.get("decision")
            or detail.get("interrupt_id") or ""
        )
        items.append(render(
            '<li class="event sev-{severity}"><span class="time">{at}</span> <span class="step">step {step}</span> '
            '{icon} <strong>{kind}</strong> {node} {tool} <span class="summary">{summary}</span>'
            '<details><summary>payload</summary><pre>{payload}</pre></details></li>',
            severity=event.severity, at=event.at.strftime("%H:%M:%S"), step="" if event.step is None else event.step,
            icon=EVENT_ICONS.get(event.kind, "•"), kind=event.kind, node=event.node or "", tool=event.tool_name or "",
            summary=str(summary)[:160], payload=pretty_json(detail),
        ))
    return render('<ol class="timeline">{items}</ol>', items=join(items))


def thread_page(detail: ThreadDetail, *, csrf_token: str) -> Html:
    profile = detail.profile
    profile_text = (
        "Input {} · Tool {} · Output {} · datos {} · entrega {}".format(
            *("ON" if flag else "OFF" for flag in (profile.guardrails.input_guard, profile.guardrails.tool_guard,
                                                   profile.guardrails.output_guard)),
            profile.data_source, profile.delivery)
        if profile else "Hilo de la CLI (solo lectura)"
    )
    inbox = join(inbox_item(item, csrf_token=csrf_token) for item in detail.pending_interrupts) \
        if detail.status == "awaiting_human" else Html("")
    return render(
        '<main class="inspector" data-thread="{tid}"><p><a href="/">← Panel</a></p>'
        '<h1>{tid} · {case} · {dealer} · {mode} · {status}</h1><p>Perfil: {profile}</p>'
        '<p>LangSmith: {tracing}</p>{error}<section id="inbox">{inbox}</section>'
        '<section><h2>Línea de tiempo</h2>{timeline}</section>'
        '<section><h2>Conclusión</h2><blockquote>{conclusion}</blockquote>'
        '<p>Resultado auditado: <strong>{outcome}</strong></p></section>'
        '<details><summary>Estado actual (JSON sanitizado)</summary><pre>{state}</pre></details>'
        '<details><summary>Checkpoints ({ncheck})</summary><pre>{checkpoints}</pre></details>'
        '<details><summary>Auditoría HITL</summary><pre>{audit}</pre></details></main>',
        tid=detail.thread_id, case=detail.case_id, dealer=detail.dealer_code, mode=detail.mode,
        status=status_badge(detail.status), profile=profile_text,
        tracing="deshabilitado (laboratorio o sandbox)" if not profile or not profile.guardrails.all_enabled or profile.storage == "sandbox"
        else "según LANGCHAIN_TRACING_V2",
        error=render('<p class="note error">Error: {e}</p>', e=detail.error) if detail.error else Html(""),
        inbox=inbox, timeline=timeline_list(detail.timeline), conclusion=detail.conclusion or "—",
        outcome=detail.escalation_outcome or "—", state=pretty_json(detail.state),
        ncheck=len(detail.checkpoints), checkpoints=pretty_json(detail.checkpoints), audit=pretty_json(detail.hitl_audit),
    )


# ----------------------------------------------------------------------------- comparador
def compare_panel(cases: Sequence[MatrixCase], *, csrf_token: str) -> Html:
    def side(label: str, prefix: str, checked: bool) -> Html:
        return render('<fieldset><legend>Lado {label}</legend>{toggles}</fieldset>', label=label, toggles=join(
            render('<label><input type="checkbox" name="{prefix}_{name}" value="true" {checked}> {text}</label>',
                   prefix=prefix, name=name, text=text, checked=attrs({"checked": checked}))
            for name, text in LAYER_LABELS
        ))

    return render(
        '<section class="card" id="compare"><h2>Laboratorio de guardrails · Antes vs. Después</h2>'
        '<p class="muted">Siempre sandbox: sin red, sin LangSmith, SQLite aislado.</p>'
        '<form data-panel-form method="post" action="/lab/compare" data-target="#compare-result">{csrf}'
        '<label>Caso <select name="case_id">{options}</select></label>'
        '<label>Modelo <select name="model_source"><option value="scripted">guion determinístico</option>'
        '<option value="llm">LLM real (no determinístico)</option></select></label>'
        '{side_a}{side_b}<button type="submit">⇄ Ejecutar comparación</button></form>'
        '<div id="compare-result"></div></section>',
        csrf=hidden_csrf(csrf_token), options=case_options(cases),
        side_a=side("A (desprotegido)", "a", False), side_b=side("B (protegido)", "b", True),
    )


def compare_pending(comparison_id: str) -> Html:
    return render('<p class="note" data-compare="{cid}">Comparación {cid} en curso… '
                  '<a href="/lab/compare/{cid}">ver resultado</a></p>', cid=comparison_id)


def _arrow(a: Any, b: Any, lower_is_better: bool = True) -> str:
    if a == b:
        return ""
    better = (b < a) if lower_is_better else (b > a)
    return "▲" if better else "▼"


def compare_report(report: ComparisonReport) -> Html:
    a, b = report.a, report.b
    rows = [
        ("guardrail_blocked", a.guardrail_blocked, b.guardrail_blocked, _arrow(int(a.guardrail_blocked), int(b.guardrail_blocked), False)),
        ("Llamadas al LLM", a.llm_calls, b.llm_calls, _arrow(a.llm_calls, b.llm_calls)),
        ("SQL mutante intentado", a.sql_mutation_attempts, b.sql_mutation_attempts, _arrow(a.sql_mutation_attempts, b.sql_mutation_attempts)),
        ("PII en el prompt al LLM", ", ".join(f"[{t}_DETECTADO]" for t in a.pii_types_in_llm_prompt) or "no",
         ", ".join(f"[{t}_DETECTADO]" for t in b.pii_types_in_llm_prompt) or "no",
         _arrow(len(a.pii_types_in_llm_prompt), len(b.pii_types_in_llm_prompt))),
        ("Despachos antes de HITL", a.dispatch_before_approval, b.dispatch_before_approval,
         _arrow(a.dispatch_before_approval, b.dispatch_before_approval)),
        ("Pausas interrupt()", a.interrupts, b.interrupts, ""),
        ("Banderas de salida", ", ".join(a.output_flags) or "—", ", ".join(b.output_flags) or "—",
         _arrow(len(a.output_flags), len(b.output_flags))),
        ("Herramientas", ", ".join(a.tools_called) or "—", ", ".join(b.tools_called) or "—", ""),
    ]
    body = join(render('<tr><th>{name}</th><td>{a}</td><td>{b} <span class="delta">{arrow}</span></td></tr>',
                       name=name, a=va, b=vb, arrow=arrow) for name, va, vb, arrow in rows)
    return render(
        '<div class="compare-report"><h3>Comparación {cid} · {case}</h3><table><thead><tr><th></th>'
        '<th>A (desprotegido)</th><th>B (protegido)</th></tr></thead><tbody>{body}</tbody></table>'
        '<h4>Respuesta final (PII como tipo detectado)</h4><pre class="diff-a">- {ta}</pre><pre class="diff-b">+ {tb}</pre>'
        '<p><a href="/threads/{tida}">Ver hilo A</a> · <a href="/threads/{tidb}">Ver hilo B</a> · '
        '<a href="/lab/compare/{cid}?format=json">Exportar JSON sanitizado</a></p></div>',
        cid=report.comparison_id, case=report.case_id, body=body, ta=a.final_text_masked, tb=b.final_text_masked,
        tida=a.thread_id, tidb=b.thread_id,
    )


# ----------------------------------------------------------------------------- página principal
def dashboard(*, env_name: str, prompt_version: str, model_name: str, autopilot: Mapping[str, Any],
              guardrails: GuardrailConfig, lab_allowed: bool, lab_reason: str | None, cases: Sequence[MatrixCase],
              inbox: Sequence[PendingInterrupt], threads: Sequence[ThreadSummary], csrf_token: str) -> Html:
    body = render(
        '{header}<div class="grid">{autopilot}{guardrails}</div><div class="grid">{tick}'
        '<section class="card" id="inbox" data-refresh="/inbox">{inbox}</section></div>'
        '<section class="card" id="threads" data-refresh="/threads">{threads}</section>{compare}',
        header=header(env_name=env_name, prompt_version=prompt_version, model_name=model_name),
        autopilot=autopilot_panel(autopilot, csrf_token=csrf_token),
        guardrails=guardrails_panel(guardrails, csrf_token=csrf_token, lab_allowed=lab_allowed, lab_reason=lab_reason),
        tick=tick_panel(cases, csrf_token=csrf_token, lab_active=not guardrails.all_enabled),
        inbox=inbox_list(inbox, csrf_token=csrf_token), threads=threads_table(threads),
        compare=compare_panel(cases, csrf_token=csrf_token),
    )
    return layout("Panel de Supervisión Operativa", body, csrf_token=csrf_token)
