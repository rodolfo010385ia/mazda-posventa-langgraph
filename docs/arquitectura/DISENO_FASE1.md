# Diseño de Arquitectura y Contratos — Fase 1 (`mazda-posventa-langgraph`)

## 1. Propósito operativo y modos de ejecución
El **Agente Ambiental de Supervisión Operativa y Escalamiento Posventa** vigila la salud operativa de una sucursal (por defecto `SYN-064`), correlaciona métricas de capacidad/hallazgos con el estado del backend transaccional y escala incidentes críticos bajo supervisión humana explícita.

Opera mediante dos modos en interfaz CLI (`main.py`):
- **`--mode chat`**: consulta operativa interactiva bajo demanda por parte de un coordinador o supervisor de posventa, conservando continuidad por `--thread-id`.
- **`--mode tick`**: barrido ambiental periódico orientado a detectar desviaciones de ocupación, incumplimientos de SLA o hallazgos críticos sin intervención inicial, pausando con `interrupt()` únicamente cuando se requiere emitir una alerta externa.

---

## 2. Tres tareas operativas verificables y exclusiones

### Tareas dentro del alcance
1. **Auditoría determinística de salud y capacidad del taller (`auditoria`):**
   - Consultar vía MCP (solo `SELECT`) y vía FastAPI (`GET`) los indicadores operativos vigentes de la sucursal (`SYN-064`): cupos totales, cupos ocupados/retenidos (`slot_holds`), hallazgos críticos abiertos y tiempos de espera respecto al SLA.
   - Clasificar el estado operativo con reglas determinísticas auditables:
     - **Saturación crítica:** ocupación `>= 95 %`.
     - **Subutilización operativa:** ocupación `< 50 %`.
     - **Incidencia crítica activa:** `critical_findings_count > 0`.
     - **Incumplimiento de SLA:** `max_wait_minutes > 45`.
2. **Correlación multi-ciclo con memoria dual en SQLite:**
   - Contrastar el diagnóstico actual contra el historial reciente de la sucursal almacenado en `BaseStore` (`data/long_term_store.db`, namespace `("dealers", dealer_code, "incidents")`) para distinguir picos aislados frente a degradación sostenida y evitar alertas redundantes.
   - Persistir el estado de ejecución por hilo (`thread_id`) en `SqliteSaver` (`data/checkpoints.db`) para soportar reanudación exacta tras reinicios de proceso o pausas humanas (`--resume`).
3. **Escalamiento operativo supervisado (`escalamiento` con HITL):**
   - Cuando el dictamen resulte `critico` (`requires_escalation = True`) o el supervisor solicite notificar una anomalía, construir el borrador validado de alerta y **detener obligatoriamente la ejecución mediante `interrupt()`** antes de contactar cualquier canal externo.
   - Despachar la notificación (SMTP local/mock `:1025` o webhook Slack) exclusivamente si la reanudación recibe decisión humana `approved`; abortar sin efectos secundarios si recibe `rejected`.

### Exclusiones estrictas (fuera de alcance)
- **Cero diagnósticos mecánicos definitivos ni cotizaciones vinculantes** de reparaciones correctivas.
- **Cero mutación de citas de clientes:** el agente no agenda, confirma, reprograma ni cancela citas.
- **Cero DDL/DML en base de datos:** prohibido ejecutar `CREATE`, `ALTER`, `DROP`, `INSERT`, `UPDATE` o `DELETE` contra PostgreSQL/Supabase. El repositorio hermano `mazda-posventa-agent` es el único propietario del esquema SQL.
- **Cero acceso o exposición de PII:** sin lectura de `customers`, `vehicles`, `customer_email_confirmations` ni `auth.*`, más enmascaramiento preventivo en código de VIN (17 caracteres), placas, teléfonos y correos antes del LLM y de LangSmith.

---

## 3. Requisitos funcionales, no funcionales y matriz HITL

