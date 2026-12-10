# Memory.md — Relevo compartido (`mazda-posventa-langgraph`)

## Estado vigente: 2026-12-09 (Arranque y commit base en `main`)
- **Repositorio y Git:** `git init -b main` ejecutado localmente; remoto `origin` vinculado a `https://github.com/rodolfo010385ia/mazda-posventa-langgraph.git`; estructura inicial consolidada en el commit base de `main` (pendiente `git push -u origin main` y creación inmediata de rama de trabajo, sin más commits directos en `main`).
- **Propósito:** Agente Ambiental de Supervisión Operativa y Escalamiento Posventa en Python (**LangGraph + MCP + LangSmith**), complemento del ecosistema `mazda-posventa-agent`.
- **Estado del código (`implementado` vs `pendiente`):**
  - **Implementado:** gobernanza (`AGENTS.md`, `Memory.md`), bitácoras (`docs/`), plantillas (`README.md`, `.gitignore`, `.env.example`, `requirements.txt`, `Dockerfile`, `infra/docker-compose.dev.yml`) y paquetes vacíos (`src/agent/*`, `tests/`, `main.py` CLI base).
  - **Pendiente:** `.venv` con Python `3.12`, `.env` local, documentos de Fase 1 (`docs/arquitectura/`), lógica en `src/agent/` y suite `pytest`.
- **Comprobado en el host (`macOS 26.7.3` Intel `x86_64`, 2026-12-09):**
  - `python3` global es `3.15.2` (Homebrew). No existen `python3.11`, `python3.12`, `pyenv` ni `uv`.
  - Hallazgo clave de Homebrew en macOS 26 Intel: `brew info python@3.12` (y `python@3.11`, `uv`) reporta `bottle: false` (`Installs from source: yes`), por lo que `brew install python@3.12` compilaría `openssl@3`, `sqlite`, `xz` y CPython desde código fuente.
  - Ruta más limpia recomendada para Python `3.12` (`x86_64`): binario oficial precompilado de `uv` (`x86_64-apple-darwin`) + `uv python install 3.12` (`python-build-standalone`) + `uv venv --python 3.12 --seed .venv` (o `.pkg` oficial universal2 de `python.org`).
  - Disponibles `node v24.21.0`, `npx 11.19.0` y CLI `docker 29.9.3` (daemon de Docker Desktop apagado actualmente).
- **Estado de `DEV` / `TEST` y `mazda-posventa-agent`:**
  - `DEV`: sin servicios conectados aún desde este repo; pendiente `DCR-001` en `mazda-posventa-agent` (`main` en `f50d5fe`, rama `feature/mcp-readonly-role` solo en `DEV` local) o Postgres semilla `--profile standalone`.
  - `TEST`: congelado en `4396ce6` en `mazda-posventa-agent` (intocable sin autorización explícita).
- **Siguiente paso concreto:**
  1. Confirmar con el usuario `git push -u origin main` (si el remoto está vacío) y la ruta elegida para instalar Python `3.12` (`uv` precompilado vs `.pkg` / `brew`).
  2. Tras aprobación del plan de Fase 1, crear rama `docs/fase1-arquitectura` (o `feature/fase1-diseno`) desde `main` para documentar alcance, `MazdaAgentState`, 3 herramientas, flujo del grafo y seed sintético portable.
