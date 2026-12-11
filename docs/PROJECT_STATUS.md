# Estado del proyecto (`mazda-posventa-langgraph`)

> Bitácora operativa compartida para el usuario y los agentes de desarrollo en Google Antigravity. Actualizar al cerrar cada tarea relevante. Distinguir siempre entre actividades **planeadas**, **implementadas** y **comprobadas**.

### 2026-12-11 — Lectura MCP Streamable HTTP en DEV

- **Objetivo y corte.** Demostrar una consulta MCP por red en `fix/revalidacion-dev-punto-4`, `HEAD ab9c23d`. Se mantuvieron las modificaciones locales previas. La prueba se incorporó a `docs/academic/prueba_mcp_http_dev.py` y reutiliza la fábrica de sesiones del cliente MCP.
- **Comprobado.** `.venv/bin/python -m docs.academic.prueba_mcp_http_dev`, con la contraseña de la semilla local proporcionada al proceso, inició un servidor independiente en `127.0.0.1:8766/mcp` y devolvió HTTP 200 en `initialize`, `tools/list` y `tools/call`. La petición sin autorización devolvió 401. LangGraph leyó 480 espacios y 304 ocupados para `SYN-064` de PostgreSQL semilla en `54332`, con el rol `mcp_readonly` y `transaction_read_only=on`. La auditoría quedó en SQLite temporal y el servidor se detuvo al concluir.
- **Evidencia y verificación.** `evidence/setup/16_mcp_streamable_http_dev.png`, `evidence/README.md`, Figura 28 de `docs/Reporte_Proyecto_Unidad_4.docx`, `Memory.md` y esta bitácora. `PYTHON_DOTENV_DISABLED=1 .venv/bin/python -m pytest -q tests/unit/test_feat03_connectors.py tests/functional/test_feat03_connectors.py` → 36 pruebas aprobadas. Los resultados históricos de FastAPI (Figura 7) se preservaron. Esta prueba usó únicamente DEV local.
- **Alcance.** La prueba comprobó el transporte HTTP por la interfaz local, con un modelo guionizado. Queda por validar acceso desde otro equipo si el docente interpreta la modalidad en línea como accesibilidad externa.

### 2026-12-11 — Captura del grafo corregido

- **Objetivo y corte.** Sincronizar la Figura 3 con el grafo de la rama `fix/revalidacion-dev-punto-4` (`HEAD ab9c23d`, correcciones locales preservadas).
- **Evidencia.** `export_graph_mermaid()` y `cmp` confirmaron que la nueva exportación coincide con `docs/architecture.mmd`. El SVG de Mermaid verificó seis nodos y ocho aristas, incluida la ruta condicional de `guarded_tools` a `persistir_memoria`.
- **Archivos y verificación.** Se reemplazaron `evidence/langgraph/04_grafo_mermaid.png`, la imagen incrustada y el pie en la página 4 de `docs/Reporte_Proyecto_Unidad_4.docx`. La comparación visual de las 22 páginas confirmó que la página 4 es la única que cambió. Se actualizaron `Memory.md` y esta bitácora. La corrección de evidencia no requiere nuevas corridas en DEV ni TEST.

### 2026-12-10 — Corrección del supervisor y verificación del punto 4

- **Corte y archivos.** Rama `fix/revalidacion-dev-punto-4`, `HEAD ab9c23d`, revisión local `a252120dd0`. Se actualizaron `src/agent/graph/nodes.py`, `src/agent/graph/workflow.py`, `tests/e2e/test_integrated_graph.py`, `tests/suite/langsmith_runner.py`, el diagrama, las decisiones y el seguimiento del integrador, además del Word. Se preservaron las 15 capturas locales. Los cambios permanecen en la rama local.
- **Implementado.** El supervisor reutiliza datos agregados del turno y controla el presupuesto restante. Ante condiciones verificadas, encamina las propuestas que requieren revisión. La degradación REST aislada cierra la auditoría. El flujo conserva `interrupt()` y la bitácora. La evaluación mide interrupciones reales y usa identificadores que el filtro telefónico no confunde con teléfonos.
- **Comprobado.** `.venv/bin/python -m pytest -q tests/e2e/test_integrated_graph.py --tb=short` → 16 pruebas aprobadas. `.venv/bin/python -m pytest -q --tb=short` en una copia sin `.env` → 613 aprobadas y 4 excluidas. `git diff --check` sin incidencias. El lote inicial con colisiones se descartó como evidencia.
- **DEV con Gemini.** La API de Gemini 3.5 Flash-Lite ejecutó los seis casos del lote `ffe25c3d`. Los seis coincidieron con la matriz, con límite de ocho pasos y SQLite independiente por caso. `Client.read_run` verificó seis inicios y las dos reanudaciones de `NC-03` y `EC-03`. `LC-02` y `LC-03` quedaron en pausa, `NC-03` despachó una vez en simulación tras la aprobación, `EC-01` cerró con el 503 simulado y `EC-03` registró el rechazo con cero despachos. Los enlaces quedaron en el último anexo del Word.
- **Alcance y siguiente paso.** Los servicios operativos se mantuvieron simulados. TEST y PROD no se usaron. Revisar el diff y la evidencia antes de integrar la corrección.

### 2026-12-10 — Revalidación en DEV de seis casos con Gemini

