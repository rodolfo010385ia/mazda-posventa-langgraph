# Agente Ambiental Posventa Mazda (`mazda-posventa-langgraph`)

> Prototipo académico de agente ambiental con estado (**Python + LangGraph + MCP + LangSmith**), complemento del ecosistema [mazda-posventa-agent](https://github.com/rodolfo010385ia/mazda-posventa-agent). Utiliza exclusivamente datos sintéticos y **no** se conecta a sistemas productivos de Mazda.

## Estado actual
Implementación completa (`FEAT-00` a `FEAT-06` + `FEAT-INT`) verificada en `DEV` local sobre Python `3.12.16` (`macOS Intel x86_64`) y contenedor `python:3.12-slim` (`linux/amd64`) con **`383` pruebas automatizadas en verde**:
- `StateGraph` con 6 herramientas autorizadas (`query` MCP solo `SELECT`, `consultar_estado_operativo_api`, `evaluar_salud_taller`, `evaluar_reglas_catalogo_mazda` `S1`–`S12`, `enviar_alerta_escalamiento` y `registrar_accion_operativa_api` idempotente).
- Memoria dual SQLite (`SqliteSaver` + `SqliteLongTermStore` con bitácora HITL), guardrails en 3 capas (`input_guard`, `tool_guard` con `interrupt()`, `output_guard`) y semilla PostgreSQL portable (`127.0.0.1:54332`, rol `mcp_readonly`).
- Suite de evaluación de 9 casos (`NC-01..03`, `LC-01..03`, `EC-01..03`), comparativa *antes vs. después* de 40 casos de guardrails y documentación académica en `docs/academic/`.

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
4. Ejecutar suite automatizada, evaluación offline, semilla PostgreSQL portable y modos CLI:
   ```bash
   python main.py --export-graph
   python -m pytest -v
   python -m tests.suite.langsmith_runner --offline-summary
   docker compose -f infra/docker-compose.dev.yml --profile standalone up -d --wait postgres-seed
   python main.py --mode tick --thread-id syn-064-tick-01
   python main.py --mode chat --thread-id syn-064-chat-01 --prompt "Reporta la salud operativa de SYN-064"
   python main.py --resume --thread-id syn-064-tick-01 --decision approved
   python -m tests.suite.langsmith_runner --live-dev
   ```
5. Ejecución equivalente en contenedor `linux/amd64` (paridad con Google Cloud Run):
   ```bash
   docker build --platform linux/amd64 -t mazda-posventa-langgraph:dev .
   docker run --rm mazda-posventa-langgraph:dev python -m pytest -v
   ```
6. Documentación clave del proyecto:
   - [AGENTS.md](AGENTS.md) · [Memory.md](Memory.md) · [features.md](features.md) · [todo.md](todo.md)
   - [docs/arquitectura/DISENO_FASE1.md](docs/arquitectura/DISENO_FASE1.md) · [docs/arquitectura/PROTOCOLO_PROMOCION_TEST_GCP.md](docs/arquitectura/PROTOCOLO_PROMOCION_TEST_GCP.md)
   - [docs/academic/REPORTE_PROYECTO_U4.md](docs/academic/REPORTE_PROYECTO_U4.md) · [docs/academic/MATRIZ_RIESGOS_Y_GUARDRAILS.md](docs/academic/MATRIZ_RIESGOS_Y_GUARDRAILS.md) · [docs/academic/GUION_DEMO_5_7_MIN.md](docs/academic/GUION_DEMO_5_7_MIN.md) · [evidence/README.md](evidence/README.md)
   - [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [docs/DECISIONES_TECNICAS.md](docs/DECISIONES_TECNICAS.md) · [docs/DB_CHANGE_REQUESTS.md](docs/DB_CHANGE_REQUESTS.md)
