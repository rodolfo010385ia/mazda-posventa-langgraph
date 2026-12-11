# Memory.md — Relevo compartido y Semáforo Multi-Agente (`mazda-posventa-langgraph`)

## 1. Cabecera Global de Sincronización (mantenida por Orquestador / Integrador)
- **Fecha y entrega:** 2026-12-10 · apertura de **Ola v3** (`docs/propuesta-panel-control` -> `main`, base `e45fe70`).
- **Base estable en `main`:** `FEAT-00`..`FEAT-06` + `FEAT-INT` en `[✓]` con `383 passed` (`0` warnings), trazas vivas `c3a197d9` ya emitidas a LangSmith y 14 capturas locales preservadas en disco.
- **Ola v3 aprobada (`docs/arquitectura/PROPUESTA_PANEL_CONTROL_HITL.md`):** Panel Web `FastAPI + Jinja2 + HTMX + SSE` (`127.0.0.1:8765`), Piloto Automático (`seed` + `matrix`), Tick por caso, Inspector de hilos, Laboratorio de 3 switches de Guardrails con 5 candados (`data/sandbox/*.db`) y notificación dual realista **Yahoo SMTP (`465 SSL` / `587 STARTTLS`) + Telegram Bot API** + suite `@pytest.mark.live_e2e` (sin contenedor `mailpit`).

## 2. Tabla Semáforo por Feature (cada agente edita SOLO su propia fila)
> Estados: `[ ]` Pendiente · `[~]` En desarrollo · `[!]` Bloqueado · `[x]` Unit+Functional OK (listo para `FEAT-INT`) · `[✓]` Integrado E2E en `main`

| Feature | Rama Asignada | Estado | Última Evidencia `pytest` / Notas de Contexto |
| :--- | :--- | :---: | :--- |
| **`FEAT-00`..`FEAT-INT`** | *(Ola v1–v2 cerrada en `e45fe70`)* | `[✓]` | `383 passed` (`macOS x86_64` y Docker `linux/amd64`), 9/9 casos E2E, eval 40 casos, higiene `[]` y trazas vivas `c3a197d9` en LangSmith. |
| **`FEAT-07`** | `feature/feat-07-panel-contracts` | `[x]` | 2026-12-10, base `9011440`. Contratos v3, configuración SMTP/Telegram y selección `live_e2e`. `.venv/bin/python -m pytest -q` en DEV offline: `486 passed`, cero advertencias, higiene `[]`. Capturas locales preservadas. Siguiente: FEAT-08/09/10. E2E real pendiente de FEAT-INT-2, TEST sin uso. |
| **`FEAT-08`** | `feature/feat-08-guardrail-lab` | `[x]` | 2026-12-10, base `9fbd8ab`. Política DEV, herramientas sandbox, guion A/B y revisión HITL con hash. `.venv/bin/python -m pytest -q` en DEV offline: `521 passed in 21.93s`, cero advertencias. Dobles legados etiquetados con autorización. Capturas locales preservadas. Siguiente: ensamblaje y `live_e2e` en FEAT-INT-2. TEST y PROD sin uso. |
| **`FEAT-09`** | `feature/feat-09-dual-notification` | `[x]` | 2026-12-10, base `df609cb`. Vista previa, Yahoo SMTP 465/587, Telegram y registro idempotente por canal. DEV offline: `.venv/bin/python -m pytest -q` → `568 passed in 15.73s` (47 nuevas), cero advertencias, higiene `[]`. Capturas locales preservadas. Pendiente en FEAT-INT-2: registro HITL en el grafo y `live_e2e` DEV. TEST y PROD sin ejecutar. |
| **`FEAT-10`** | `feature/feat-10-control-panel` | `[x]` | 2026-12-10, base `9f9db47`. Panel A-lite (Starlette + SSE, plantillas con escape obligatorio), runtime con lease, piloto en pausa, Inspector, comparador y semilla 54322/54332. DEV offline: `.venv/bin/python -m pytest -q` → `599 passed in 18.70s` (31 nuevas), cero advertencias, higiene `[]`. Pendiente en FEAT-INT-2: cableado por capa, pins/Compose y `live_e2e`. TEST y PROD sin uso. |
| **`FEAT-INT-2`** | `feature/feat-int-2-panel-assembly` | `[ ]` | Ensamblaje granular en `nodes.py`/`workflow.py`, registro atómico 7.ª herramienta (`PROMPT_VERSION="2.1.0"`), pins `requirements.txt` y suite `live_e2e`. |

## 3. Siguiente paso concreto
1. Ejecutar **`FEAT-07`** (`feature/feat-07-panel-contracts`) para congelar contratos v3 antes de abrir `FEAT-08`, `FEAT-09` y `FEAT-10` (mientras en paralelo avanza `DCR-001` en `mazda-posventa-agent`).