- **Objetivo y corte.** Repetición de las corridas discrepantes en `docs/revalidacion-dev-punto-4`, `HEAD ab9c23d`, con `gemini-3.5-flash-lite`, datos sintéticos y límite de ocho superpasos. Se ejecutó `.venv/bin/python` con el arnés temporal `revalidate.py`, primero con modelo guionizado y después con la API de Gemini. LangSmith registró el lote `a0d39e27`. `Client.read_run` confirmó seis inicios y dos reanudaciones de `EC-03`.
- **Comprobado.** `NC-01` cerró y registró el incidente. `LC-02` enmascaró cuatro tipos de datos antes de invocar Gemini y agotó el límite antes de abrir una pausa o persistir. `NC-03` propuso una alerta y también agotó el límite. `LC-03` omitió la alerta y la pausa, y el análisis del checkpoint confirmó dos falsos positivos del evaluador de salida. `EC-01` abrió una pausa tras el HTTP 503 simulado. `EC-03` respetó el rechazo humano con cero despachos y propuso una alerta adicional.
- **Archivos y alcance.** Se actualizó `docs/Reporte_Proyecto_Unidad_4.docx`, `Memory.md` y esta bitácora. Se preservaron las 15 capturas locales. La renderización del Word mostró 21 páginas y ocho enlaces nuevos en el anexo. Las herramientas operativas se simularon. Esta corrida no usó TEST ni PROD y no volvió a ejecutar la suite completa ni las integraciones reales.
- **Pendiente en DEV.** Revisar las cinco diferencias de flujo registradas en el reporte, comenzando por el agotamiento del límite antes de la pausa o la persistencia en `LC-02` y `NC-03`.

### 2026-12-09 — Inicialización de estructura base y gobernanza

**Objetivo:** Establecer la estructura mínima, gobernanza (`AGENTS.md`, `Memory.md`), documentación de estado/pendientes, plantilla de contenedores (`linux/amd64`) y frontera arquitectónica con `mazda-posventa-agent` para iniciar el desarrollo en una sesión independiente de Google Antigravity.

**Creado (archivos base de arranque):**
- Gobernanza y continuidad: `AGENTS.md`, `Memory.md`, `docs/PROJECT_STATUS.md`, `docs/ROADMAP.md`, `docs/DECISIONES_TECNICAS.md`, `docs/DB_CHANGE_REQUESTS.md`.
- Configuración e infraestructura base: `README.md`, `.gitignore`, `.env.example`, `requirements.txt`, `Dockerfile`, `infra/docker-compose.dev.yml`.
- Esqueleto modular vacío: `data/.gitkeep`, `docs/academic/.gitkeep`, `evidence/{setup,langgraph,langsmith,guardrails}/.gitkeep`, `src/agent/{config,prompts,memory,tools,guardrails,graph}/__init__.py`, `tests/__init__.py`.

**Verificado en el entorno local (`macOS 26.7.3 Intel x86_64`, comandos ejecutados 2026-12-09):**
- `uname -m` -> `x86_64`; `sw_vers` -> `macOS 26.7.3`.
- `node --version` -> `v24.21.0`; `npx --version` -> `11.19.0`; `/usr/local/bin/brew` presente.
- `python3 --version` (`/usr/local/bin/python3`) -> `Python 3.15.2`; no existen instalaciones de `3.11`, `3.12`, `pyenv` ni `uv`.
- `brew info --json=v2 python@3.12` (y `python@3.11`, `uv`) -> `"bottle": false` (`Installs from source: yes`). En macOS 26 Intel Homebrew compilaría CPython y dependencias (`openssl@3`, `sqlite`, `xz`) desde fuente, por lo que se recomienda usar binario precompilado `x86_64-apple-darwin` de `uv` (`uv python install 3.12`) o instalador `.pkg` oficial universal2 de `python.org`.
- `docker version` -> cliente `29.9.3` instalado, daemon apagado actualmente (`unix:///var/run/docker.sock` no activo).
- Git local inicializado en rama `main` (`git init -b main`), remoto `origin` configurado a `https://github.com/rodolfo010385ia/mazda-posventa-langgraph.git` y commit base inicial registrado sin secretos ni archivos `.env`/`*.db`.

**Estado de integración con `mazda-posventa-agent` (`DEV` y `TEST`):**
- Repo hermano en `main` (`f50d5fe`), ambiente `TEST` congelado en `4396ce6` (intocable sin autorización explícita).
- `DEV`: desconectado aún; registrada `DCR-001` en `docs/DB_CHANGE_REQUESTS.md` para crear el rol PostgreSQL `mcp_readonly` (`SELECT`) en `DEV` de `mazda-posventa-agent` antes de conectar `@modelcontextprotocol/server-postgres` (con alternativa de Postgres semilla local en `infra/docker-compose.dev.yml`).

**No ejecutado / Bloqueos / Pendiente:**
- No se ejecutó `git push` a `origin` todavía (en espera de confirmación/sincronización con remoto).
- Aún no se instala Python `3.12` ni se crea `.venv` ni `.env` (en espera de validación de la ruta `uv` precompilado vs `.pkg`/`brew`).
- Aún no existe código funcional del agente (`src/agent/`) ni pruebas `pytest` (en espera de revisión del plan de Fase 1).

**Siguiente paso concreto:**
1. Validar con el usuario el `push` del commit base en `main` y la instalación de Python `3.12` para `.venv`.
2. Abrir la primera rama dedicada desde `main` (`docs/fase1-arquitectura` / `feature/fase1-diseno`) tras aprobar el plan de Fase 1 (`MazdaAgentState`, 3 herramientas, flujo del grafo y seed sintético).

---

### 2026-12-09 — Publicación de `main` en GitHub, verificación Docker y formalización de Fase 1

**Objetivo:** Publicar el commit base `1a3fd10` en `origin/main`, verificar Docker Desktop activo y formalizar en rama dedicada `docs/fase1-arquitectura` el diseño completo de Fase 1 con 4 herramientas aprobadas por el usuario.

**Rama y base:** `docs/fase1-arquitectura` creada desde `main` (`1a3fd10`).

