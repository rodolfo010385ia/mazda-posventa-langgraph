# Decisiones técnicas (`mazda-posventa-langgraph`)

## Confirmadas

1. **Repositorio y workspace independientes respecto a `mazda-posventa-agent` (2026-12-09):**
   - **Opción elegida:** Crear `mazda-posventa-langgraph` como repositorio Git independiente y abrirlo en un workspace separado de Google Antigravity.
   - **Alternativa descartada:** Integrar LangGraph dentro de `mazda-posventa-agent` (monorepo).
   - **Razón:** Evita conflictos de dependencias en `requirements.txt` respecto al contenedor FastAPI de Cloud Run, impide colisión entre reglas de Unidad 3 (`n8n` + `DEV -> TEST` actual) y las de Unidad 4 (`src/agent/` separado de `docs/academic/`), protege el estado estable de `main`/`TEST`, y entrega un repositorio Python reproducible desde cero.
   - **Costo e impacto:** Posible desfase de reglas de dominio entre ambos repos; se mitiga leyendo catálogos/datos vivos vía MCP/FastAPI y centralizando solicitudes de esquema en `docs/DB_CHANGE_REQUESTS.md`.

2. **Enfoque del agente: Agente Ambiental de Supervisión Operativa y Escalamiento Posventa (2026-12-09):**
   - **Opción elegida:** Construir el complemento ambiental con ciclos (`tick`) y consultas bajo demanda que vigila la salud operativa del taller (`SYN-064`), correlaciona anomalías/saturación y escala alertas con `interrupt()` humano.
   - **Alternativa descartada:** Reimplementar desde cero el chatbot transaccional de reservas que ya resuelven `n8n` + Web/Telegram.
   - **Razón:** Evita duplicar `n8n`, evoluciona la llamada *stateless* previa de `api/monitoring_agent.py` hacia un agente con estado persistente en LangGraph, justifica de manera natural la memoria de corto y largo plazo y el bucle ambiental (`tick`), y reduce la fricción de pruebas y demostración en vivo.
   - **Costo e impacto:** Requiere coordinar con `mazda-posventa-agent` la lectura segura de indicadores y disponibilidad.

3. **Gobernanza de base de datos y frontera de solo lectura vía MCP (2026-12-09):**
   - **Opción elegida:** `mazda-posventa-agent` conserva la propiedad exclusiva del esquema DDL (`supabase/migrations/`). Este agente lee únicamente mediante `@modelcontextprotocol/server-postgres` con un rol `SELECT` restringido y endpoints `GET` de FastAPI, y realiza notificaciones/mutaciones solo por servicios controlados tras `interrupt()`.
   - **Alternativa descartada:** Permitir scripts SQL o escrituras directas desde el nuevo repositorio o desde el LLM.
   - **Razón:** Preserva las garantías de seguridad e invariantes P0 (`confirm_appointment_from_slot`, RLS, idempotencia) verificados en `mazda-posventa-agent`.
   - **Costo e impacto:** Requiere aplicar primero `DCR-001` en `mazda-posventa-agent` (en `DEV`) antes de conectar el MCP al Postgres local de Supabase.

4. **Versión de Python fijada en `3.11` / `3.12` e imagen `python:3.12-slim` (`linux/amd64`) (2026-12-09):**
   - **Opción elegida:** Exigir Python `3.11` o `3.12` para `.venv` y `python:3.12-slim` en contenedores, alineado con `Dockerfile` de `mazda-posventa-agent`.
   - **Alternativa descartada:** Usar `Python 3.15.2` instalado globalmente en el host.
   - **Razón:** `3.15.2` carece de *wheels* estabilizados para parte del ecosistema LangChain/LangGraph/Pydantic en macOS Intel `x86_64`, lo que compromete la reproducibilidad desde `README.md`.
   - **Costo e impacto:** Requiere instalar `python@3.12` en el equipo local o trabajar dentro del contenedor DEV.

5. **Memoria dual del agente en SQLite local + portabilidad del `README.md` (2026-12-09):**
   - **Opción elegida:** Persistir `SqliteSaver` (`data/checkpoints.db`) y `BaseStore` (`data/long_term_store.db`) localmente en SQLite (excluidos de Git), y contemplar en `infra/docker-compose.dev.yml` tanto la conexión a `DEV` de `mazda-posventa-agent` como un modo Postgres semilla autocontenido para ejecución limpia desde `README.md`.
   - **Alternativa descartada:** Guardar checkpoints de LangGraph dentro de Supabase de negocio o depender exclusivamente de toda la pila de Unidad 3 para arrancar el agente.
   - **Razón:** Mantiene limpias las tablas de negocio de U3, sobrevive reinicios del proceso local y permite que cualquier evaluador reproduzca el agente en una carpeta nueva.

