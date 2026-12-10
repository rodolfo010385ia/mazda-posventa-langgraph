# Hoja de ruta y pendientes (`ROADMAP` / `TO DO`)

## Objetivo general
Construir y validar un **Agente Ambiental de Supervisión Operativa y Escalamiento Posventa** en Python (**LangGraph + MCP + LangSmith**) que complemente a `mazda-posventa-agent` respetando la separación estricta `DEV -> TEST`, privilegios mínimos y entrega reproducible.

---

## Estado por fases

### Fase 0 — Preparación del repositorio, entorno y control de versiones
- [x] Definir repositorio independiente (`https://github.com/rodolfo010385ia/mazda-posventa-langgraph.git`) y estructura modular base.
- [x] Crear `AGENTS.md`, `Memory.md`, `.gitignore`, `.env.example`, `README.md` y bitácoras iniciales.
- [x] Inicializar/verificar `git` local vinculado a `origin` y realizar commit inicial limpio en `main` (sin secretos).
- [ ] Instalar Python `3.12` en macOS Intel (`x86_64`) y crear `.venv` dedicado (evitando Python `3.15.2`).
- [ ] Verificar acceso a `npx` / `@modelcontextprotocol/server-postgres` (fijar versión exacta).

### Fase 1 — Alcance, diseño del grafo y contrato con `mazda-posventa-agent`
- [ ] Formalizar en `docs/arquitectura/` las 3 tareas verificables, exclusiones, requisitos funcionales/no funcionales y lista de acciones HITL.
- [ ] Diseñar y validar el esquema mínimo `MazdaAgentState` (`TypedDict` + `add_messages`), nodos, rutinas (`auditoria` vs. `escalamiento`), `interrupt()` y condición de paro (`END` + `recursion_limit=8`).
- [ ] Aplicar `DCR-001` en el repo hermano `mazda-posventa-agent` (rama `feature/mcp-readonly-role`, solo `DEV` local) para crear el rol PostgreSQL de privilegios mínimos `SELECT`.
- [ ] Definir el seed sintético portable opcional para que cualquier evaluador pueda ejecutar el `README.md` desde cero sin depender de toda la pila Docker de Unidad 3.

### Fase 2 — Implementación modular del agente (`src/agent/` y `main.py`)
- [ ] `config/`: `settings.py` (Pydantic Settings desde `.env`) y `llm.py` (fábrica `Gemini Flash` gratuita / respaldo `Groq`, `temperature=0`).
- [ ] `prompts/`: `system_prompts.py` (dinámico por modo `chat` / `tick`, sin referencias académicas).
- [ ] `memory/`: `sqlite_memory.py` (`SqliteSaver` en `data/checkpoints.db` + `BaseStore` persistente en `data/long_term_store.db`).
- [ ] `tools/`:
  - `schemas.py` (contratos Pydantic v2 estrictos).
  - `health_rules.py` (herramienta propia `evaluar_salud_taller`: umbrales `>= 95 %`, `< 50 %`, críticos, SLA 45 min).
  - `mcp_postgres.py` (cliente MCP vía `langchain-mcp-adapters`, solo `SELECT`).
  - `external_ops.py` (lectura FastAPI `DEV` + acción `enviar_alerta_escalamiento` SMTP/Slack con reintentos, timeout y manejo `503`).
- [ ] `guardrails/`: `input_guard.py` (anti-inyección y enmascaramiento PII antes de LLM/LangSmith) y `tool_guard.py` (`GuardedToolNode` con *allowlist*, bloqueo SQL no-`SELECT` e `interrupt()`).
- [ ] `graph/`: `state.py`, `nodes.py`, `workflow.py` + exportación `docs/architecture.mmd` (`draw_mermaid()`).
- [ ] `main.py`: CLI con modos `--mode chat`, `--mode tick`, `--thread-id`, `--resume` y `--export-graph`.
- [ ] Fijar versiones exactas (`==`) en `requirements.txt` y validar instalación desde carpeta limpia.

### Fase 3 — Contenedores, `DEV` local y ruta controlada hacia `TEST`
- [ ] Completar y validar `Dockerfile` (`python:3.12-slim`, `linux/amd64`) y `infra/docker-compose.dev.yml` contra red `DEV` local (`mazda-posventa-agent` o Postgres semilla).
- [ ] Documentar protocolo de promoción controlada (`DEV -> TEST`) equivalente al de `mazda-posventa-agent` (prohibido tocar `TEST` sin autorización explícita, respaldo previo, verificación y plan de reversa).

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
