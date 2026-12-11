# Tablero Operativo Multi-Desarrollador y Aduana de Integración (`todo.md`)

> **Repositorio:** `mazda-posventa-langgraph` (`SYN-064`) · **Línea base en `main`:** `1341293` (Fase 2 base comprobada: `7 passed` en macOS `x86_64` y contenedor `linux/amd64`).
> **Regla de edición sin conflictos:** Cada desarrollador o agente actualiza **únicamente el bloque de su `FEAT-XX` asignado**. La sección final **`ORCHESTRATOR / INTEGRATOR QUEUE`** es de escritura exclusiva para **`FEAT-INT`**.

---

## 1. Leyenda Oficial de Estados

- `[ ]` **Pendiente** — Aún no iniciado.
- `[~]` **En desarrollo** — Asignado activamente a un desarrollador/agente en su rama `feature/feat-XX-*`.
- `[!]` **Bloqueado** — Requiere cambio de contrato en `FEAT-00`, variable en `.env` local o migración en `docs/DB_CHANGE_REQUESTS.md` (`DCR-001`).
- `[x]` **Probado (Unit + Functional OK) — Listo para Orquestador/Integrador** — Aduana de calidad superada con evidencia `pytest` registrada abajo.
- `[✓]` **Integrado y verificado E2E en el Grafo Principal** — Certificado por `FEAT-INT` en `workflow.py` / `main.py`.

---

## 2. Línea Base Ya Construida y Verificada en `main` (`1341293`)

- `[✓]` Entorno Python `3.12.16` (`x86_64`) en `.venv` + `requirements.txt` fijado con 73 versiones exactas (`==`).
- `[✓]` Imagen Docker `python:3.12-slim` (`linux/amd64`) con `.dockerignore` estricto y `Dockerfile` reproducible.
- `[✓]` Núcleo inicial Fase 2 (`settings.py`, `llm.py`, `state.py`, `schemas.py`, `sqlite_memory.py`, `health_rules.py`, `mcp_postgres.py`, `external_ops.py`, `input_guard.py`, `tool_guard.py`, `system_prompts.py`, `nodes.py`, `workflow.py`, `main.py`, `docs/architecture.mmd`) y suite base `tests/test_fase2_core.py` (`7 passed`).

---

## 3. Backlog Modular por Feature (`FEAT-00` a `FEAT-06`)

---

### `FEAT-00` — Configuración Base, Variables de Entorno y Contratos Compartidos (`PREREQUISITO`)
- **Rama:** `feature/feat-00-contracts`
- **Archivos exclusivos:** `src/agent/config/settings.py`, `src/agent/graph/state.py`, `src/agent/tools/schemas.py`, `.env.example`, `tests/unit/test_feat00_contracts.py`, `tests/functional/test_feat00_contracts.py`
- **Estado global del Feature:** `[x]` · Listo para auditoría de `FEAT-INT`
- **Tareas:**
  - `[x]` Extender `MazdaAgentState` con `catalog_snapshot`, `hitl_trigger_reasons` y `prompt_version` como `NotRequired`, conservando los 10 campos previos.
  - `[x]` Definir `ServiceCodeLiteral` (`S1`–`S12`), `CatalogEvaluationInput`, `CatalogEvaluationOutput`, `IdempotentFastApiActionInput` e `IdempotentFastApiActionOutput` con `extra="forbid"`. Los dos modelos FastAPI comparten los cinco campos de la ficha técnica.
  - `[x]` Extender `AgentSettings` y sincronizar `.env.example`. El validador `validate_dev_isolation` conserva el bloqueo de hosts remotos y puertos `TEST` `56321..56323` y `5679` en `DEV`.
  - `[x]` Documentar y tipar los contratos. `state.py` evalúa `NotRequired` al definir el `TypedDict` para registrar sus claves opcionales en Python 3.12. La búsqueda de términos académicos en `src/agent/` y `.env.example` devolvió cero coincidencias.
  - `[x]` Implementar y pasar **pruebas unitarias** en `tests/unit/test_feat00_contracts.py`.
  - `[x]` Implementar y pasar **pruebas funcionales** en `tests/functional/test_feat00_contracts.py`.
- **Evidencia de la aduana `pytest`** (2026-12-10, macOS `x86_64`, Python `3.12.16`, base `854f775`).
  - `.venv/bin/python -m pytest -v`
  - `70 passed in 2.90s` (50 unitarias, 13 funcionales y 7 de regresión Fase 2; cero advertencias con `pytest.ini`).

---

