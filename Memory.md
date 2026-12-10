# Memory.md — Relevo compartido y Semáforo Multi-Agente (`mazda-posventa-langgraph`)

## 1. Cabecera Global de Sincronización (mantenida por Orquestador / Integrador)
- **Fecha y entrega:** 2026-12-10 · cierre de `test/feat-06-fase-b-certificacion` hacia `main` (base `f2cb958`).
- **Implementado y ensamblado:** grafo completo con 6 herramientas, prompt `2.0.0`, guardrails en 3 capas (`input`/`tool`/`output`), memoria dual SQLite con auditoría HITL, semilla PostgreSQL `54332`, protocolo Cloud Run `TEST`, suite E2E de 9 casos (`NC-01..03`, `LC-01..03`, `EC-01..03`), CLI LangSmith `--offline-summary | --live-dev` y reportes en `docs/academic/` + `evidence/README.md`.
- **Comprobado en DEV:** `.venv/bin/python -m pytest -q` → `383 passed` (`0` warnings, `macOS Intel x86_64`, Python `3.12.16`); `--offline-summary` → `9/9` casos conformes y evaluación de 40 casos (`0/20→20/20` ataques, `0/2→2/2` PII, `0/20` falsos positivos); `scan_repository_hygiene` → `[]`; Docker `linux/amd64` y MCP vivo `54332` verificados en `FEAT-INT`.
- **Pendientes externos (manuales con credenciales locales):** cargar `.env` fuera de Git para ejecutar `.venv/bin/python -m tests.suite.langsmith_runner --live-dev` y tomar capturas `evidence/01–14`; aplicar `DCR-001` en `mazda-posventa-agent` (`DEV:54322`). `TEST` y `PROD` intactos.

## 2. Tabla Semáforo por Feature (cada agente edita SOLO su propia fila)
> Estados: `[ ]` Pendiente · `[~]` En desarrollo · `[!]` Bloqueado · `[x]` Unit+Functional OK (listo para `FEAT-INT`) · `[✓]` Integrado E2E en `main`

| Feature | Rama Asignada | Estado | Última Evidencia `pytest` / Notas de Contexto |
| :--- | :--- | :---: | :--- |
| **`FEAT-00`** | `feature/feat-00-contracts` | `[✓]` | Contratos `MazdaAgentState`, `schemas.py` (`S1`-`S12` + FastAPI idempotente), `settings.py` y `pytest.ini` congelados en `main` (PR `#4`, `70 passed`). |
| **`FEAT-01`** | `feature/feat-01-sqlite-memory` | `[✓]` | Memoria dual SQLite con auditoría HITL, dedup multi-tick y seed SQL `54332` montado y validado vía MCP vivo en `main` (PR `#5` + PR `#11`). |
| **`FEAT-02`** | `feature/feat-02-catalog-rules` | `[✓]` | `catalog_rules.py` (`S1`-`S12`, 45m, >120m, frenos/dir, <50%/>=95%) y `health_rules.py` integrados en `main` (PR `#6` + PR `#11`). |
| **`FEAT-03`** | `feature/feat-03-connectors` | `[✓]` | `fastapi_client.py` idempotente, `external_ops.py` y `mcp_postgres.py` (`timeout=15.0s`, redacción URIs) integrados en `main` (PR `#7` + PR `#11`). |
| **`FEAT-04`** | `feature/feat-04-guardrails` | `[✓]` | `input_guard.py` (`TC-04` + PII), `tool_guard.py` (6 tools + 4 motivos HITL) y `output_guard.py` integrados en `main` (PR `#8` + PR `#11`). |
| **`FEAT-05`** | `feature/feat-05-prompts-llm` | `[✓]` | `PROMPT_VERSION = "2.0.0"` y `describe_active_model` integrados con `nodes.py` y `main.py` en `main` (PR `#9` + PR `#11`). |
| **`FEAT-06`** | `test/feat-06-fase-b-certificacion` | `[✓]` | 9/9 casos E2E con SQLite en disco + reinicio `interrupt()`, eval 40 casos, CLI `--offline-summary`/`--live-dev` y `docs/academic/` (`383 passed`, higiene `[]`). Trazas vivas pendientes de `.env`. |
| **`FEAT-INT`** | `feature/feat-int-orchestrator` | `[✓]` | Grafo, CLI, semilla Compose `54332` (MCP vivo), protocolo Cloud Run `TEST`, Docker `linux/amd64` y suite E2E integrados en `main` (PR `#11`). |

## 3. Siguiente paso concreto
1. Copiar `.env.example` a `.env` local (fuera de Git) con `LANGCHAIN_API_KEY` y `GEMINI_API_KEY`/`GROQ_API_KEY`, ejecutar `.venv/bin/python -m tests.suite.langsmith_runner --live-dev` y capturar `evidence/01–14` siguiendo `evidence/README.md` y `docs/academic/GUION_DEMO_5_7_MIN.md`.