6. **Política `DEV` primero, `TEST` congelado salvo autorización (2026-12-09):**
   - **Opción elegida:** Mantener el mismo protocolo de ambientes de `mazda-posventa-agent` (`DEV` local obligatorio; `TEST` solo lectura o promoción explícitamente autorizada con respaldo y plan de reversa).
   - **Alternativa descartada:** Probar directamente el cliente MCP o notificaciones contra `TEST`.
   - **Razón:** Protege los datos y demostraciones estables de `TEST` (`4396ce6`) ante iteraciones experimentales del agente.

7. **Desglose explícito en 4 herramientas operativas (3 lecturas/cálculo + 1 acción HITL) (2026-12-09):**
   - **Opción elegida:** Separar las capacidades del agente en 4 herramientas con contratos Pydantic v2 independientes (`query` MCP PostgreSQL `@modelcontextprotocol/server-postgres@0.6.2`, `consultar_estado_operativo_api` `GET` FastAPI `DEV`, `evaluar_salud_taller` determinística y `enviar_alerta_escalamiento` protegida por `interrupt()`).
   - **Alternativa descartada:** Acoplar la consulta HTTP `GET` de FastAPI dentro de `evaluar_salud_taller` (3 herramientas).
   - **Razón:** Mantiene `evaluar_salud_taller` como función pura 100 % determinística y fácil de probar en unit tests, aísla fallos de red/`503` en `consultar_estado_operativo_api` y mejora la observabilidad por herramienta en trazas de LangSmith.
   - **Costo e impacto:** Añade un paso potencial de *tool call* al grafo, cubierto holgadamente por `recursion_limit=8`.

8. **Instalación estándar con `python -m pip install -r requirements.txt` sobre Python `3.12` (2026-12-09):**
   - **Opción elegida:** Conservar `requirements.txt` (versiones fijas `==`) e instalación vía `python -m pip install -r requirements.txt` tanto en el contenedor `python:3.12-slim` (Docker Desktop activo) como dentro de `.venv` local creado con binario Python `3.12` (`x86_64`).
   - **Alternativa descartada:** Usar `python3` global del host (`3.15.2`) o migrar la gestión de paquetes del proyecto a un lockfile propietario distinto de `pip`.
   - **Razón:** Mantiene el mismo flujo operativo probado por el usuario en proyectos previos mientras respeta la restricción de Python `3.11`/`3.12` para *wheels* binarios (`pydantic-core`, `grpcio`, `langgraph-checkpoint-sqlite`).

9. **Paridad `DEV` local (`x86_64`) <-> contenedor `linux/amd64` pensando en promoción futura a Google Cloud `TEST` (2026-12-09):**
   - **Opción elegida:** Mantener simultáneamente `.venv` local con `cpython-3.12.16-macos-x86_64` para iteración rápida y `Dockerfile` `python:3.12-slim` (`linux/amd64`) con `.dockerignore` estricto, rutas SQLite parametrizables (`AGENT_CHECKPOINTS_DB` / `AGENT_STORE_DB`, adaptables a `/tmp/*.db` o volumen en Cloud Run), CLI no bloqueante compatible con Cloud Run Jobs y validador en código (`AgentSettings.validate_dev_isolation`) que bloquea URLs remotas y puertos `TEST` (`56322`/`5679`) mientras `ENV_NAME=dev`.
   - **Alternativa descartada:** Desarrollar solo en macOS sin probar el contenedor `linux/amd64` hasta el final, o acoplar rutas fijas locales en el código.
   - **Razón:** Garantiza que cuando el usuario autorice formalmente una promoción controlada `DEV -> TEST` en Google Cloud, la misma imagen validada en `DEV` corra sin cambios de código ni sorpresas de sistema de archivos efímero o arquitectura.