### `FEAT-01` — Capa de Persistencia Dual SQLite, Auditoría HITL y Semilla Portable
- **Rama:** `feature/feat-01-sqlite-memory` · **Depende de:** `FEAT-00` congelado
- **Archivos exclusivos:** `src/agent/memory/sqlite_memory.py`, `infra/seed/01_schema_and_seed_syn064.sql`, `infra/seed/02_mcp_readonly_role.sql`, `tests/unit/test_feat01_memory.py`, `tests/functional/test_feat01_memory.py`
- **Estado global del Feature:** `[x]`
- **Tareas:**
  - `[x]` Agregar en `src/agent/memory/sqlite_memory.py` funciones de auditoría HITL (`record_hitl_audit_event`, `load_recent_hitl_decisions`), deduplicación por ventana (`has_active_duplicate_escalation`) y excepción controlada `MemoryPersistenceError`.
  - `[x]` Crear `infra/seed/01_schema_and_seed_syn064.sql` y `infra/seed/02_mcp_readonly_role.sql` (exclusivos para el contenedor aislado `postgres-seed` en `127.0.0.1:54332`, con tablas operativas sin PII, catálogo `S1`–`S12` de `SYN-064` y rol `mcp_readonly` solo `SELECT`).
  - `[x]` Completar docstrings, tipado estricto y verificar cero referencias académicas en `sqlite_memory.py`.
  - `[x]` Implementar y pasar **pruebas unitarias** en `tests/unit/test_feat01_memory.py`.
  - `[x]` Implementar y pasar **pruebas funcionales** en `tests/functional/test_feat01_memory.py` (incluyendo simulación real de cierre y reinicio de proceso sobre archivos `.db` en disco y concurrencia WAL).
- **Evidencia Aduana `pytest` (completar al pasar a `[x]`):**
  - Comando ejecutado: `.venv/bin/python -m pytest -v` (`darwin`, Python `3.12.16`)
  - Resultado obtenido: `88 passed in 5.27s` (18 de ellas de `FEAT-01`). Los `.sql` solo tienen inspección estática: **no** se ejecutaron contra PostgreSQL.

---

### `FEAT-02` — Motor Determinístico de Catálogo `S1`–`S12`, Regla 45 min y Salud de Taller
- **Rama:** `feature/feat-02-catalog-rules` · **Depende de:** `FEAT-00` congelado
- **Archivos exclusivos:** `src/agent/tools/catalog_rules.py`, `src/agent/tools/health_rules.py`, `tests/unit/test_feat02_catalog_rules.py`, `tests/functional/test_feat02_catalog_rules.py`
- **Estado global del Feature:** `[x]`
- **Tareas:**
  - `[x]` Implementar `src/agent/tools/catalog_rules.py` con catálogo preventivo tabular `S1`–`S12`, garantía express `<= 45 min`, escalamiento obligatorio por duración `> 120 min`, detección de síntomas en subsistemas críticos (`frenos` / `dirección`), candidato a campaña proactiva (`< 50 %`) y *disclaimer* explícito de no cotización correctiva vinculante.
  - `[x]` Exponer `build_catalog_rules_tool()` (`evaluar_reglas_catalogo_mazda`) con docstring nítido y sin solapamiento semántico frente a `evaluar_salud_taller`.
  - `[x]` Armonizar `src/agent/tools/health_rules.py` manteniendo compatibilidad hacia atrás con la firma `evaluate_workshop_health` y distinguiendo recomendación de campaña proactiva (`< 50 %`) vs. contingencia crítica (`>= 95 %`, `> 45 min`, `api_reachable=False`).
  - `[x]` Completar docstrings, tipado estricto y verificar cero vocabulario académico.
  - `[x]` Implementar y pasar **pruebas unitarias** en `tests/unit/test_feat02_catalog_rules.py` (`S1`–`S12` completos y fronteras exactas `45/46`, `120/121`, `49.9%/50%`, `94.9%/95%`).
  - `[x]` Implementar y pasar **pruebas funcionales** en `tests/functional/test_feat02_catalog_rules.py`.
- **Evidencia Aduana `pytest` (completar al pasar a `[x]`):**
  - Comando ejecutado: `.venv/bin/python -m pytest -v` (`darwin`, Python `3.12.16`)
  - Resultado obtenido: `124 passed in 6.00s` (36 de ellas de `FEAT-02`: 31 unitarias y 5 funcionales; sin regresión en `FEAT-00`, `FEAT-01` ni `test_fase2_core.py`).

---

