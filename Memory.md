# Memory.md — Relevo compartido (`mazda-posventa-langgraph`)

## Estado vigente: 2026-12-10 (Fase 2 implementada y comprobada en `.venv` y Docker `linux/amd64`)
- **Rama y Git:** PR `#1` de Fase 1 integrado en `main` (`e60f066`). Trabajo actual en rama `feature/fase2-core-agent`.
- **Implementado en Fase 2:**
  - `.venv` local creado con `cpython-3.12.16-macos-x86_64` y `requirements.txt` fijado con 73 versiones exactas (`==`) instalables con `python -m pip install -r requirements.txt`.
  - `.dockerignore` estricto y `Dockerfile` (`python:3.12-slim`, `linux/amd64`) listos para paridad con Google Cloud Run (`TEST` futuro).
  - `src/agent/`: `config/{settings.py,llm.py}` (con bloqueo `validate_dev_isolation` en `ENV_NAME=dev`), `prompts/system_prompts.py` (cero referencias académicas), `memory/sqlite_memory.py` (`SqliteSaver` + `SqliteLongTermStore(BaseStore)`), `tools/{schemas.py,health_rules.py,mcp_postgres.py,external_ops.py}` (4 herramientas), `guardrails/{input_guard.py,tool_guard.py}` (máscara PII, anti-inyección, validador SQL `SELECT`, *allowlist* e `interrupt()`), `graph/{state.py,nodes.py,workflow.py}`, `main.py`, `docs/architecture.mmd` y `tests/test_fase2_core.py`.
- **Comprobado con comandos reales (`DEV` local):**
  - `.venv/bin/python main.py --export-graph` -> generó `docs/architecture.mmd`.
  - `.venv/bin/python -m pytest -v` (`darwin`, `Python 3.12.16`) -> **`7 passed in 3.89s`**.
  - `docker build --platform linux/amd64 -t mazda-posventa-langgraph:dev .` -> compilación limpia desde cero (`pip install -r requirements.txt` en `35.3s`, contexto `205 KB`).
  - `docker run --rm mazda-posventa-langgraph:dev python -m pytest -v` (`linux/amd64`, `Python 3.12.16`) -> **`7 passed in 3.05s`**.
- **No ejecutado / Bloqueos / Estado `DEV` y `TEST`:**
  - `TEST` (local `56322`/`5679` y Google Cloud): intacto y bloqueado por código mientras `ENV_NAME=dev`.
  - `DEV` real con LLM/MCP vivo: falta crear `.env` local con `GEMINI_API_KEY` / `LANGCHAIN_API_KEY` y aplicar `DCR-001` en `mazda-posventa-agent` (`127.0.0.1:54322`) o levantar `postgres-seed` (`54332`, Fase 3).
- **Siguiente paso concreto:**
  1. Integrar PR de `feature/fase2-core-agent` hacia `main`.
  2. Abrir rama de **Fase 3** (`infra/fase3-docker-dev-y-protocolo-test`) para completar `postgres-seed` en `infra/docker-compose.dev.yml`, probar conexión MCP `SELECT` real en `DEV` y documentar el protocolo formal `DEV -> TEST` para Google Cloud.
