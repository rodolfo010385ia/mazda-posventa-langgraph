# Memory.md — Relevo compartido (`mazda-posventa-langgraph`)

## Estado vigente: 2026-12-09 (Fase 1 documentada en rama `docs/fase1-arquitectura`)
- **Rama y Git:** `main` publicado en `origin/main` en `1a3fd10` (usando `gh auth git-credential` local con la cuenta activa `rodolfo010385ia`). Trabajo actual en rama `docs/fase1-arquitectura`.
- **Implementado en esta rama:**
  - `docs/arquitectura/DISENO_FASE1.md`: 3 tareas verificables, exclusiones, RF/RNF, matriz HITL, `MazdaAgentState`, contratos Pydantic v2 de **4 herramientas** (`query` MCP, `consultar_estado_operativo_api`, `evaluar_salud_taller`, `enviar_alerta_escalamiento` con `interrupt()`), diagrama Mermaid del `StateGraph` (`recursion_limit=8`) y contrato dual `DEV` (`54322` vía `DCR-001` vs. `54332` `standalone`).
  - `.env.example`: fijado `@modelcontextprotocol/server-postgres@0.6.2`.
  - Actualizados `docs/DECISIONES_TECNICAS.md` (#7 y #8), `docs/ROADMAP.md` y `docs/PROJECT_STATUS.md`.
- **Comprobado en el host (`macOS 26.7.3` Intel `x86_64`):**
  - `git push -u origin main` exitoso (`1a3fd10 -> origin/main`).
  - Docker Desktop encendido y verificado: `Docker 29.9.3 / 29.10.1`, `Docker Compose v5.8.1`.
  - Contenedor `supabase_db_mazda-posventa-agent` (`DEV` `127.0.0.1:54322`) activo y `healthy` (también corren contenedores `TEST` en `56322`/`5679`, estrictamente intocables).
  - `npm view @modelcontextprotocol/server-postgres version` -> `0.6.2`.
  - En host fuera de Docker solo existe `/usr/local/bin/python3` (`3.15.2`, sin comando `python`); dentro de Docker `python:3.12-slim` ya permite `python -m pip install -r requirements.txt`, y para `.venv` local falta instalar un binario Python `3.12` (`x86_64`).
- **Pendiente / Bloqueos:**
  - Fusionar `docs/fase1-arquitectura` vía PR a `main`.
  - Habilitar binario local Python `3.12` (si se desea `.venv` en host además del contenedor Docker `python:3.12-slim`) y fijar `requirements.txt` (`==`) al arrancar Fase 2.
  - Aplicar `DCR-001` desde el workspace hermano `mazda-posventa-agent` (solo en `DEV` `54322`) antes de conectar MCP a Supabase `DEV`.
- **Siguiente paso concreto:**
  1. Subir rama `docs/fase1-arquitectura` / abrir PR a `main` tras validación del usuario.
  2. Abrir rama `feature/fase2-core-agent` para fijar `requirements.txt` con `python -m pip install -r requirements.txt` (sobre Python `3.12`) e implementar `src/agent/` y `main.py`.