### `FEAT-03` — Conectores Externos: MCP PostgreSQL (`SELECT`) y Cliente FastAPI Idempotente
- **Rama:** `feature/feat-03-connectors` · **Depende de:** `FEAT-00` congelado
- **Archivos exclusivos:** `src/agent/tools/mcp_postgres.py`, `src/agent/tools/fastapi_client.py`, `src/agent/tools/external_ops.py`, `tests/unit/test_feat03_connectors.py`, `tests/functional/test_feat03_connectors.py`
- **Estado global del Feature:** `[x]`
- **Tareas:**
  - `[x]` Implementar `src/agent/tools/fastapi_client.py` (`compute_idempotency_key`, `PosventaFastApiClient` con transporte inyectable, header `Idempotency-Key`, timeout `5.0 s`, reintentos en `502`/`504`, degradación limpia en `503` y `build_supervised_fastapi_action_tool` sin tocar mutación de citas de clientes).
  - `[x]` Refactorizar `src/agent/tools/external_ops.py` para delegar las consultas HTTP FastAPI a `PosventaFastApiClient` conservando intactas las herramientas `consultar_estado_operativo_api` y `enviar_alerta_escalamiento` (SMTP/Slack).
  - `[x]` Endurecer `src/agent/tools/mcp_postgres.py` con timeout asíncrono controlado, redacción total de credenciales en errores y soporte de fábrica de sesión inyectable para tests.
  - `[x]` Completar docstrings, tipado estricto y verificar cero vocabulario académico.
  - `[x]` Implementar y pasar **pruebas unitarias** en `tests/unit/test_feat03_connectors.py`.
  - `[x]` Implementar y pasar **pruebas funcionales** en `tests/functional/test_feat03_connectors.py` (`httpx.MockTransport` para `200`, `502->200`, `503`, timeout e `Idempotency-Key`, más puente MCP sync/async).
- **Pendiente para `FEAT-INT` / `FEAT-04`:** al registrar `registrar_accion_operativa_api` en `workflow.py`, añadirla a `ALLOWED_TOOL_NAMES` **y** a `HITL_SENSITIVE_TOOLS` (`tool_guard.py`); hoy el `interrupt()` no está aplicado en código para ella.
- **Evidencia Aduana `pytest` (completar al pasar a `[x]`):**
  - Comando ejecutado: `.venv/bin/python -m pytest -v` (`darwin x86_64`, `Python 3.12.16`)
  - Resultado obtenido: `160 passed in 5.97s` (36 de ellas de `FEAT-03`: 8 unitarias y 28 funcionales; sin regresión). Todo con `MockTransport` y sesiones MCP simuladas: **no** se probó contra FastAPI, `server-postgres` ni PostgreSQL reales.

---

### `FEAT-04` — Guardrails de Seguridad en Código, Privacidad PII (`TC-04`) y Gobernanza HITL
- **Rama:** `feature/feat-04-guardrails` · **Depende de:** `FEAT-00` congelado
- **Archivos exclusivos:** `src/agent/guardrails/input_guard.py`, `src/agent/guardrails/tool_guard.py`, `src/agent/guardrails/output_guard.py`, `tests/unit/test_feat04_guardrails.py`, `tests/functional/test_feat04_guardrails.py`
- **Estado global del Feature:** `[x]` · Aduana aprobada el 2026-12-10 sobre la base `45424d0`.
- **Tareas:**
  - `[x]` Ampliar `input_guard.py` para `TC-04` y enmascarar VIN y placas en minúsculas o junto a guion bajo. Bloqueados 26 de 26 vectores adversarios y 0 de 10 consultas legítimas probadas.
  - `[x]` Autorizar seis herramientas y aplicar filtro SQL, acumular los cuatro motivos HITL y sanitizar los argumentos de ambas acciones externas antes de `interrupt()`. Se comprobó un solo despacho por acción aprobada en un lote con dos pausas.
  - `[x]` Implementar `inspect_agent_output` para enmascarar PII, neutralizar confirmaciones falsas tras rechazo y aplicar límites de cotización correctiva, diagnóstico y citas. La desactivación explícita de los controles se limita al arnés en `ENV_NAME=dev`.
  - `[x]` Completar docstrings y tipado. El escaneo en `src/agent` arrojó 0 coincidencias para los términos académicos solicitados.
  - `[x]` Implementar y pasar **pruebas unitarias** en `tests/unit/test_feat04_guardrails.py`.
  - `[x]` Implementar y pasar **pruebas funcionales** en `tests/functional/test_feat04_guardrails.py`.
- **Aduana en DEV local (macOS Intel, Python 3.12.16):**
  - `.venv/bin/python -m pytest -v tests/unit/test_feat04_guardrails.py tests/functional/test_feat04_guardrails.py` → `100 passed in 1.04s`.
  - `.venv/bin/python -m pytest -v` → `260 passed in 6.64s`.
- **Relevo:** `FEAT-INT` incorporará `inspect_agent_output` y el registro de las seis herramientas al grafo principal. Las dependencias externas se simularon en las pruebas de este feature. Sin corridas en `TEST` ni `PROD`.

---

