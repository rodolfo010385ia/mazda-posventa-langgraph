# Agente Ambiental Posventa Mazda (`mazda-posventa-langgraph`)

> Prototipo académico de agente ambiental con estado (**Python + LangGraph + MCP + LangSmith**), complemento del ecosistema [mazda-posventa-agent](https://github.com/rodolfo010385ia/mazda-posventa-agent). Utiliza exclusivamente datos sintéticos y **no** se conecta a sistemas productivos de Mazda.

## Estado actual
Fase 1 (arquitectura y contratos) y Fase 2 (núcleo modular en `src/agent/`, CLI en `main.py`, memoria dual SQLite, guardrails en código, `interrupt()` humano y dependencias fijadas en `requirements.txt`) implementadas y verificadas en `DEV` local sobre Python `3.12` (`x86_64` / `linux/amd64`).

## Guía rápida de inicio (`DEV` local)
1. Clonar el repositorio y entrar a la carpeta:
   ```bash
   git clone https://github.com/rodolfo010385ia/mazda-posventa-langgraph.git
   cd mazda-posventa-langgraph
   ```
2. Crear entorno virtual con Python `3.12` (o `3.11`) e instalar dependencias fijas con `pip`:
   ```bash
   python3.12 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   ```
3. Copiar `.env.example` a `.env` y completar credenciales de prueba (solo ambiente `DEV` local o sandbox). **Nunca subir `.env` a Git.**
4. Ejecutar verificaciones base y modos CLI:
   ```bash
   python main.py --export-graph
   python -m pytest -v
   python main.py --mode tick --thread-id syn-064-tick-01
   python main.py --mode chat --thread-id syn-064-chat-01 --prompt "Reporta la salud operativa de SYN-064"
   python main.py --resume --thread-id syn-064-tick-01 --decision approved
   ```
5. Ejecución equivalente en contenedor `linux/amd64` (paridad con Google Cloud Run):
   ```bash
   docker build --platform linux/amd64 -t mazda-posventa-langgraph:dev .
   docker run --rm mazda-posventa-langgraph:dev python -m pytest -v
   ```
6. Para seguimiento del proyecto, consultar:
   - [AGENTS.md](AGENTS.md)
   - [Memory.md](Memory.md)
   - [docs/arquitectura/DISENO_FASE1.md](docs/arquitectura/DISENO_FASE1.md)
   - [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md)
   - [docs/ROADMAP.md](docs/ROADMAP.md)
   - [docs/DECISIONES_TECNICAS.md](docs/DECISIONES_TECNICAS.md)
   - [docs/DB_CHANGE_REQUESTS.md](docs/DB_CHANGE_REQUESTS.md)
