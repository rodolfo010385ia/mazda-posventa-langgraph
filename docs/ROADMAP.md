# Hoja de ruta y pendientes (`ROADMAP` / `TO DO`)

## Objetivo general
Construir y validar un **Agente Ambiental de Supervisión Operativa y Escalamiento Posventa** en Python (**LangGraph + MCP + LangSmith**) que complemente a `mazda-posventa-agent` respetando la separación estricta `DEV -> TEST`, privilegios mínimos y entrega reproducible.

---

## Estado por fases

### Fase 0 — Preparación del repositorio, entorno y control de versiones
- [x] Definir repositorio independiente (`https://github.com/rodolfo010385ia/mazda-posventa-langgraph.git`) y estructura modular base.
- [x] Crear `AGENTS.md`, `Memory.md`, `.gitignore`, `.env.example`, `README.md` y bitácoras iniciales.
- [x] Inicializar/verificar `git` local vinculado a `origin` y realizar commit inicial limpio en `main` (`1a3fd10`, publicado en `origin/main`, sin secretos).
- [x] Instalar Python `3.12` (`3.12.16` `x86_64`) en macOS Intel y crear `.venv` dedicado para `python -m pip install -r requirements.txt` + imagen `python:3.12-slim` (`linux/amd64`) validada en Docker Desktop.
- [x] Verificar acceso a `npx` / `@modelcontextprotocol/server-postgres` (fijada versión exacta `@modelcontextprotocol/server-postgres@0.6.2`).

### Fase 1 — Alcance, diseño del grafo y contrato con `mazda-posventa-agent`
- [x] Formalizar en `docs/arquitectura/DISENO_FASE1.md` las 3 tareas verificables, exclusiones, requisitos funcionales/no funcionales y lista de acciones HITL.
- [x] Diseñar y validar el esquema mínimo `MazdaAgentState` (`TypedDict` + `add_messages`), las 4 herramientas, nodos, rutinas (`auditoria` vs. `escalamiento`), `interrupt()` y condición de paro (`END` + `recursion_limit=8`).
- [ ] Aplicar `DCR-001` en el repo hermano `mazda-posventa-agent` (rama `feature/mcp-readonly-role`, solo `DEV` local `127.0.0.1:54322`) para crear el rol PostgreSQL de privilegios mínimos `SELECT`.
- [x] Definir en `docs/arquitectura/DISENO_FASE1.md` el contrato del seed sintético portable (`--profile standalone`, puerto `127.0.0.1:54332`) para que cualquier evaluador ejecute el `README.md` desde cero.

### Fase 2 — Implementación modular del agente (`src/agent/` y `main.py`)
- [x] `config/`: `settings.py` (Pydantic Settings desde `.env` con bloqueo de aislamiento `DEV`) y `llm.py` (fábrica `Gemini Flash` gratuita / respaldo `Groq`, `temperature=0`).
- [x] `prompts/`: `system_prompts.py` (dinámico por modo `chat` / `tick` y rutina `auditoria` / `escalamiento`, sin referencias académicas).
- [x] `memory/`: `sqlite_memory.py` (`SqliteSaver` en `data/checkpoints.db` + `SqliteLongTermStore(BaseStore)` persistente en `data/long_term_store.db`).
- [x] `tools/`:
  - `schemas.py` (contratos Pydantic v2 estrictos de las 4 herramientas).
  - `health_rules.py` (herramienta propia `evaluar_salud_taller`: umbrales `>= 95 %`, `< 50 %`, críticos, SLA 45 min).
  - `mcp_postgres.py` (cliente MCP vía `langchain-mcp-adapters`, solo `SELECT`, sanitización de errores).
  - `external_ops.py` (`consultar_estado_operativo_api` hacia FastAPI `DEV` + acción `enviar_alerta_escalamiento` SMTP/Slack con reintentos, timeout y manejo `503`).
- [x] `guardrails/`: `input_guard.py` (anti-inyección y enmascaramiento PII antes de LLM/LangSmith) y `tool_guard.py` (`GuardedToolNode` con *allowlist*, bloqueo SQL no-`SELECT` e `interrupt()`).
- [x] `graph/`: `state.py`, `nodes.py`, `workflow.py` + exportación verificada `docs/architecture.mmd` (`draw_mermaid()`).
- [x] `main.py`: CLI con modos `--mode chat`, `--mode tick`, `--thread-id`, `--resume`, `--decision` y `--export-graph` (compatible con Cloud Run Jobs).
- [x] Fijar versiones exactas (`==`, 73 paquetes) en `requirements.txt` y validar instalación limpia desde cero dentro de `Dockerfile` (`python:3.12-slim`, `linux/amd64`).

### Fase 3 — Contenedores, `DEV` local y ruta controlada hacia `TEST`
- [x] Certificar `Dockerfile` (`python:3.12-slim`, `linux/amd64`) y `infra/docker-compose.dev.yml` en `DEV` con Postgres semilla. `FEAT-INT` obtuvo 349 pruebas verdes en macOS y Docker, y lecturas vivas MCP en `54332` con `mcp_readonly`.
- [x] Documentar el [protocolo de promoción DEV → TEST](arquitectura/PROTOCOLO_PROMOCION_TEST_GCP.md) con digest inmutable, versiones de secretos, persistencia SQLite, respaldo, verificación y reversa. Promoción pendiente de autorización explícita.

### Fase 4 — Pruebas sistemáticas e instrumentación en LangSmith
- [ ] Redactar matriz previa de 9 casos en `tests/test_agent_suite.py` (3 normales, 3 límite reales, 3 error) + prueba de recuperación de `thread_id` tras reinicio.
- [ ] Ejecutar pruebas unitarias e integración en `DEV` local y capturar trazas en LangSmith con etiquetas (`normal`, `limite`, `error`) y metadatos (`dealer_code`, `case_id`, `mode`).
- [ ] Provocar, trazar, corregir y re-verificar 1 fallo real documentado (p. ej. ambigüedad de *docstring* al elegir herramienta).

### Fase 5 — Gobernanza, riesgos y evaluación comparativa de guardrails
- [ ] Documentar matriz de 3 riesgos (prevención, detección, recuperación, responsable y riesgo residual).
- [ ] Ejecutar *dataset* curado (incluyendo ataques de *prompt injection* / *jailbreak* y pruebas de falsos positivos) en LangSmith **antes y después** de activar guardrails en código.

### Fase 6 — Evidencias y paquete académico (`docs/academic/` y `evidence/`)
- [ ] Organizar capturas numeradas y sanitizadas (sin llaves ni PII) en `evidence/`.
- [ ] Completar entregables de reporte, matriz de cumplimiento y guion de demostración (5–7 min totales; 3–4 min de demo en vivo) en `docs/academic/`.

---

## Reglas transversales permanentes
- Solo datos sintéticos; ocultar llaves, tokens, correos y datos personales en código, logs y capturas.
- Nunca trabajar directo en `main` ni apuntar a `TEST`/`PROD` sin autorización explícita.
- Mantener `src/agent/` limpio de referencias académicas.