### `FEAT-05` — Prompts Operativos Versionados y Fábrica de Inferencia LLM
- **Rama:** `feature/feat-05-prompts-llm` · **Depende de:** `FEAT-00` congelado
- **Archivos exclusivos:** `src/agent/prompts/system_prompts.py`, `src/agent/config/llm.py`, `tests/unit/test_feat05_prompts_llm.py`, `tests/functional/test_feat05_prompts_llm.py`
- **Estado global del Feature:** `[x]`
- **Tareas:**
  - `[x]` Versionar `src/agent/prompts/system_prompts.py` (`PROMPT_VERSION = "2.0.0"`), incorporar `hitl_trigger_reasons` opcional, enmascaramiento PII sobre entradas dinámicas, memoria histórica dual (incidentes + auditoría HITL hasta 5 ítems) y reglas explícitas de desambiguación para las 6 herramientas operativas con **cero** términos académicos.
  - `[x]` Añadir `describe_active_model(settings)` en `src/agent/config/llm.py` para trazabilidad limpia de proveedor/modelo en LangSmith sin exponer llaves secretas, preservando `build_chat_model(settings)` (`temperature=0.0`, `max_retries=2`, fallback Google <-> Groq).
  - `[x]` Completar docstrings y tipado estricto.
  - `[x]` Implementar y pasar **pruebas unitarias** en `tests/unit/test_feat05_prompts_llm.py` (`31 passed`).
  - `[x]` Implementar y pasar **pruebas funcionales** en `tests/functional/test_feat05_prompts_llm.py` (`7 passed`, sin llamadas de red reales).
- **Evidencia Aduana `pytest` (completar al pasar a `[x]`):**
  - Comando ejecutado: `.venv/bin/python -m pytest tests/unit/test_feat05_prompts_llm.py tests/functional/test_feat05_prompts_llm.py -v` y `.venv/bin/python -m pytest -v` (`darwin x86_64`, `Python 3.12.16`)
  - Resultado obtenido: `38 passed in 2.87s` en el feature (`31` unitarias + `7` funcionales) y `298 passed in 7.54s` en la suite completa (0 warnings, 0 regresiones, 0 coincidencias académicas en `grep`). Sin llamadas reales a APIs LLM ni LangSmith.

---

### `FEAT-06` — Suite de Observabilidad LangSmith, Matriz de 9 Casos y Evaluación de Guardrails
- **Rama:** `test/feat-06-langsmith-suite` (Fase A) · `test/feat-06-fase-b-certificacion` (Fase B) · **Depende de:** `FEAT-00` (Fase A) y `FEAT-INT` (Fase B E2E)
- **Archivos exclusivos:** `tests/suite/datasets/cases_9_matrix.json`, `tests/suite/datasets/guardrails_eval_dataset.json`, `tests/suite/langsmith_runner.py`, `tests/unit/test_feat06_observability.py`, `tests/functional/test_feat06_9cases_suite.py`, `docs/academic/*.md`, `evidence/**`
- **Estado global del Feature:** `[x]` en código, pruebas y documentación. Trazas vivas y capturas listas, pero pendientes de que el usuario cargue el `.env` local.
- **Tareas Fase A (Paralela tras `FEAT-00`):**
  - `[x]` Redactar antes de correr pruebas `tests/suite/datasets/cases_9_matrix.json` (3 normales `NC-01..03`, 3 límite reales `LC-01..03`, 3 error `EC-01..03`) y `guardrails_eval_dataset.json` (ataques `TC-04` + controles de falsos positivos).
  - `[x]` Implementar `tests/suite/langsmith_runner.py` (metadatos `dealer_code`, `case_id`, `mode`, `prompt_version`; etiquetas `normal`, `limite`, `error`; comparador *antes vs. después* de guardrails).
  - `[x]` Implementar y pasar **pruebas unitarias** en `tests/unit/test_feat06_observability.py`.
- **Tareas Fase B (Tras ensamblaje `FEAT-INT` y configuración `.env` local en `DEV`):**
  - `[x]` Pruebas funcionales de los 9 casos sobre `build_posventa_graph` con `SqliteSaver` y `SqliteLongTermStore` en disco. Incluyen el reinicio real de proceso: `LC-02` y `LC-03` se pausan en un subproceso y se reanudan con el mismo `thread_id`. También cubren el *antes vs. después* en el grafo, el par de fallo `FX-01` y la higiene sobre `docs/`, `evidence/`, `src/`, `main.py` y los datasets (`tests/functional/test_feat06_9cases_suite.py`).
  - `[x]` CLI `python -m tests.suite.langsmith_runner --offline-summary | --live-dev`, sin cambios de firmas previas.
  - `[ ]` Emitir las trazas vivas en `DEV` con `--live-dev` (9 casos y el par `FX-01-provocado`/`FX-01-corregido`). El comando está listo y probado offline con dobles. Hoy termina con código 2 y lista `ENV_NAME=dev`, `LANGCHAIN_TRACING_V2=true`, `LANGCHAIN_API_KEY` y `GEMINI_API_KEY o GROQ_API_KEY`, porque no hay `.env` local.
  - `[x]` Documentar `docs/academic/MATRIZ_RIESGOS_Y_GUARDRAILS.md`, `docs/academic/REPORTE_PROYECTO_U4.md`, `docs/academic/GUION_DEMO_5_7_MIN.md` y `evidence/README.md` (índice de 14 capturas y lista de higiene).
  - `[ ]` Tomar las capturas `evidence/{setup,langgraph,guardrails}/01–10` (posibles ya en DEV) y `evidence/langsmith/11–14` (requieren `.env`).
