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