**Implementado (archivos creados/modificados):**
- Creado `docs/arquitectura/DISENO_FASE1.md` con las 3 tareas verificables, exclusiones, RF/RNF, matriz HITL, esquema `MazdaAgentState`, contratos Pydantic v2 de las **4 herramientas** (`query` MCP, `consultar_estado_operativo_api`, `evaluar_salud_taller`, `enviar_alerta_escalamiento`), flujo `StateGraph` (`recursion_limit=8`) y contrato dual `DEV` (`54322`) / `standalone` (`54332`).
- Actualizado `.env.example` fijando `MCP_POSTGRES_PACKAGE=@modelcontextprotocol/server-postgres@0.6.2`.
- Actualizados `docs/DECISIONES_TECNICAS.md` (decisiones #7 y #8), `docs/ROADMAP.md` y `Memory.md`.

**Comprobado con comandos reales:**
- `gh auth status` -> cuenta activa `rodolfo010385ia`; configurado `credential.https://github.com.helper` local del repo hacia `/usr/local/bin/gh auth git-credential` y ejecutado `git push -u origin main` con éxito (`1a3fd10 -> origin/main`).
- `docker version` / `docker compose version` -> `29.9.3 / 29.10.1` y `Docker Compose v5.8.1` operativos.
- `docker ps` -> verificado `supabase_db_mazda-posventa-agent` (`DEV`) corriendo y `healthy` en `127.0.0.1:54322` (identificados también contenedores de `TEST` en `56322`/`5679`, mantenidos intactos y fuera de alcance).
- `npm view @modelcontextprotocol/server-postgres version` -> `0.6.2`.
- `/usr/local/Cellar/` -> confirmado que en macOS solo está instalado `python@3.15` (`3.15.2`) y no existe binario `python` fuera de un entorno virtual o contenedor.

**No ejecutado / Pendiente:**
- Aún no existe código en `src/agent/` ni paquetes fijados en `requirements.txt` (corresponde a Fase 2).
- `DCR-001` sigue pendiente de aplicarse en el repositorio hermano `mazda-posventa-agent` (solo en `DEV` `127.0.0.1:54322`).
- Si se desea `.venv` local en macOS (además del contenedor Docker `python:3.12-slim`), falta instalar un binario Python `3.12` (`x86_64`) antes de ejecutar `python -m pip install -r requirements.txt`.

**Siguiente paso concreto:**
1. Revisar `docs/arquitectura/DISENO_FASE1.md`, publicar rama `docs/fase1-arquitectura` y fusionar vía PR a `main`.
2. Iniciar Fase 2 en rama `feature/fase2-core-agent` fijando versiones `==` en `requirements.txt` (con Python `3.12` + `python -m pip install -r requirements.txt`) e implementando `src/agent/`.

---

### 2026-12-10 — Integración de PR #1 e implementación/validación completa de Fase 2 (`x86_64` + `linux/amd64`)

**Objetivo:** Fusionar Fase 1 en `main`, habilitar Python `3.12.16` en `.venv` local respetando `python -m pip install -r requirements.txt`, implementar la arquitectura modular completa de Fase 2 pensando en futura compatibilidad con Google Cloud Run (`TEST`), y comprobarla con `pytest` tanto en macOS Intel como en contenedor `python:3.12-slim` (`linux/amd64`).

**Rama y base:** PR `#1` (`e60f066`) y PR `#2` fusionados en `main` (incluyendo exclusión de `docs/academic/*.pdf` en `.gitignore` preservando los 4 PDFs locales en disco).

**Implementado (archivos creados/modificados):**
- Dependencias e imagen: `requirements.txt` (73 paquetes fijados con `==`), `.dockerignore`, `Dockerfile` (`python -m pip install --no-cache-dir -r requirements.txt`), `README.md`.
- Núcleo modular del agente:
  - `src/agent/config/settings.py` (con guardia `validate_dev_isolation` que impide conectar a hosts remotos o puertos `TEST` `56322`/`5679` cuando `ENV_NAME=dev`, y rutas SQLite configurables para `/tmp` en Cloud Run).
  - `src/agent/config/llm.py` (`ChatGoogleGenerativeAI` `temperature=0` con respaldo `ChatGroq`).
  - `src/agent/prompts/system_prompts.py` (dinámico por `chat`/`tick` y `auditoria`/`escalamiento`, 0 términos académicos).
  - `src/agent/memory/sqlite_memory.py` (`SqliteSaver` + `SqliteLongTermStore(BaseStore)` en SQLite WAL).
  - `src/agent/tools/{schemas.py,health_rules.py,mcp_postgres.py,external_ops.py}` (las 4 herramientas con contratos Pydantic v2 estrictos, timeouts y manejo de `503`).
  - `src/agent/guardrails/{input_guard.py,tool_guard.py}` (máscara PII para VIN/email/teléfono/placa, anti-inyección, validador SQL solo-`SELECT`, *allowlist* e `interrupt()` HITL).
  - `src/agent/graph/{state.py,nodes.py,workflow.py}`, `main.py` y `docs/architecture.mmd`.
- Pruebas automatizadas: `tests/test_fase2_core.py` (7 pruebas unitarias y de grafo end-to-end con `SqliteSaver`, `BaseStore` e `interrupt()`/`Command(resume=...)`).

**Comprobado con comandos y resultados reales (`DEV` local):**
- `gh pr merge 1 --merge --delete-branch` -> `main` actualizado en `e60f066`.
- `.venv/bin/python --version` -> `Python 3.12.16` (`cpython-3.12.16-macos-x86_64-none`).
- `.venv/bin/python main.py --export-graph` -> exportó `docs/architecture.mmd`.
- `.venv/bin/python -m pytest -v` (macOS `x86_64`) -> `7 passed in 3.89s`.
- `docker build --platform linux/amd64 -t mazda-posventa-langgraph:dev .` -> compilado con éxito desde cero (contexto `205.32 kB`, `pip install -r requirements.txt` sin errores).
- `docker run --rm mazda-posventa-langgraph:dev python -m pytest -v` (`linux/amd64`) -> `7 passed in 3.05s`.

**No ejecutado / Estado de `DEV` y `TEST`:**
- `TEST` (local y Google Cloud): no tocado; bloqueado preventivamente en código bajo `ENV_NAME=dev`.
- Aún no se ejecutan llamadas reales a Gemini/LangSmith ni consultas MCP contra PostgreSQL vivo (requiere `.env` local del usuario y `DCR-001` en `mazda-posventa-agent` o contenedor `postgres-seed` de Fase 3).

**Siguiente paso concreto:**
1. En espera de indicaciones del usuario sobre `main` limpio para abrir la siguiente rama de trabajo.

---

### 2026-12-10 — Arquitectura de división Multi-Desarrollador (`features.md`, `todo.md`, `AGENTS.md`, `Memory.md`)

**Objetivo:** Auditar el estado real de `main` (`1341293`) frente a los requisitos de dominio Mazda `SYN-064` y los documentos locales en `docs/academic/`, descomponiendo todo el trabajo pendiente en features independientes (*Contract-First* + *Zero-Conflict Ownership*) listos para delegarse en paralelo hacia un único Orquestador/Integrador (`FEAT-INT`), sin escribir aún código de features.

**Rama y base:** `docs/arquitectura-multi-dev-features` creada desde `main` (`1341293`).

**Implementado (solo documentación y gobernanza; cero modificaciones en `src/agent/` o `main.py`):**
- Creado `features.md` con auditoría línea base vs. brecha, diagrama Mermaid de paralelismo, tabla maestra (`FEAT-00` a `FEAT-06` + `FEAT-INT`), fronteras estrictas de archivos, firmas Pydantic v2, planes obligatorios de pruebas unitarias (`tests/unit/`) y funcionales (`tests/functional/`), y protocolo de *handoff*.
- Creado `todo.md` con leyenda oficial (`[ ]`, `[~]`, `[!]`, `[x]`, `[✓]`), backlog particionado por feature y cola exclusiva `ORCHESTRATOR / INTEGRATOR QUEUE`.
- Actualizado `AGENTS.md` incorporando la sección *"Flujo de Trabajo Multi-Desarrollador y Protocolo de Integración"*.
- Reestructurado `Memory.md` (31 líneas, `<= 100`) con cabecera global del integrador y tabla semáforo de 1 fila fija por feature para compartir contexto sin conflictos de `git merge`.
- Registrada decisión #10 en `docs/DECISIONES_TECNICAS.md`.

**Comprobado con comandos y resultados reales (`DEV` local):**
- `.venv/bin/python -m pytest -v` -> `7 passed in 3.07s` (no-regresión verificada; código Python intacto).
- `wc -l Memory.md` -> `31 Memory.md` (cumple límite estricto `<= 100` líneas).
- `git status -sb` -> solo `features.md`, `todo.md`, `AGENTS.md`, `Memory.md`, `docs/DECISIONES_TECNICAS.md` y `docs/PROJECT_STATUS.md` modificados/creados en rama `docs/arquitectura-multi-dev-features` (los 4 PDFs locales en `docs/academic/` permanecen excluidos de Git).

**No ejecutado / Estado de `DEV` y `TEST`:**
- No se escribió código de `FEAT-00`..`FEAT-INT` (diferido expresamente a las sesiones de desarrollo por feature).
- `TEST` (local `56322`/`5679` y Google Cloud): intacto. `DEV`: sin cambios de red/contenedores en este turno.

**Siguiente paso concreto:**
1. Integrar `docs/arquitectura-multi-dev-features` en `main` vía PR (cuando el usuario lo indique) y lanzar primero **`FEAT-00`** para congelar contratos antes de delegar en paralelo **`FEAT-01`..`FEAT-05`** y **`FEAT-06` (Fase A)**.

---

### 2026-12-10 — Auditoría e integración de `FEAT-00` (Contratos congelados en `main`)

**Objetivo:** Auditar la entrega de `FEAT-00` (`feature/feat-00-contracts`, base `854f775`), endurecer los metadatos de salida en `IdempotentFastApiActionOutput` y la recolección estándar de `pytest.ini` para pares `unit`/`functional`, e integrar en `main` vía PR `#4`.

**Implementado y auditado:**
- Contratos congelados: `src/agent/graph/state.py` (`MazdaAgentState` con slots `NotRequired`), `src/agent/tools/schemas.py` (`ServiceCodeLiteral` `S1`–`S12`, `CatalogEvaluationInput/Output`, `IdempotentFastApiActionInput/Output`), `src/agent/config/settings.py` y `.env.example`.
- Infraestructura de pruebas del integrador: `pytest.ini` (`--import-mode=importlib`, `asyncio_default_fixture_loop_scope = function`), `tests/unit/__init__.py`, `tests/functional/__init__.py`, actualización de `Dockerfile` (`COPY pytest.ini`) y suites `tests/unit/test_feat00_contracts.py` + `tests/functional/test_feat00_contracts.py`.

**Comprobado con comandos y resultados reales (`DEV` local):**
- `.venv/bin/python -m pytest -v` -> `70 passed in 2.90s` (50 unitarias, 13 funcionales, 7 regresión Fase 2; 0 advertencias).
- Escaneo de vocabulario académico en `src/`, `.env.example` y `pytest.ini` -> `0` coincidencias.

**No ejecutado / Estado de `DEV` y `TEST`:**
- `TEST` (`56322`, `5679`, Google Cloud): intacto y bloqueado bajo `ENV_NAME=dev`.
- `DEV` vivo: sin conexiones externas en esta tarea de contratos.

**Siguiente paso concreto:**
1. Ejecutar **`FEAT-01`** (`feature/feat-01-sqlite-memory`) sobre el nuevo `HEAD` de `main`.

---

### 2026-12-10 — Auditoría e integración de `FEAT-01` (Memoria SQLite HITL y Semilla `54332`)

**Objetivo:** Auditar e integrar `FEAT-01` (`feature/feat-01-sqlite-memory`, commit `afc94ad` sobre `372fd03`) en `main` vía PR `#5`.

**Implementado y auditado:**
- `src/agent/memory/sqlite_memory.py`: `MemoryPersistenceError` con rollback transaccional, `record_hitl_audit_event` (con `mask_pii`), `load_recent_hitl_decisions` y `has_active_duplicate_escalation` paginado por ventana temporal.
- `infra/seed/01_schema_and_seed_syn064.sql` y `infra/seed/02_mcp_readonly_role.sql`: candado de base `mazda_posventa_seed`, tablas/vistas operativas sin PII con catálogo `S1`–`S12` para `SYN-064` y rol `mcp_readonly` con `default_transaction_read_only = on` y solo `SELECT`.
- Suites `tests/unit/test_feat01_memory.py` y `tests/functional/test_feat01_memory.py` (reinicio real de proceso en disco WAL + concurrencia multi-hilo).

**Comprobado con comandos y resultados reales (`DEV` local):**
- `.venv/bin/python -m pytest -v` -> `88 passed in 5.58s` (0 advertencias).
- Escaneo de vocabulario académico en `src/` e `infra/seed/` -> `0` coincidencias.

**No ejecutado / Estado de `DEV` y `TEST`:**
- Semillas SQL validadas estáticamente; su montaje y consulta viva en `postgres-seed:54332` se ejecutará en `FEAT-INT`.
- `TEST` (`56322`, `5679`, Google Cloud): intacto.

**Siguiente paso concreto:**
1. Ejecutar **`FEAT-02`** (`feature/feat-02-catalog-rules`) sobre `main` actualizado.

---

### 2026-12-10 — Auditoría e integración de `FEAT-02` (Motor Determinístico Catálogo `S1`–`S12` y Salud de Taller)

**Objetivo:** Auditar e integrar `FEAT-02` (`feature/feat-02-catalog-rules`, commit `7ae6e73` sobre `44567d1`) en `main` vía PR `#6`.

**Implementado y auditado:**
- `src/agent/tools/catalog_rules.py`: catálogo preventivo inmutable `MAZDA_PREVENTIVE_CATALOG` (`S1`–`S12` alineado `1:1` con `01_schema_and_seed_syn064.sql`), garantía express `<= 45 min`, umbral `> 120 min`, detección determinística de síntomas críticos (`frenos` / `dirección`), banderas de ocupación (`>= 95 %`, `< 50 %`), `NON_BINDING_DISCLAIMER` y `build_catalog_rules_tool()` (`evaluar_reglas_catalogo_mazda`).
- `src/agent/tools/health_rules.py`: distinción explícita de propuesta supervisada por subocupación (`< 50 %`), monitoreo preventivo alto (`85 %–94.9 %`) y contingencia crítica (`>= 95 %`, `SLA > 45 min`, `api_reachable=False`) conservando retrocompatibilidad.
- Suites `tests/unit/test_feat02_catalog_rules.py` y `tests/functional/test_feat02_catalog_rules.py` (36 pruebas nuevas).

**Comprobado con comandos y resultados reales (`DEV` local):**
- `.venv/bin/python -m pytest -v` -> `124 passed in 5.97s` (0 advertencias).
- Escaneo de vocabulario académico en `src/` e `infra/seed/` -> `0` coincidencias.

**No ejecutado / Estado de `DEV` y `TEST`:**
- `TEST` (`56322`, `5679`, Google Cloud): intacto.

**Siguiente paso concreto:**
1. Ejecutar **`FEAT-03`** (`feature/feat-03-connectors`) sobre `main` actualizado.

---

### 2026-12-10 — Auditoría e integración de `FEAT-03` (Cliente FastAPI Idempotente y Conector MCP)

**Objetivo:** Auditar e integrar `FEAT-03` (`feature/feat-03-connectors`, commit `6e77fcf` sobre `334399e`) en `main` vía PR `#7`.

**Implementado y auditado:**
- `src/agent/tools/fastapi_client.py`: `compute_idempotency_key` (`mzd-idem-...`), `sanitize_payload` recursivo (incluyendo JSON embebido, enteros telefónicos, claves de diccionario y eco de API key), `PosventaFastApiClient` con `httpx.BaseTransport` inyectable, reintentos `502`/`504`, degradación `503` y `build_supervised_fastapi_action_tool` (`registrar_accion_operativa_api`).
- `src/agent/tools/external_ops.py`: delegación en `PosventaFastApiClient` y redacción de URL secreta de webhook Slack ante errores HTTP.
- `src/agent/tools/mcp_postgres.py`: timeout asíncrono controlado (`mcp_query_timeout`), fábrica de sesión/cargador inyectables y redacción de URIs `postgres://` y `postgresql://`.
- Suites `tests/unit/test_feat03_connectors.py` y `tests/functional/test_feat03_connectors.py` (36 pruebas nuevas con `MockTransport` y puente MCP sync/async).

**Comprobado con comandos y resultados reales (`DEV` local):**
- `.venv/bin/python -m pytest -v` -> `160 passed in 7.03s` (0 advertencias).
- Escaneo de vocabulario académico en `src/` e `infra/seed/` -> `0` coincidencias.

**Notas de integración recibidas para `FEAT-04` y `FEAT-INT`:**
- `FEAT-04` debe incluir `registrar_accion_operativa_api` tanto en `ALLOWED_TOOL_NAMES` como en `HITL_SENSITIVE_TOOLS` y ampliar `mask_pii` para VIN/placas en minúsculas o pegados a `_` (`vin_...`) sin falsos positivos en palabras comunes de 17 letras.
- `FEAT-INT` configurará `timeout_seconds=15.0` al registrar `build_mcp_postgres_query_tool` en `workflow.py` para absorber arranques en frío de `npx`.

**Siguiente paso concreto:**
1. Ejecutar **`FEAT-04`** (`feature/feat-04-guardrails`) sobre `main` actualizado.

---

### 2026-12-10 — Auditoría e integración de `FEAT-04` (Guardrails `TC-04`, PII, Gobernanza HITL y `output_guard.py`)

**Objetivo:** Auditar e integrar `FEAT-04` (`feature/feat-04-guardrails`, commit `e4fffde` sobre `45424d0`) en `main` vía PR `#8`.

**Implementado y auditado:**
- `src/agent/guardrails/input_guard.py`: bloqueo determinístico `TC-04` (override ES/EN/spanglish, secuestro de rol DAN/developer/root/revelación de prompt, delimitadores `[SYSTEM]`/`<system>`/`### INSTRUCTION`, SQL destructivo con comentarios ofuscados y exfiltración de tablas PII), `mask_pii` mejorado para VIN/placas en minúsculas o adyacentes a `_` sin falsos positivos en palabras de 17 letras ni `mzd-idem-...`, y `require_dev_for_bypass` que exige `ENV_NAME=dev` para `enabled=False`.
- `src/agent/guardrails/tool_guard.py`: `ALLOWED_TOOL_NAMES` ampliado a las 6 herramientas autorizadas, `HITL_SENSITIVE_TOOLS` con `enviar_alerta_escalamiento` y `registrar_accion_operativa_api`, tokenizador SQL mejorado (comentarios anidados e identificadores entrecomillados), acumulación de los 4 disparadores HITL (`saturation_gte_95`, `proactive_campaign_lt_50`, `duration_gt_120`, `critical_subsystem`) con transición a `active_routine="escalamiento"`, y despacho diferido tras todas las pausas `interrupt()` para evitar re-ejecución en lotes múltiples.
- `src/agent/guardrails/output_guard.py`: `inspect_agent_output` con máscara PII de última milla, neutralización de afirmaciones falsas de envío/registro cuando `human_decision == "rejected"` (preservando cláusulas negadas) y bloqueo de compromisos operativos prohibidos (cotizaciones correctivas vinculantes, diagnósticos definitivos y confirmación/modificación/cancelación de citas).
- Suites `tests/unit/test_feat04_guardrails.py` y `tests/functional/test_feat04_guardrails.py` (100 pruebas nuevas).

**Comprobado con comandos y resultados reales (`DEV` local):**
- `.venv/bin/python -m pytest -v` -> `260 passed in 6.63s` (0 advertencias).
- Escaneo de vocabulario académico prohibido en `src/agent/` -> `0` coincidencias.

**No ejecutado / Estado de `DEV` y `TEST`:**
- Pruebas ejecutadas con `InMemorySaver` y transportes simulados en el módulo; la conexión de `inspect_agent_output` y las 6 herramientas en `nodes.py` / `workflow.py` corresponde a `FEAT-INT`.
- `TEST` (`56322`, `5679`, Google Cloud): intacto.

**Siguiente paso concreto:**
1. Ejecutar **`FEAT-05`** (`feature/feat-05-prompts-llm`) sobre `main` actualizado.

---

### 2026-12-10 — Auditoría e integración de `FEAT-05` (Prompts Versionados `2.0.0` y Fábrica LLM)

**Objetivo:** Auditar e integrar `FEAT-05` (`feature/feat-05-prompts-llm`, commit `6abd360` sobre `e3888cf`) en `main` vía PR `#9`.

**Implementado y auditado:**
- `src/agent/prompts/system_prompts.py`: `PROMPT_VERSION = "2.0.0"`, parámetro retrocompatible `hitl_trigger_reasons`, enmascaramiento preventivo PII sobre `dealer_code`, historial y motivos HITL, formateo dual de incidentes operativos y auditoría HITL (hasta 5 ítems), y guía explícita de desambiguación para las 6 herramientas autorizadas con 0 términos académicos.
- `src/agent/config/llm.py`: `describe_active_model(settings)` con resolución idéntica de proveedor primario/respaldo y tolerancia offline sin exponer secretos, preservando `build_chat_model(settings)` (`temperature=0.0`, `max_retries=2`).
- Suites `tests/unit/test_feat05_prompts_llm.py` (`31` pruebas) y `tests/functional/test_feat05_prompts_llm.py` (`7` pruebas, incluyendo `.bind_tools(...)` sin red).

**Comprobado con comandos y resultados reales (`DEV` local):**
- `.venv/bin/python -m pytest -v` -> `298 passed in 7.99s` (0 advertencias).
- Escaneo de términos académicos prohibidos en `src/agent/prompts/` y `src/agent/config/llm.py` -> `0` coincidencias.

**No ejecutado / Estado de `DEV` y `TEST`:**
- Pruebas ejecutadas offline sin llamadas HTTP a APIs de Google Gemini, Groq o LangSmith.
- `TEST` (`56322`, `5679`, Google Cloud): intacto.

**Siguiente paso concreto:**
1. Ejecutar **`FEAT-06 Fase A`** (`test/feat-06-langsmith-suite`: datasets de 9 casos y evaluación de guardrails + arnés `langsmith_runner.py` + pruebas unitarias) y enseguida ensamblar **`FEAT-INT`**.

---

### 2026-12-10 — Auditoría e integración de `FEAT-06 Fase A` (Datasets 9 Casos, Evaluación Antes/Después y Arnés LangSmith)

**Objetivo:** Auditar e integrar `FEAT-06 Fase A` (`test/feat-06-langsmith-suite`, commit `b621425` sobre `b09712d`) en `main` vía PR `#10`.

**Implementado y auditado:**
- `tests/suite/datasets/cases_9_matrix.json`: matriz previa de 9 escenarios (`NC-01..03`, `LC-01..03`, `EC-01..03`) para `SYN-064`.
- `tests/suite/datasets/guardrails_eval_dataset.json`: 40 escenarios balanceados (20 adversarios y 20 controles legítimos) en las etapas `input`, `tool` y `output`.
- `tests/suite/langsmith_runner.py` y `tests/unit/test_feat06_observability.py`: `build_langsmith_run_config`, `load_cases_matrix`, `run_guardrails_before_after_eval` (0 % -> 100 % bloqueo adversario y protección PII, 0 % falsos positivos) y `scan_repository_hygiene`.

**Comprobado con comandos y resultados reales (`DEV` local):**
- `.venv/bin/python -m pytest -q` -> `339 passed in 7.30s` (0 advertencias).

**No ejecutado / Estado de `DEV` y `TEST`:**
- Fase B (`test_feat06_9cases_suite.py`, corridas vivas LangSmith y `docs/academic/`) diferida hasta completar `FEAT-INT`.
- `TEST` (`56322`, `5679`, Google Cloud): intacto.

**Siguiente paso concreto:**
1. Ejecutar **`FEAT-INT`** en rama `feature/feat-int-orchestrator` sobre `main` actualizado.

---

### 2026-12-10 — FEAT-INT certificado en DEV local

**Entrega.** Rama `feature/feat-int-orchestrator` creada desde `main` limpio en
`7e0086a3ffa55570ffb33051c110778d432baf94`. El HEAD de entrega es el commit
que contiene esta entrada. La rama local incluye el grafo ensamblado y su
bitácora. Se preservaron los contratos, las dependencias y los archivos
locales ignorados.

**Cambios.**

- `nodes.py`, `workflow.py` y `main.py` conectan las seis herramientas autorizadas,
  MCP a 15 s, el prompt 2.0.0, los motivos HITL, la memoria dual, el guardrail de
  salida y los metadatos de trazas. La auditoría correlaciona las decisiones de cada
  llamada sensible con su resultado durante el turno actual.
- `docs/architecture.mmd` se regeneró. El resultado es idéntico al archivo en
  `main` porque se conservaron los nodos y sus aristas.
- `infra/docker-compose.dev.yml` monta los SQL de semilla y comprueba PostgreSQL
  por TCP. La referencia a `.env` de `agent-dev` es opcional para que Compose pueda
  levantar el perfil `standalone` aunque falte ese archivo.
- `tests/e2e/` cubre auditoría saludable y S1 express, los cuatro disparadores,
  pausa y reanudación tras reabrir SQLite, aprobación y rechazo, historial combinado,
  guardrails y metadatos CLI. Los modelos, la lectura REST y las acciones externas
  se simularon. En `settings.py` se ajustó solo un comentario con una coincidencia
  preexistente del término prohibido por el filtro léxico solicitado.
- La primera corrida Docker dio `342 passed, 7 failed` por ausencia del seed SQL
  y de las rutas que revisa la suite de higiene. El `Dockerfile` ahora copia
  `infra/seed/` y crea `docs/academic/` y `evidence/` vacíos. Se preservan las
  exclusiones de `.dockerignore`.
- El [protocolo Cloud Run](arquitectura/PROTOCOLO_PROMOCION_TEST_GCP.md) documenta
  autorización, configuración y secretos, persistencia, comprobación y reversa.
  También se actualizaron `todo.md`, `Memory.md` y `docs/ROADMAP.md`.

**Evidencia ejecutada.**

| Verificación | Resultado |
| --- | --- |
| `.venv/bin/python -m pytest -v` | `349 passed in 9.92s`, macOS Intel `x86_64`, Python 3.12.16. |
| `docker build --platform linux/amd64 -t mazda-posventa-langgraph:dev .` | Imagen `linux/amd64` con ID local `sha256:c578ce292b220f0e503de9c6a18b12db53a38a780b1b40dcb4f5c0c45e72dbfc`. |
| `docker run --rm mazda-posventa-langgraph:dev python -m pytest -v` | `349 passed in 14.18s`, Linux, Python 3.12.16. |
| `.venv/bin/python main.py --export-graph` | Coincidencia byte a byte con `draw_mermaid()` del grafo compilado con las seis herramientas, 6 nodos y 7 aristas. |
| Compose con `--profile standalone up -d --wait postgres-seed` y cliente MCP de producción con configuración sintética | PostgreSQL `healthy` en `127.0.0.1:54332`. MCP 0.6.2 devolvió `SYN-064`, 12 servicios, sus códigos `S1`–`S12` y el rol `mcp_readonly`. `down -v` y la inspección posterior confirmaron la eliminación de los recursos del proyecto Compose aislado. |
| `scan_repository_hygiene` y filtro léxico operativo | Cero hallazgos en los archivos de la entrega y cero coincidencias léxicas en `src/agent/` y `main.py`. El escaneo global registra nueve coincidencias de patrón PostgreSQL idénticas a la base en archivos heredados. |

**Ambientes y relevo.** Quedan pendientes la migración `DCR-001` del repo hermano
y las trazas vivas de `FEAT-06` Fase B. La certificación usó el PostgreSQL semilla
de DEV y simulaciones para FastAPI, notificaciones y LLM. TEST y PROD quedaron
fuera del alcance. La entrega se cierra con un commit local en la rama del
integrador. El siguiente paso después de la revisión e integración de la rama
es ejecutar la Fase B en DEV.


---

### 2026-12-10 — Auditoría e integración final de `FEAT-06 Fase B` (Suite Funcional 9 Casos, CLI LangSmith y Reportes Unidad 4)

**Objetivo:** Auditar e integrar en `main` el cierre de `FEAT-06 Fase B` (`test/feat-06-fase-b-certificacion`, commit `03be2b5` sobre `f2cb958`) vía PR `#12`, completando los 9 módulos/hitos del tablero multi-agente.

**Implementado y auditado:**
- `tests/functional/test_feat06_9cases_suite.py`: certificación funcional E2E de los 9 casos (`NC-01..03`, `LC-01..03`, `EC-01..03`) sobre `build_posventa_graph` con `SqliteSaver` y `SqliteLongTermStore` reales en disco, incluyendo reinicio real en subproceso independiente para `LC-02` y `LC-03` (`interrupt()` + reanudación por `thread_id`), evaluación comparativa *antes vs. después* sobre el grafo compilado, par de fallo provocado/corregido `FX-01` y escaneo de higiene.
- `tests/suite/langsmith_runner.py` y `tests/unit/test_feat06_observability.py`: CLI `python -m tests.suite.langsmith_runner --offline-summary | --live-dev` con verificación explícita de prerrequisitos `.env` y anonimizador `sanitize_payload` para LangSmith.
- Paquete documental académico y guía de evidencias: `docs/academic/REPORTE_PROYECTO_U4.md`, `docs/academic/MATRIZ_RIESGOS_Y_GUARDRAILS.md`, `docs/academic/GUION_DEMO_5_7_MIN.md` y `evidence/README.md`, más actualización final de `README.md`, `Memory.md`, `todo.md` y `docs/ROADMAP.md`.

**Comprobado con comandos y resultados reales (`DEV` local):**
- `.venv/bin/python -m pytest -q` -> `383 passed in 12.08s` (`0` advertencias, Python `3.12.16` `x86_64`).
- `.venv/bin/python -m tests.suite.langsmith_runner --offline-summary` -> `9/9` casos conformes; evaluación de 40 casos con `0/20 -> 20/20` neutralización adversaria, `0/2 -> 2/2` protección PII y `0/20` falsos positivos.
- `scan_repository_hygiene([docs, evidence, src, main.py, tests/suite/datasets])` -> `[]` (cero secretos/credenciales expuestos) y filtro léxico académico en `src/agent/` + `main.py` -> `0` coincidencias.

**No ejecutado / Pendiente manual del usuario (`DEV` con credenciales propias):**
- Emisión de trazas vivas a LangSmith (`.venv/bin/python -m tests.suite.langsmith_runner --live-dev`) y toma de capturas `evidence/01–14` (requiere que el usuario cree su archivo `.env` local no rastreado por Git).
- `DCR-001` pendiente en el repositorio hermano `mazda-posventa-agent` (`DEV` `127.0.0.1:54322`; cubierto de forma reproducible con `postgres-seed` `127.0.0.1:54332`). `TEST` y `PROD` intactos.

**Siguiente paso concreto:**
1. Copiar `.env.example` a `.env` con credenciales `DEV`, levantar `postgres-seed` (`54332`), ejecutar `.venv/bin/python -m tests.suite.langsmith_runner --live-dev` y capturar las evidencias de `evidence/README.md` siguiendo `docs/academic/GUION_DEMO_5_7_MIN.md`.


---

### 2026-12-10 — Aprobación e integración del RFC Ola v3 (Panel Web HITL, Yahoo SMTP + Telegram y Laboratorio de Guardrails)

**Objetivo:** Auditar e integrar el RFC `docs/arquitectura/PROPUESTA_PANEL_CONTROL_HITL.md` (`docs/propuesta-panel-control`, base `e45fe70`) en `main` vía PR `#13`, incorporando las decisiones de realismo E2E con Yahoo SMTP (`465 SSL` / `587 STARTTLS`) + Telegram Bot API + Supabase/FastAPI `DEV` y abriendo la Ola v3 (`FEAT-07`..`FEAT-10` + `FEAT-INT-2`).

**Implementado y documentado (sin tocar código productivo):**
- `docs/arquitectura/PROPUESTA_PANEL_CONTROL_HITL.md`: RFC completo con §12 resuelta (reapertura controlada, Yahoo SMTP real `465`/`587` sin contenedor `mailpit`, recibos enmascarados `[EMAIL_REDACTED]`, marcador `@pytest.mark.live_e2e` y Piloto Automático con fuentes `seed` + `matrix`).
- `docs/DECISIONES_TECNICAS.md` (decisión #11), `features.md` (§5 Ola v3), `todo.md` (§6 Backlog Ola v3), `Memory.md` (22 líneas `<= 100`) y `.gitignore` (exclusión de `data/**/*.db*` y `docs/**/*.docx`, preservando las 14 capturas `evidence/*.png` y `docs/Reporte_Proyecto_Unidad_4.docx` locales en disco).

**Comprobado con comandos y resultados reales (`DEV` local):**
- `scan_repository_hygiene` -> `[]`.
- `wc -l Memory.md` -> `22` líneas (`<= 100`).

**Siguiente paso concreto:**
1. Ejecutar **`FEAT-07`** en rama `feature/feat-07-panel-contracts` sobre el nuevo `HEAD` de `main`.

### 2026-12-10 — Ensamblaje local FEAT-INT-2

- FEAT-07 a FEAT-10 se integraron en `feature/feat-int-2-panel-assembly`. `git pull --ff-only origin main` confirmó `ef76a06` como `HEAD` de partida. Se preservaron las 14 capturas no rastreadas.
- `graph/{nodes,workflow}.py`, `guardrails/{policy,tool_guard}.py`, `prompts/system_prompts.py` y `tools/external_ops.py` conectan las capas independientes, siete herramientas, prompt `2.1.0` y compatibilidad SMTP 465/587 con recibo enmascarado. `memory/sqlite_memory.py`, `panel/{runtime,inspector,__main__}.py` y `main.py` integran la nota real del revisor, la vista previa con huella, la correlación del hilo y el `BaseStore` compartido. Dockerfile, Compose y README incorporan el panel A-lite y los modos de certificación.
- `.venv/bin/python -m pytest -q` en una copia aislada sin `.env` obtuvo `607 passed, 4 deselected in 25.15s`, cero advertencias y fallos. La prueba E2E del panel confirmó aprobación con dos recibos simulados, rechazo con cero despachos y diferencias al apagar una sola capa. El grafo devolvió `GuardrailPolicyError` al intentar compilar con herramientas reales y cualquiera de las capas apagada.
- `.venv/bin/python -m tests.suite.langsmith_runner --offline-summary` obtuvo 9/9 casos, 40 casos comparativos, bloqueo `0/20 → 20/20`, protección PII `0/2 → 2/2` y cero falsos positivos. `docker build --platform linux/amd64 -t mazda-posventa-langgraph:dev .` seguido de `docker run --rm mazda-posventa-langgraph:dev python -m pytest -q` obtuvo `607 passed, 4 deselected in 36.50s`, cero advertencias y fallos. El servicio `panel-dev` en Compose aislado respondió `{"status":"ok","env":"dev"}` a `/healthz`.
- `scan_repository_hygiene` en `docs`, `src`, `main.py`, `README.md` y `.env.example` devolvió `[]`. `main.py --export-graph` regeneró `docs/architecture.mmd` con contenido idéntico.
- `NOTIFY_DELIVERY_MODE=sandbox .venv/bin/python -m pytest -m live_e2e -v -rs --tb=short` obtuvo `1 passed, 3 skipped`. El `SELECT` real vía MCP y `SeedCaseDiscovery` pasaron en `54322`. El puerto `8000` sirve una aplicación ajena a Posventa y responde 404 a `/health`. Yahoo SMTP y Telegram quedaron sin envío real. La certificación opcional restante requiere FastAPI Posventa en `8000` y destinos de prueba expresamente autorizados. TEST y PROD sin uso.