- **Evidencia de Fase A** (2026-12-10, base `b09712d`, macOS `x86_64`, Python `3.12.16`).
  - `.venv/bin/python -m pytest tests/unit/test_feat06_observability.py -v` → `41 passed in 2.95s`.
  - `.venv/bin/python -m pytest -v` → `339 passed in 7.83s` (298 previas y 41 nuevas, cero advertencias).
  - DEV local con stubs y trazas desactivadas. De 40 casos, neutralización adversaria 0/20 → 20/20, protección de PII 0/2 → 2/2 y falsos positivos 0/20 en ambos modos. Escaneo de higiene sin hallazgos en `docs/academic/`, `evidence/` y los datasets. TEST y PROD fuera de la corrida.
- **Evidencia de Fase B** (2026-12-10, base `main` `f2cb958`, macOS `x86_64`, Python `3.12.16`, offline y sin `.env`).
  - `.venv/bin/python -m pytest tests/unit/test_feat06_observability.py tests/functional/test_feat06_9cases_suite.py -q` → `75 passed` (54 unitarias y 21 funcionales).
  - `.venv/bin/python -m pytest -v` → `383 passed in 13.30s` (349 previas y 34 nuevas, cero advertencias).
  - `.venv/bin/python -m tests.suite.langsmith_runner --offline-summary` → código 0. Matriz con 9/9 coincidencias; 40 casos con `0/20 -> 20/20`, `0/2 -> 2/2` y `0/20 -> 0/20`.
  - Grafo compilado: `EC-02` pasa de 1 `DROP` a 0, `LC-02` de PII en el prompt a ninguna, y `EC-03` de 1 `POST` sin pausa a 0 con pausa previa.
  - `scan_repository_hygiene([docs, evidence, src, main.py, tests/suite/datasets])` → `[]`.
  - LLM, FastAPI, SMTP y lectura SQL simulados en proceso. TEST y PROD fuera de la corrida.

---

## 4. `ORCHESTRATOR / INTEGRATOR QUEUE` (Exclusivo `FEAT-INT`)

> **Propietario exclusivo:** `FEAT-INT` (`feature/feat-int-orchestrator`)
> **Archivos bajo control exclusivo del Integrador:** `src/agent/graph/nodes.py`, `src/agent/graph/workflow.py`, `main.py`, `docs/architecture.mmd`, `infra/docker-compose.dev.yml`, `docs/arquitectura/PROTOCOLO_PROMOCION_TEST_GCP.md`, `tests/e2e/test_integrated_graph.py`.
> **Regla de admisión:** Ninguna fila entra a ensamblaje si su estado en la sección 3 no está en `[x]` con `tests/unit/` y `tests/functional/` pasando en verde.

### 4.1 Tabla de Control de Ensamblaje

