# Estado del proyecto (`mazda-posventa-langgraph`)

> Bitácora operativa compartida para el usuario y los agentes de desarrollo en Google Antigravity. Actualizar al cerrar cada tarea relevante. Distinguir siempre entre actividades **planeadas**, **implementadas** y **comprobadas**.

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

**Rama y base:** PR `#1` fusionado en `main` (`e60f066`); desarrollo actual en `feature/fase2-core-agent`.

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
1. Publicar `feature/fase2-core-agent` y abrir/integrar PR `#2` hacia `main`.
2. Iniciar **Fase 3** (`infra/fase3-docker-dev-y-protocolo-test`): completar el seed autónomo de `postgres-seed` (`54332`) en `infra/docker-compose.dev.yml`, verificar lectura MCP real en `DEV` y documentar el protocolo formal de promoción `DEV -> TEST` hacia Google Cloud Run.
