# Agente Ambiental Posventa Mazda (`mazda-posventa-langgraph`)

> Prototipo académico de agente ambiental con estado (**Python + LangGraph + MCP + LangSmith**), complemento del ecosistema [mazda-posventa-agent](https://github.com/rodolfo010385ia/mazda-posventa-agent). Utiliza exclusivamente datos sintéticos y **no** se conecta a sistemas productivos de Mazda.

## Estado actual
El agente y el panel web se ejecutan en `DEV` con Python `3.12` y contenedor `python:3.12-slim` (`linux/amd64`).

- `StateGraph` con 7 herramientas autorizadas y prompt `2.1.0`. `notificar_contacto_sintetico` se suma a `query` MCP solo `SELECT`, `consultar_estado_operativo_api`, `evaluar_salud_taller`, `evaluar_reglas_catalogo_mazda` `S1`–`S12`, `enviar_alerta_escalamiento` y `registrar_accion_operativa_api` idempotente.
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

## Panel web HITL en `DEV`

```bash
python -m src.panel
```

Abre [el panel local](http://127.0.0.1:8765). El piloto arranca en pausa. El catálogo de matriz permite ejecutar ticks en sandbox y consultar la bandeja, las decisiones y los recibos desde el inspector. Para activar el comparador y sus tres controles independientes, configura `ENV_NAME=dev` y `PANEL_GUARDRAIL_LAB_ENABLED=true`. El laboratorio aísla las corridas en SQLite y usa conectores simulados.

```bash
docker compose -p mazda-posventa-panel-dev -f infra/docker-compose.dev.yml --profile panel up -d --build panel-dev
curl -fsS http://127.0.0.1:8765/healthz
```

Para usar servicios `DEV` del host desde el contenedor, configura sus URLs con `host.docker.internal` y los puertos locales de `DEV`. Para aprobar una notificación dual desde la CLI, añade `--preview-sha256` con la huella que aparece en la pausa revisada.

### Certificación optativa con servicios `DEV`

```bash
.venv/bin/python -m pytest -m live_e2e -v
```

La suite comprueba lecturas MCP y descubrimiento de casos en `54322` o `54332`, y consulta `/health` de FastAPI en `8000`. Si habilitas `NOTIFY_DELIVERY_MODE=live_test` y configuras credenciales y destinos de prueba autorizados, la suite aprueba el envío de una plantilla sintética por cada canal configurado. Para comprobar solo las lecturas, añade `-k 'mcp or fastapi'`. La ejecución ordinaria de `pytest` excluye el marcador `live_e2e`.