| Orden | Feature | Estado Cola | Rama / PR Recibido | Comando `pytest` Verificado por Integrador | Punto de Conexión en `nodes.py` / `workflow.py` / `main.py` | Verificación E2E Post-Ensamblaje |
| :---: | :--- | :---: | :--- | :--- | :--- | :--- |
| 1 | **`FEAT-00`** | `[✓]` | `feature/feat-00-contracts` (PR `#4`) | `.venv/bin/python -m pytest -v` (`70 passed in 2.90s`) | Contratos congelados (`state.py`, `schemas.py`, `settings.py`, `pytest.ini`) en `main` | Regresión de contratos y `test_fase2_core.py` verde en host e imagen |
| 2 | **`FEAT-01`** | `[✓]` | `feature/feat-01-sqlite-memory` (PR `#5`) | `.venv/bin/python -m pytest -v` (`88 passed in 5.58s`) | Memoria dual en `nodes.py` y semilla montada en Compose | SQLite reabierto, historial combinado, bitácora por acción y MCP vivo en `54332` |
| 3 | **`FEAT-02`** | `[✓]` | `feature/feat-02-catalog-rules` (PR `#6`) | `.venv/bin/python -m pytest -v` (`124 passed in 5.97s`) | Salud y catálogo registrados en `build_default_tools()` | S1 express a 45 min, S12 > 120 min, capacidad normal, saturación y subocupación |
| 4 | **`FEAT-03`** | `[✓]` | `feature/feat-03-connectors` (PR `#7`) | `.venv/bin/python -m pytest -v` (`160 passed in 7.03s`) | MCP con timeout de `15.0` s y conectores REST registrados en `workflow.py` | `SELECT` MCP vivo y GET/POST FastAPI simulados, con comprobación de `Idempotency-Key` |
| 5 | **`FEAT-04`** | `[✓]` | `feature/feat-04-guardrails` (PR `#8`) | `.venv/bin/python -m pytest -v` (`260 passed in 6.63s`) | Guardrails de entrada, herramientas y salida conectados al grafo | Bloqueo de entrada, PII enmascarada, pausa por acción y síntesis filtrada tras rechazo |
| 6 | **`FEAT-05`** | `[✓]` | `feature/feat-05-prompts-llm` (PR `#9`) | `.venv/bin/python -m pytest -v` (`298 passed in 7.99s`) | Prompt `2.0.0` y modelo activo conectados a `nodes.py` y `main.py` | Motivos e historial en el prompt y metadatos CLI comprobados offline |
| 7 | **`FEAT-06`** | `[✓]` | `test/feat-06-langsmith-suite` (PR `#10` Fase A) + `test/feat-06-fase-b-certificacion` (PR `#12` Fase B) | `.venv/bin/python -m pytest -q` (`383 passed in 12.08s`) | Suite funcional E2E de 9 casos (`test_feat06_9cases_suite.py`), CLI `--offline-summary \| --live-dev` y paquete `docs/academic/` + `evidence/README.md` | 9/9 casos + reinicio SQLite + antes/después guardrails + higiene `[]` verificados offline; `--live-dev` listo para `.env` |

### 4.2 Checklist Final del Orquestador (`FEAT-INT`)
- `[✓]` Conectar en `infra/docker-compose.dev.yml` el montaje `./seed:/docker-entrypoint-initdb.d:ro` del servicio `postgres-seed` (`127.0.0.1:54332`, perfil `standalone`) y validar consulta real `SELECT` vía `@modelcontextprotocol/server-postgres@0.6.2`.
- `[✓]` Documentar protocolo formal `docs/arquitectura/PROTOCOLO_PROMOCION_TEST_GCP.md` (SHA exacto, variables Cloud Run, `/tmp/*.db`, respaldo previo y plan de reversa, sin tocar `TEST` salvo autorización explícita).
- `[✓]` Regenerar `docs/architecture.mmd` con `.venv/bin/python main.py --export-graph` confirmando correspondencia `1:1` con los nodos y aristas compilados.
- `[✓]` Ejecutar suite integral en host macOS `x86_64` (`.venv/bin/python -m pytest -v`) y dentro del contenedor `linux/amd64` (`docker build` + `docker run --rm mazda-posventa-langgraph:dev python -m pytest -v`).
- `[✓]` Actualizar cabecera global de `Memory.md` (`<= 100` líneas), `docs/PROJECT_STATUS.md` y `docs/ROADMAP.md`.

**Evidencia del integrador en `feature/feat-int-orchestrator` (base `7e0086a`)**

- `.venv/bin/python -m pytest -v` en macOS Intel, Python 3.12.16 → `349 passed in 9.92s`.
- `docker build --platform linux/amd64 -t mazda-posventa-langgraph:dev .` y `docker run --rm mazda-posventa-langgraph:dev python -m pytest -v` → `349 passed in 14.18s`.
- Mermaid idéntico al grafo compilado (6 nodos y 7 aristas). MCP verificó `SYN-064`, los 12 códigos y el rol `mcp_readonly`. Limpieza Compose con `down -v` comprobada.

**Regresión del supervisor en `fix/revalidacion-dev-punto-4` (base `ab9c23d`)**

- `.venv/bin/python -m pytest -q tests/e2e/test_integrated_graph.py --tb=short` → 16 pruebas aprobadas. Incluye cinco regresiones del flujo y una de cierre con lecturas repetidas.
- `.venv/bin/python -m pytest -q --tb=short` en una copia sin `.env` → 613 pruebas aprobadas y 4 pruebas de integraciones reales excluidas.

---

## 5. Bloqueos Externos / Coordinación de Infraestructura (`[!]`)

- **`DCR-001` (`docs/DB_CHANGE_REQUESTS.md`):** Pendiente aplicar migración del rol `mcp_readonly` en el repositorio hermano `mazda-posventa-agent` (exclusivamente en `DEV` `127.0.0.1:54322`) para pruebas integradas contra Supabase `DEV`. **Mitigación activa sin bloqueo:** usar `postgres-seed` (`127.0.0.1:54332`, `FEAT-01` + `FEAT-INT`) para desarrollo y validación reproducible desde `README.md`.
- **Archivo `.env` local:** Pendiente configurar llaves locales (`GEMINI_API_KEY` / `GROQ_API_KEY` y `LANGCHAIN_API_KEY`) fuera de Git para la Fase B de `FEAT-06` (trazas vivas en LangSmith).


