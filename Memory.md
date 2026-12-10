# Memory.md — Relevo compartido y Semáforo Multi-Agente (`mazda-posventa-langgraph`)

## 1. Cabecera Global de Sincronización (mantenida por Orquestador / Integrador)
- **Fecha y rama base:** 2026-12-10 · `main` estable en `1341293` · Arquitectura paralela definida en rama `docs/arquitectura-multi-dev-features`.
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
| **`FEAT-00`** | `feature/feat-00-contracts` | `[x]` | 2026-12-10 · Base `854f775` · Estado, esquemas, configuración y `.env.example` extendidos; pruebas unitarias y funcionales nuevas. `69 passed in 3.43s` en local con `importlib` (comando en `todo.md`). `DEV` vivo pendiente; `TEST` intacto. Siguiente paso: auditoría de `FEAT-INT`. |
| **`FEAT-01`** | `feature/feat-01-sqlite-memory` | `[ ]` | Base SQLite WAL en `main`; falta bitácora HITL, dedup multi-tick y seed SQL `54332`. |
| **`FEAT-02`** | `feature/feat-02-catalog-rules` | `[ ]` | `health_rules.py` v1 en `main`; falta `catalog_rules.py` (`S1`-`S12`, 45m, >120m, frenos/dir). |
| **`FEAT-03`** | `feature/feat-03-connectors` | `[ ]` | MCP y API v1 en `main`; falta `fastapi_client.py` con `Idempotency-Key` y tests `MockTransport`. |
| **`FEAT-04`** | `feature/feat-04-guardrails` | `[ ]` | Guardrails v1 en `main`; falta `TC-04` ampliado, 4 triggers HITL, `output_guard.py` y switch eval. |
| **`FEAT-05`** | `feature/feat-05-prompts-llm` | `[ ]` | Prompts/LLM v1 en `main`; falta `PROMPT_VERSION`, desambiguación de catálogo y `describe_active_model`. |
| **`FEAT-06`** | `test/feat-06-langsmith-suite` | `[ ]` | Pendiente Fase A (datasets 9 casos + arnés) y Fase B (trazas LangSmith + antes/después + reporte). |
| **`FEAT-INT`** | `feature/feat-int-orchestrator` | `[ ]` | Grafo v1 en `main`; espera `[x]` de `FEAT-00`..`FEAT-05` para ensamblar E2E y compose `54332`. |

## 3. Siguiente paso concreto
1. Revisar e integrar `features.md`, `todo.md` y `AGENTS.md` en `main` vía PR.
2. Ejecutar primero **`FEAT-00`** y fusionarlo en `main` para congelar `state.py` y `schemas.py`; enseguida lanzar en paralelo **`FEAT-01`..`FEAT-05`** (y Fase A de `FEAT-06`).