### Requisitos funcionales (RF)
- **RF-01:** Ejecutar consultas operativas en modos `chat` y `tick` parametrizados por `dealer_code` y `thread_id`.
- **RF-02:** Sanitizar y validar toda entrada antes de invocar al modelo (`guardrail_entrada`), bloqueando intentos de *prompt injection* o solicitudes fuera de política.
- **RF-03:** Consultar métricas operativas de base de datos exclusivamente mediante protocolo MCP (`@modelcontextprotocol/server-postgres@0.6.2`) restringido a `SELECT`.
- **RF-04:** Verificar estado vivo y métricas agregadas del servicio REST Posventa (`FastAPI DEV`) mediante peticiones `GET` con manejo explícito de indisponibilidad (`503` / timeout).
- **RF-05:** Evaluar la salud del taller mediante una herramienta determinística en Python con validación Pydantic v2 estricta.
- **RF-06:** Exigir pausa `interrupt()` y aprobación humana explícita antes de cualquier envío por `enviar_alerta_escalamiento`.
- **RF-07:** Registrar en `BaseStore` el resumen sanitizado de cada corrida finalizada por sucursal.

### Requisitos no funcionales (RNF)
- **RNF-01 (Entorno y portabilidad):** Compatibilidad verificada con Python `3.11`/`3.12` en `x86_64` / `linux/amd64` (`python:3.12-slim`) e instalación reproducible mediante `python -m pip install -r requirements.txt` con versiones fijas (`==`).
- **RNF-02 (Control de bucles):** Límite duro `recursion_limit=8` y transiciones explícitas hacia `END`.
- **RNF-03 (Observabilidad):** Trazabilidad en LangSmith (`LANGCHAIN_TRACING_V2=true`) inyectando metadatos (`dealer_code`, `case_id`, `mode`) y etiquetas (`normal`, `limite`, `error`), sin PII ni secretos.
- **RNF-04 (Resiliencia externa):** Timeouts HTTP acotados (`5.0 s`), máximo 2 reintentos ante fallos transitorios de red y degradación limpia ante `503 Service Unavailable`.
- **RNF-05 (Aislamiento de ambientes):** Conexión exclusiva a `DEV` local (`127.0.0.1:54322` / `127.0.0.1:8000`) o contenedor semilla local (`127.0.0.1:54332`); prohibido apuntar a `TEST` o `PROD` sin autorización explícita.

### Matriz de control Human-in-the-Loop (HITL)

| Herramienta | Tipo de efecto | Nivel de autonomía | Control en `GuardedToolNode` |
| :--- | :--- | :--- | :--- |
| `query` (MCP Postgres) | Lectura SQL (`SELECT`) | Automática supervisada por código | *Allowlist* + validador SQL solo-`SELECT` + bloqueo de tablas PII |
| `consultar_estado_operativo_api` | Lectura HTTP (`GET`) | Automática supervisada por código | *Allowlist* + validación Pydantic de `dealer_code` + timeout `5.0 s` |
| `evaluar_salud_taller` | Cálculo puro local | Automática determinística | Validación Pydantic v2 estricta + transición a rutina `escalamiento` si es crítico |
| `enviar_alerta_escalamiento` | Notificación externa (SMTP/Slack) | **Bloqueada por HITL obligatorio** | **`interrupt()` siempre antes de ejecutar**; requiere `human_decision == "approved"` |

---

## 4. Esquema mínimo de estado (`MazdaAgentState`)

Ubicación objetivo en Fase 2: `src/agent/graph/state.py`.

```python
from typing import Annotated, Any, Literal, TypedDict
from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class MazdaAgentState(TypedDict):
    """Estado mínimo tipado del grafo de supervisión operativa Posventa."""

    messages: Annotated[list[AnyMessage], add_messages]
    mode: Literal["chat", "tick"]
    dealer_code: str
    case_id: str
    active_routine: Literal["auditoria", "escalamiento"]
    health_snapshot: dict[str, Any] | None
    pending_escalation: dict[str, Any] | None
    human_decision: Literal["approved", "rejected"] | None
    guardrail_blocked: bool
    guardrail_reason: str | None
```