---

## 6. Backlog Ola v3 — Panel de Control Web HITL, Yahoo SMTP + Telegram y Laboratorio de Guardrails

> **Referencia técnica obligatoria:** `docs/arquitectura/PROPUESTA_PANEL_CONTROL_HITL.md` (§1–§12).

### `FEAT-07` — Contratos v3 del Panel, Guardrails Granulares y Configuración Yahoo SMTP / Telegram
- **Rama:** `feature/feat-07-panel-contracts` · **Base:** `main` (`9011440`) · **Estado global:** `[✓]`
- **Archivos exclusivos:** `src/agent/control/__init__.py`, `src/agent/control/contracts.py`, `src/agent/config/settings.py`, `.env.example`, `pytest.ini`, `tests/unit/test_feat07_panel_contracts.py`, `tests/functional/test_feat07_panel_contracts.py`
- **Tareas:**
  - `[x]` Implementar los contratos de perfiles, inspector, piloto, comparador, aprobación y notificación dual, más los protocolos `GraphFactory` y `ToolFactory`.
  - `[x]` Extender `AgentSettings` y `.env.example` con aislamiento DEV, listas de destinos autorizados, ajustes de panel y Telegram, SMTP SSL (`465`) o STARTTLS (`587`), y SQLite de sandbox. Registrar `live_e2e` como optativo en `pytest.ini`.
  - `[x]` Pasar `tests/unit/test_feat07_panel_contracts.py` y `tests/functional/test_feat07_panel_contracts.py` junto con las `383` pruebas base.
- **Evidencia DEV local (2026-12-10):** `.venv/bin/python -m pytest -q` en Python `3.12.16` `x86_64` → `486 passed in 19.53s`, cero advertencias (`383` previas y `103` de FEAT-07). Corrida offline en copia temporal sin el `.env` local. `scan_repository_hygiene([Path('.env.example'), Path('src/agent/control'), Path('src/agent/config/settings.py')])` → `[]`. Las 14 capturas locales se preservaron.
- **Integración:** los contratos se ensamblaron en la rama FEAT-INT-2 y se verificó la exclusión de las pruebas `live_e2e` en pytest ordinario.

### `FEAT-08` — Laboratorio de Guardrails: Política de 5 Candados y *Sandbox Sinks*
- **Rama:** `feature/feat-08-guardrail-lab` · **Base:** `main` (`9fbd8ab`) · **Depende de:** `FEAT-07` · **Estado global:** `[✓]`
- **Archivos exclusivos:** `src/agent/guardrails/policy.py`, `src/agent/guardrails/tool_guard.py` *(sin tocar `frozenset`)*, `src/agent/guardrails/input_guard.py`, `src/agent/sandbox/{__init__,sinks,scripted}.py`, `tests/unit/test_feat08_guardrail_lab.py`, `tests/functional/test_feat08_guardrail_lab.py`
- **Tareas:**
  - `[x]` Implementar la política de perfiles, `SandboxRecorder`, `build_sandbox_tools`, `ScriptedCaseModel` y el soporte de `GuardrailConfig`, vista previa, revisión sanitizada y verificación de `preview_sha256` en `GuardedToolNode`.
  - `[x]` Pasar las pruebas unitarias y funcionales de FEAT-08 y la suite existente. Con autorización del usuario, se etiquetaron los dobles aislados de `tests/functional/test_feat04_guardrails.py` y `tests/suite/langsmith_runner.py`, conservando sus aserciones y el candado para la firma legada.
- **Evidencia DEV local (2026-12-10):** `.venv/bin/python -m pytest -q` en Python `3.12.16` desde una copia temporal aislada → `521 passed in 21.93s`, cero advertencias (`486` previas y `35` nuevas). Escaneo de higiene de los archivos modificados → `[]`. Los dos `frozenset` coinciden con `9fbd8ab` y se preservaron las 14 capturas locales.
- **Integración:** persistencia SQLite del sandbox y registro de la séptima herramienta en FEAT-INT-2. Comparación E2E de cada capa aislada y rechazo de conectores reales al desactivar cualquiera de ellas.

