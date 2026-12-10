# Agente Ambiental Posventa Mazda (`mazda-posventa-langgraph`)

> Prototipo académico de agente ambiental con estado (**Python + LangGraph + MCP + LangSmith**), complemento del ecosistema [mazda-posventa-agent](https://github.com/rodolfo010385ia/mazda-posventa-agent). Utiliza exclusivamente datos sintéticos y **no** se conecta a sistemas productivos de Mazda.

## Estado actual
Repositorio inicializado con su estructura base, gobernanza (`AGENTS.md`), memoria operativa (`Memory.md`), hoja de ruta (`docs/ROADMAP.md`) y contratos de arquitectura. La implementación modular en `src/agent/` se desarrollará por fases en ramas `feature/...`.

## Arquitectura prevista
- **Orquestación:** `langgraph` (`StateGraph`, estado mínimo `MazdaAgentState`, rutinas especializadas, `interrupt()` humano y `recursion_limit=8`).
- **Memoria dual local:** `SqliteSaver` (`data/checkpoints.db`) para reanudación tras `interrupt()`/reinicios + `BaseStore` en `sqlite3` (`data/long_term_store.db`).
- **LLM (capa gratuita):** `gemini-2.5-flash` / `gemini-flash-lite-latest` vía `langchain-google-genai` (intercambiable con `langchain-groq`).
- **Lecturas externas:** Protocolo **MCP** (`@modelcontextprotocol/server-postgres`, solo `SELECT`) y endpoints `GET` de FastAPI (`DEV`).
- **Acciones externas controladas:** Envío de alertas/correos de escalamiento únicamente tras aprobación humana explícita (`interrupt()`).
- **Observabilidad y seguridad:** Trazas en **LangSmith** y *guardrails* determinísticos en código (`guardrail_entrada` + `GuardedToolNode`).

## Requisitos previos (macOS Intel `x86_64` / Linux `amd64`)
- **Python `3.11` o `3.12`** (evitar `3.15` por compatibilidad de paquetes).
- **Node.js `20+`** con `npx` (para ejecutar el servidor MCP `@modelcontextprotocol/server-postgres`).
- **Docker / Docker Compose** (opcional para contenedor `linux/amd64` o PostgreSQL semilla autocontenido).

## Guía rápida de inicio (se completará conforme avance la Fase 2)
1. Clonar el repositorio y entrar a la carpeta:
   ```bash
   git clone https://github.com/rodolfo010385ia/mazda-posventa-langgraph.git
   cd mazda-posventa-langgraph
   ```
2. Crear entorno virtual con Python `3.12` (o `3.11`) e instalar dependencias fijas:
   ```bash
   python3.12 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Copiar `.env.example` a `.env` y completar credenciales de prueba (solo ambiente `DEV` local o sandbox). **Nunca subir `.env` a Git.**
4. Para seguimiento del proyecto, consultar:
   - [AGENTS.md](AGENTS.md)
   - [Memory.md](Memory.md)
   - [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md)
   - [docs/ROADMAP.md](docs/ROADMAP.md)
   - [docs/DECISIONES_TECNICAS.md](docs/DECISIONES_TECNICAS.md)
   - [docs/DB_CHANGE_REQUESTS.md](docs/DB_CHANGE_REQUESTS.md)