### Justificación de campos mínimos
- `messages`: canal estándar con reductor `add_messages` para trazabilidad completa de razonamiento y llamadas a herramientas (siempre con PII ya enmascarada).
- `mode`, `dealer_code`, `case_id`: contexto inmutable de corrida requerido para selección de *system prompt*, particionado en `BaseStore` y metadatos de LangSmith.
- `active_routine`: gobierna el cambio de contexto operativo entre inspección (`auditoria`) y preparación/cierre de incidente (`escalamiento`).
- `health_snapshot`: conserva el último resultado determinístico de `evaluar_salud_taller` sin depender de re-parsear texto libre del LLM.
- `pending_escalation` y `human_decision`: soportan de forma auditable el ciclo de pausa `interrupt()` y reanudación `--resume`.
- `guardrail_blocked` y `guardrail_reason`: habilitan el cortocircuito inmediato hacia `END` cuando un guardrail determinístico rechaza la entrada.

---

## 5. Contrato de las 4 herramientas (`src/agent/tools/`)

### 5.1 `query` — Cliente MCP PostgreSQL de solo lectura (`mcp_postgres.py`)
- **Servidor MCP:** `@modelcontextprotocol/server-postgres@0.6.2` invocado por `stdio` (`npx`) mediante `langchain-mcp-adapters`.
- **Rol de conexión:** `mcp_readonly` (`MCP_POSTGRES_URI` apuntando a `127.0.0.1:54322` tras `DCR-001` o a `127.0.0.1:54332` en modo `standalone`).
- **Tablas/vistas permitidas:** `dealers`, `services`, `dealer_services`, `maintenance_catalog`, `v_branch_availability`, `availability_slots`, `audit_findings`, `monitoring_agent_runs`, `error_logs` (columnas agregadas/sanitizadas).
- **Guardrail en código:** rechazo inmediato si la consulta no inicia con `SELECT`/`WITH`, contiene `;` intermedios, emplea palabras clave DML/DDL/DCL (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE`, `GRANT`, `REVOKE`, `TRUNCATE`, `COPY`) o referencia `customers`, `vehicles`, `customer_email_confirmations` o `auth.`.

### 5.2 `consultar_estado_operativo_api` — Lectura REST FastAPI `DEV` (`external_ops.py`)
- ** Propósito:** verificar disponibilidad del backend transaccional (`FASTAPI_BASE_URL`, por defecto `http://127.0.0.1:8000`) y recuperar indicadores vivos agregados de la sucursal sin PII.
- **Entrada Pydantic (`OperationalApiInput`):**
  - `dealer_code: str` (patrón `^[A-Z]{3}-\d{3}$`, ej. `"SYN-064"`).
  - `check_path: Literal["/health", "/api/v1/monitoring/summary"] = "/health"`.
- **Comportamiento de red:** cliente `httpx` con `timeout=5.0`, hasta 2 reintentos con *backoff* corto solo en errores de transporte/`502`/`504`, y retorno estructurado `{ "api_reachable": False, "http_status": 503, "detail": "..." }` ante `503` o servicio apagado (para que el agente reporte degradación sin colapsar el grafo).

### 5.3 `evaluar_salud_taller` — Reglas determinísticas de negocio (`health_rules.py`)
- **Entrada Pydantic (`WorkshopHealthInput`):**
  - `dealer_code: str` (`^[A-Z]{3}-\d{3}$`)
  - `total_slots: int` (`ge=0`)
  - `occupied_slots: int` (`ge=0`)
  - `critical_findings_count: int` (`ge=0`, default `0`)
  - `max_wait_minutes: int` (`ge=0`, default `0`)
  - `api_reachable: bool` (default `True`)
- **Reglas determinísticas de salida (`WorkshopHealthOutput`):**
  - `occupancy_pct = round((occupied_slots / total_slots) * 100, 2)` (si `total_slots == 0`, marca anomalía de catálogo/configuración `alerta`).
  - `status = "critico"` y `requires_escalation = True` si se cumple cualquiera de:
    - `occupancy_pct >= 95.0`
    - `critical_findings_count > 0`
    - `max_wait_minutes > 45`
    - `api_reachable is False`
  - `status = "alerta"` (`requires_escalation = False`) si no es crítico pero `occupancy_pct < 50.0` (subutilización) o `85.0 <= occupancy_pct < 95.0` o `35 <= max_wait_minutes <= 45`.
  - `status = "normal"` en cualquier otro caso dentro de parámetros.

### 5.4 `enviar_alerta_escalamiento` — Notificación externa con `interrupt()` (`external_ops.py`)
- **Entrada Pydantic (`EscalationAlertInput`):**
  - `dealer_code: str` (`^[A-Z]{3}-\d{3}$`)
  - `severity: Literal["alta", "critica"]`
  - `title: str` (`min_length=10`, `max_length=120`)
  - `summary: str` (`min_length=20`, `max_length=800`, sanitizado contra PII)
  - `recommended_action: str` (`min_length=10`, `max_length=400`)
  - `channel: Literal["smtp", "slack"] = "smtp"`
- **Protocolo HITL obligatorio en `GuardedToolNode`:**
  1. Antes de abrir socket SMTP o HTTP a Slack, invoca `interrupt({"tool": "enviar_alerta_escalamiento", "payload": payload_sanitizado, "options": ["approved", "rejected"]})`.
  2. El estado queda guardado en `SqliteSaver` (`data/checkpoints.db`).
  3. Al reanudar (`main.py --resume --thread-id ...`):
     - Si `approved`: envía al buzón local/mock (`SMTP_HOST=127.0.0.1`, `SMTP_PORT=1025`, remitente/destinatario `.invalid`) o webhook Slack de pruebas, y retorna confirmación con timestamp.
     - Si `rejected`: no ejecuta llamada de red y retorna `ToolMessage` indicando cancelación explícita por el supervisor humano.

---

## 6. Flujo del grafo (`StateGraph`) y condiciones de paro

```mermaid
flowchart TD
    START(["START"]) --> GE["guardrail_entrada<br/>(PII mask + anti-injection + carga BaseStore)"]
    GE -- "guardrail_blocked == True" --> END_BLOCK(["END"])
    GE -- "guardrail_blocked == False" --> AS["agente_supervisor<br/>(Gemini Flash temp=0 / rutinas auditoria y escalamiento)"]
    AS -- "tiene tool_calls" --> GT["guarded_tools<br/>(Allowlist + SQL SELECT guard + interrupt HITL)"]
    GT --> AS
    AS -- "sin tool_calls (síntesis lista)" --> PM["persistir_memoria<br/>(guarda resumen sanitizado en BaseStore)"]
    PM --> END_OK(["END"])
```

### Garantías de terminación y memoria
- **Condición de paro:** arista sin `tool_calls` -> `persistir_memoria` -> `END`, respaldada por `recursion_limit=8` (configurable en `.env` vía `AGENT_RECURSION_LIMIT=8`).
- **Corto plazo (`SqliteSaver`):** archivo local `data/checkpoints.db`, indexado por `thread_id` (ej. `syn-064-tick-001`).
- **Largo plazo (`BaseStore` en SQLite):** archivo local `data/long_term_store.db`, indexado por namespace `("dealers", dealer_code, "incidents")` para conservar memoria operativa entre distintos `thread_id` y reinicios del contenedor/proceso.

---

## 7. Frontera de datos con `mazda-posventa-agent` y modo semilla portable

Para cumplir simultáneamente con la propiedad única del esquema SQL en `mazda-posventa-agent` y con la reproducibilidad autónoma desde `README.md`, se soportan dos perfiles de conexión en `DEV` mediante `MCP_POSTGRES_URI`:

1. **Modo integrado con `mazda-posventa-agent` (`DEV` local en `127.0.0.1:54322`):**
   - Requiere aplicar previamente `DCR-001` (`docs/DB_CHANGE_REQUESTS.md`) dentro del repositorio hermano `mazda-posventa-agent` (rama `feature/mcp-readonly-role`, exclusivamente en `DEV`).
   - Este repositorio se conecta únicamente con el usuario `mcp_readonly` sin privilegios de escritura ni visibilidad sobre tablas con PII.
2. **Modo semilla sintético autocontenido (`--profile standalone` en `127.0.0.1:54332`):**
   - Utiliza el contenedor efímero `postgres-seed` definido en `infra/docker-compose.dev.yml` (aislado en el puerto local `54332`, sin tocar Supabase `54322` ni `TEST` `56322`).
   - Carga únicamente vistas/tablas sintéticas mínimas no-PII de `SYN-064` (`dealers`, `availability_slots`, `audit_findings`, `monitoring_agent_runs`) y el rol `mcp_readonly` para que cualquier evaluador pueda clonar este repositorio y ejecutar las pruebas desde cero.