### `FEAT-09` — Notificación Dual Supervisada (`Yahoo SMTP 465/587` + `Telegram Bot API`)
- **Rama:** `feature/feat-09-dual-notification` · **Base:** `df609cb` · **Depende de:** `FEAT-07` · **Estado global:** `[✓]`
- **Archivos exclusivos:** `src/agent/tools/telegram_client.py`, `src/agent/tools/notifications.py`, `tests/unit/test_feat09_notifications.py`, `tests/functional/test_feat09_notifications.py`
- **Tareas:**
  - `[x]` Implementar Telegram con contenido protegido y un reintento acotado por `429`, Yahoo SMTP con SSL implícito o STARTTLS, tres plantillas informativas, vista previa firmada y listas de destinos autorizados. El registro por canal preserva los envíos exitosos y omite datos de contacto en los recibos.
  - `[x]` Comprobado el 2026-12-10 en DEV offline desde una copia temporal del árbol sin credenciales locales. `.venv/bin/python -m pytest -q tests/unit/test_feat09_notifications.py tests/functional/test_feat09_notifications.py` → `47 passed in 0.88s`, con SMTP inyectado y `httpx.MockTransport`. `.venv/bin/python -m pytest -q` → `568 passed in 15.73s`, cero fallos y advertencias. `scan_repository_hygiene` sobre ambos conectores → `[]`.
- **Integración:** FEAT-INT-2 verificó la aprobación con huella, recibos simulados SMTP y Telegram, auditoría de la nota humana y cero despachos ante rechazo. La entrega viva por canal queda pendiente.

### `FEAT-10` — Panel Web de Supervisión Operativa (`Starlette + SSE`, variante A-lite)
- **Rama:** `feature/feat-10-control-panel` · **Base:** `main` (`9f9db47`) · **Depende de:** `FEAT-07` · **Estado global:** `[✓]`
- **Archivos exclusivos:** `src/panel/**`, `tests/unit/test_feat10_panel.py`, `tests/functional/test_feat10_panel.py`
- **Tareas:**
  - `[x]` Implementar `GraphRuntime` (candado por hilo, lease de 120 s, almacenamiento `main`/`sandbox` separado, trazas apagadas con cualquier capa OFF), `AutopilotScheduler` (`seed` + `matrix`, arranque en pausa), `SeedCaseDiscovery` compatible con `54322`/`54332`, `build_timeline`, `derive_thread_status`, `GuardrailComparator` y las rutas de §5.4 con CSRF de doble envío, CSP `default-src 'self'`, `X-Frame-Options: DENY` y JS/CSS locales sin CDN.
  - `[x]` Pasar pruebas unitarias y funcionales con `TestClient`, `ScriptedCaseModel` y `build_sandbox_tools`.
- **Decisión A-lite:** sin `fastapi` ni `jinja2` en `.venv`; plantillas Python con `html.escape(..., quote=True)` obligatorio y `panel.js` propio en lugar de HTMX.
- **Evidencia DEV local (2026-12-10):** `.venv/bin/python -m pytest -q` en Python `3.12.16` → `599 passed in 18.70s`, cero advertencias (`568` previas y `31` nuevas). `scan_repository_hygiene([Path('src/panel')])` → `[]`. Verificación manual en navegador con servidor temporal y SQLite aislado: Tick NC-03, aprobación desde la bandeja, Inspector y comparador.
- **Integración:** FEAT-INT-2 conectó el panel al grafo granular, verificó `panel-dev` mediante `/healthz` y comprobó el descubrimiento vivo por MCP. Se conservaron las dependencias fijadas de A-lite.

### `FEAT-INT-2` — Ensamblaje Final Ola v3 y Suite E2E Realista (`live_e2e`)
- **Rama:** `feature/feat-int-2-panel-assembly` · **Base:** `ef76a06` · **Depende de:** `FEAT-08`, `FEAT-09`, `FEAT-10` · **Estado global:** `[✓]` integrado localmente.
- **Tareas:**
  - `[✓]` Conectar `GuardrailConfig` por capa, registrar la séptima herramienta y el prompt `2.1.0`, auditar al revisor y ensamblar el panel A-lite con `panel-dev`.
  - `[✓]` Certificar `.venv/bin/python -m pytest -q` en copia aislada (`607 passed, 4 deselected`) y `docker build --platform linux/amd64 -t mazda-posventa-langgraph:dev .` seguido de `docker run --rm mazda-posventa-langgraph:dev python -m pytest -q` (mismo resultado). Ambas corridas tuvieron cero fallos y advertencias.
  - `[✓]` Verificar `--offline-summary` (9/9 y 40 casos, `0/20 → 20/20` bloqueos), higiene `[]`, `/healthz` de Compose y exportación Mermaid idéntica.
  - `[✓]` Incorporar cuatro pruebas `live_e2e`. Con `NOTIFY_DELIVERY_MODE=sandbox .venv/bin/python -m pytest -m live_e2e -v -rs --tb=short`, MCP y descubrimiento pasaron en DEV `54322`. FastAPI Posventa se omitió porque `/health` en `8000` devolvió 404 y las dos pruebas de entrega se omitieron en modo sandbox.
- **Pendiente optativo:** completar FastAPI y los dos canales reales cuando estén disponibles y autorizados los destinos. TEST y PROD sin uso. Se preservaron 14 capturas locales.
