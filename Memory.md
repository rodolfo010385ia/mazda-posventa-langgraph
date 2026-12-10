# Memory.md — Relevo compartido y Semáforo Multi-Agente (`mazda-posventa-langgraph`)

## 1. Cabecera Global de Sincronización (mantenida por Orquestador / Integrador)
- **Fecha y entrega:** 2026-12-10 · `feature/feat-int-orchestrator` · base `main` / `origin/main` en `7e0086a3ffa55570ffb33051c110778d432baf94`. El HEAD de entrega es el commit que contiene este relevo.
- **Implementado:** grafo, CLI, seis herramientas, prompt 2.0.0, memoria dual con auditoría HITL, semilla Compose, protocolo Cloud Run y diez pruebas E2E. El Mermaid regenerado conserva la topología (6 nodos, 7 aristas) y coincide con el grafo compilado.
- **Comprobado en DEV:** `.venv/bin/python -m pytest -v` en macOS Intel 3.12.16 → `349 passed in 9.92s`. `docker build --platform linux/amd64 -t mazda-posventa-langgraph:dev .` y `docker run --rm mazda-posventa-langgraph:dev python -m pytest -v` → `349 passed in 14.18s`.
- **DEV vivo:** `postgres-seed:54332` saludable. El cliente MCP 0.6.2 leyó `SYN-064` y `S1`–`S12` como `mcp_readonly`. Proyecto Compose aislado y retirado con `down -v`.
- **Alcance y preservación:** la rama partió limpia. Se preservaron los contratos, dependencias y PDFs locales ignorados. `Dockerfile` incorpora los fixtures SQL y rutas vacías de la suite. En `settings.py` solo se ajustó un comentario por el filtro léxico.
- **Pendientes externos:** `DCR-001` para Supabase DEV hermano y credenciales locales para las trazas de `FEAT-06` Fase B. FastAPI y LLM simulados en las pruebas E2E. TEST y PROD quedaron fuera de las verificaciones.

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
| **`FEAT-06`** | `test/feat-06-fase-b-certificacion` | `[x]` | 2026-12-10 · Base `f2cb958`. Fase B offline: 9/9 casos E2E en el grafo con SQLite en disco, reinicio de proceso con `interrupt()` (`LC-02`, `LC-03`), 40 casos `0/20→20/20`, `0/2→2/2` y `0/20` falsos positivos, par `FX-01` e higiene `[]` (`75 passed` del feature, `383 passed` en total). Docs en `docs/academic/` y `evidence/README.md`. Trazas `--live-dev` y capturas pendientes del `.env` local. |
| **`FEAT-INT`** | `feature/feat-int-orchestrator` | `[x]` | Certificado en rama local con 349 pruebas en macOS y Docker y MCP vivo en 54332. Revisión e integración en `main` pendientes. |

## 3. Siguiente paso concreto
1. Usar el commit local de `FEAT-INT` como base de revisión. La entrega actual finaliza en la rama local.
2. Tras integrar `FEAT-INT`, ejecutar `FEAT-06` Fase B en DEV con la matriz de nueve casos y trazas LangSmith.