10. **Arquitectura de trabajo paralelo Multi-Desarrollador (*Contract-First* + *Zero-Conflict Ownership*) (2026-12-10):**
   - **Opción elegida:** Descomponer la evolución pendiente del proyecto en `FEAT-00` (congelamiento de contratos en `settings.py`, `state.py`, `schemas.py`), cinco módulos de código 100 % paralelos con propiedad disjunta de archivos (`FEAT-01`..`FEAT-05`), una suite independiente de observabilidad/evaluación (`FEAT-06`) y un único rol **Orquestador/Integrador (`FEAT-INT`)** propietario exclusivo de `nodes.py`, `workflow.py`, `main.py`, `docs/architecture.mmd` e `infra/docker-compose.dev.yml`, coordinados mediante `features.md`, `todo.md` y una tabla semáforo de 1 fila fija por feature en `Memory.md`.
   - **Alternativa descartada:** Permitir que múltiples agentes modifiquen simultáneamente `workflow.py`, `main.py` o un único archivo monolítico de pruebas (`tests/test_fase2_core.py`).
   - **Razón:** Elimina colisiones de `git merge` entre agentes en paralelo, impone una aduana obligatoria de pruebas unitarias (`tests/unit/`) y funcionales (`tests/functional/`) antes de tocar el `StateGraph`, y mantiene contexto compartido ligero (`<= 100` líneas en `Memory.md`).


11. **Ola v3 — Panel Web HITL (`FastAPI + Jinja2 + HTMX + SSE`), Laboratorio de Guardrails de 5 candados y E2E realista con Yahoo SMTP + Telegram (2026-12-10):**
   - **Opción elegida:** Implementar `src/panel/` en un proceso local (`127.0.0.1:8765`, 1 worker `uvicorn`) con `FastAPI + Jinja2 + HTMX + SSE`, `GuardrailConfig` granular por capa (`input`, `tool`, `output`) protegido por 5 candados que aíslan toda corrida con guardrails apagados en `data/sandbox/*.db` y conectores simulados sin trazas en LangSmith, herramienta supervisada `notificar_contacto_sintetico` con plantillas fijas y firma `preview_sha256` para **Yahoo SMTP (`465 SSL` / `587 STARTTLS`) + Telegram Bot API**, y suite opt-in `@pytest.mark.live_e2e` para pruebas E2E reales contra Supabase/FastAPI `DEV` (especificación completa en `docs/arquitectura/PROPUESTA_PANEL_CONTROL_HITL.md`).
   - **Alternativa descartada:** Streamlit/NiceGUI (mayor peso de binarios nativos en macOS Intel `x86_64` y modelo de *rerun* frágil frente a `interrupt()`) y contenedor `mailpit` sintético como único canal de correo.
   - **Razón:** Mantiene bajo el costo de dependencias en `x86_64`/`linux/amd64`, garantiza reanudación exacta una sola vez de `interrupt()`, evita contaminar la memoria real al experimentar con guardrails apagados y permite validar entregas E2E reales en Yahoo Mail y Telegram enmascarando PII (`[EMAIL_REDACTED]`) en recibos y trazas de LangSmith.

12. **Ensamblaje A-lite y vínculo entre revisión humana y despacho (2026-12-10)**
   - El panel conserva Starlette, SSE, plantillas Python con escape y recursos locales de FEAT-10 con los *pins* existentes. El perfil `panel` en Compose publica `127.0.0.1:8765`.
   - La aprobación de `notificar_contacto_sintetico` requiere la huella de la vista previa. El nodo entrega a la herramienta la huella aprobada, el `thread_id` y el `tool_call_id`. El perfil decide el modo de entrega y el runtime comparte el `BaseStore` del hilo con la herramienta.
   - La auditoría conserva el identificador visible del hilo enmascarado y lo correlaciona en el inspector mediante SHA-256. Los registros anteriores siguen disponibles mediante su identificador si este coincide. Se registran la identidad y la nota sanitizada del revisor cuando la decisión las aporta.

13. **Presupuesto del grafo y selección de acciones supervisadas (2026-12-10)**
   - LangGraph expone los pasos restantes mediante un campo administrado interno. Se reservan el retorno del supervisor y la persistencia antes de encolar otro lote. El contrato público de estado y el límite de ocho pasos usado en DEV se conservan.
   - La supervisión puede reutilizar una lectura agregada completa del turno para evitar otra consulta. Las reglas de capacidad y catálogo respaldan las propuestas de campaña, registro o alerta. La indisponibilidad aislada de REST se registra como degradación. El nodo de herramientas mantiene la aprobación explícita y la validación de los despachos.
   - La evaluación distingue una pausa de aprobación de un nodo programado. El identificador de lote se separa del identificador de caso mediante texto para que el filtro telefónico conserve el aislamiento de los checkpoints.
