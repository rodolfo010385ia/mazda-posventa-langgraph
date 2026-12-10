# Memory.md — Relevo compartido y Semáforo Multi-Agente (`mazda-posventa-langgraph`)

## 1. Cabecera Global de Sincronización (mantenida por Orquestador / Integrador)
- **Fecha y rama base:** 2026-12-10 · `main` con **`FEAT-00` (`[✓]`)**, **`FEAT-01`..`FEAT-05` (`[x]`)** y **`FEAT-06 Fase A` (`[~]`)** integrados (PR `#10`, `339 passed`).
- **Entorno verificado:** `.venv` local en `Python 3.12.16` (`x86_64`) + imagen Docker `mazda-posventa-langgraph:dev` (`python:3.12-slim`, `linux/amd64`) con 73 paquetes fijados (`==`) en `requirements.txt`.
- **Línea base comprobada en `main` (`1341293`):**
  - Núcleo Fase 2 operativo (`src/agent/` + `main.py` + `docs/architecture.mmd`).
  - `.venv/bin/python -m pytest -v` (`darwin`, `3.12.16`) -> `7 passed in 3.89s` (`tests/test_fase2_core.py`).
  - `docker run --rm mazda-posventa-langgraph:dev python -m pytest -v` (`linux/amd64`) -> `7 passed in 3.05s`.
  - 4 PDFs locales de referencia preservados en `docs/academic/` y excluidos de Git en `.gitignore`.
- **Estado de ambientes y bloqueos transversales:**
  - `TEST` (local `56322`/`5679` y Google Cloud): intacto y bloqueado por código mientras `ENV_NAME=dev`.
  - `DEV` vivo: pendiente `.env` local (`GEMINI_API_KEY` / `LANGCHAIN_API_KEY`) y `DCR-001` en `mazda-posventa-agent` (`54322`), mitigado con `postgres-seed` portable (`127.0.0.1:54332`) en `FEAT-01` + `FEAT-INT`.

## 2. Tabla Semáforo por Feature (cada agente edita SOLO su propia fila)
> Estados: `[ ]` Pendiente · `[~]` En desarrollo · `[!]` Bloqueado · `[x]` Unit+Functional OK (listo para `FEAT-INT`) · `[✓]` Integrado E2E en `main`

| Feature | Rama Asignada | Estado | Última Evidencia `pytest` / Notas de Contexto |
| :--- | :--- | :---: | :--- |
| **`FEAT-00`** | `feature/feat-00-contracts` | `[✓]` | Contratos `MazdaAgentState`, `schemas.py` (`S1`-`S12` + FastAPI idempotente), `settings.py` y `pytest.ini` congelados en `main` (`70 passed in 2.90s`). |
| **`FEAT-01`** | `feature/feat-01-sqlite-memory` | `[x]` | Auditoría HITL, dedup multi-tick, `MemoryPersistenceError` y seed `54332` (`88 passed in 5.27s`). SQL sin ejecutar en PostgreSQL real. |
| **`FEAT-02`** | `feature/feat-02-catalog-rules` | `[x]` | `catalog_rules.py` (`S1`-`S12`, 45m, >120m, frenos/dir, <50%/95%) y `health_rules.py` armonizado (`124 passed in 6.00s`, 36 de `FEAT-02`). |
| **`FEAT-03`** | `feature/feat-03-connectors` | `[x]` | `fastapi_client.py` idempotente y MCP con timeout/redacción (`160 passed in 5.97s`, solo mocks). `FEAT-INT`: `registrar_accion_operativa_api` requiere allowlist **y** HITL en `tool_guard.py`. |
| **`FEAT-04`** | `feature/feat-04-guardrails` | `[x]` | 2026-12-10 · Base `45424d0`. TC-04, PII, seis herramientas, cuatro motivos HITL y guardrail de salida. DEV local simulado: `100 passed in 1.04s` del feature, `260 passed in 6.64s` en suite completa. Próximo: conexión al grafo por `FEAT-INT`. |
| **`FEAT-05`** | `feature/feat-05-prompts-llm` | `[x]` | `PROMPT_VERSION = "2.0.0"`, `hitl_trigger_reasons`, PII mask, 6 herramientas desambiguadas y `describe_active_model` sin secretos (`38 passed` del feature; `298 passed in 7.54s` en suite completa, offline). |
| **`FEAT-06`** | `test/feat-06-langsmith-suite` | `[~]` | 2026-12-10 · Base `b09712d`. Fase A verificada en DEV local sin red (`41 passed` del feature, `339 passed` en total, cero advertencias). Matriz de 9 casos y evaluación de 40 casos (100 % de neutralización y protección PII, 0 % de falsos positivos con controles activos). Fase B y trazas vivas pendientes de `FEAT-INT`. |
| **`FEAT-INT`** | `feature/feat-int-orchestrator` | `[ ]` | Grafo v1 en `main`; espera `[x]` de `FEAT-00`..`FEAT-05` para ensamblar E2E y compose `54332`. |

## 3. Siguiente paso concreto
1. **`FEAT-00`..`FEAT-05` + `FEAT-06 Fase A` integrados en `main` (`339 passed`)**.
2. Ejecutar **`FEAT-INT`** en rama `feature/feat-int-orchestrator` (`nodes.py`, `workflow.py`, `main.py`, `docker-compose.dev.yml` `54332`, `docs/architecture.mmd`, `PROTOCOLO_PROMOCION_TEST_GCP.md` y `tests/e2e/test_integrated_graph.py`).
