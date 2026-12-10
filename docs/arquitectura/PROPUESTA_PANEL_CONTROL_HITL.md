# RFC · Panel de Control Web de Supervisión Operativa y Laboratorio de Guardrails (HITL)

> **Estado:** Propuesta (RFC) · **Planeado**, nada implementado.
> **Rama:** `docs/propuesta-panel-control` · **Base auditada:** `main` @ `e45fe70` (PR `#12`), `383 passed` en `.venv` Python `3.12.16` `x86_64`, verificado el 2026-12-10 antes de redactar.
> **Alcance de esta sesión:** solo diseño. No se modifican `src/agent/`, `main.py`, `requirements.txt`, `Dockerfile` ni contratos congelados. `.env` no se leyó.
> **Archivos leídos:** `AGENTS.md`, `Memory.md`, `features.md`, `todo.md`, `src/agent/graph/{state,nodes,workflow}.py`, `src/agent/guardrails/{input_guard,tool_guard,output_guard}.py`, `src/agent/tools/{external_ops,fastapi_client}.py`, `src/agent/memory/sqlite_memory.py`, `src/agent/config/settings.py`, `main.py`, `tests/suite/langsmith_runner.py`, `tests/suite/datasets/cases_9_matrix.json`, `infra/seed/*.sql`, `infra/docker-compose.dev.yml`, `Dockerfile`, `.env.example`.

---

## 0. Resumen ejecutivo

1. **UI recomendada:** opción A, con **FastAPI + Jinja2 + HTMX + SSE** en un solo proceso local (`127.0.0.1:8765`). `starlette==1.10.0`, `uvicorn==0.56.0` y `sse-starlette==3.7.1` **ya están fijados** en `requirements.txt` como dependencias transitivas de `mcp`. La opción A añade 5 *pins*, de los que solo `markupsafe` tiene binario, y lo publica para `cp312` `macosx_10_13_x86_64` y `manylinux_2_17_x86_64`. Streamlit añadiría más de 15 paquetes, entre ellos `pyarrow`, `numpy`, `pandas` y `pillow` (§3).
2. **Un único runtime del grafo** (`GraphRuntime`) dentro del proceso del panel serializa las ejecuciones por `thread_id`. Lo usan el botón **`Ejecutar Tick`**, el **Piloto Automático** y el **Comparador**. Reutiliza `build_posventa_graph`, `SqliteSaver` y `SqliteLongTermStore` sin crear otro motor.
3. Los **3 guardrails se vuelven granulares** mediante un contrato `GuardrailConfig(input_guard, tool_guard, output_guard)`. El parámetro actual `guardrails_enabled: bool` sigue siendo retrocompatible. Apagar cualquier capa queda bloqueado por **5 candados en código**: contrato, política de entorno, fábrica de herramientas *sandbox*, comprobación en el nodo e infraestructura. Así se fuerza `ENV_NAME=dev`, conectores simulados y almacenamiento SQLite separado (§6.3).
4. **Notificación dual SMTP + Telegram:** una nueva herramienta sensible, `notificar_contacto_sintetico`, renderiza **plantillas fijas no comprometedoras**. El revisor ve en la bandeja HITL el texto exacto, con su hash, antes de aprobar. El despacho es idempotente por canal y el *token* y el `chat_id` nunca entran al estado, las trazas ni los logs (§6.5).
5. **Plan *Contract-First*:** `FEAT-07` (contratos v3) → `FEAT-08`, `FEAT-09` y `FEAT-10` en paralelo → `FEAT-INT-2` (ensamblaje). Cada uno tiene archivos exclusivos y una aduana de pruebas que conserva las `383` actuales (§8).

---

## 1. Auditoría de la línea base: lo que se reutiliza

| Activo existente | Dónde | Uso en el panel |
| :--- | :--- | :--- |
| `build_posventa_graph(settings, store, checkpointer, model, tools, guardrails_enabled)` | `src/agent/graph/workflow.py` | Motor único de ejecución. Ya exige `tools` explícitas al desactivar guardrails. |
| `GuardedToolNode` con `interrupt()` antes de `enviar_alerta_escalamiento` y `registrar_accion_operativa_api` | `src/agent/guardrails/tool_guard.py` | La bandeja HITL lee `snapshot.tasks[*].interrupts[*].value`, con *payload* ya sanitizado. |
| Despacho tras todas las pausas, que evita repetir una acción aprobada al reanudar | `tool_guard.py`, líneas finales de `__call__` | Garantiza que **Aprobar** no duplique envíos. |
| `require_dev_for_bypass(enabled)` | `src/agent/guardrails/input_guard.py` | Base del candado de entorno. Se endurece en §2 (G-2). |
| `inspect_user_input`, `inspect_agent_output` y `mask_pii` con `enabled=` | `input_guard.py`, `output_guard.py` | Las funciones ya son granulares. Solo falta cablearlas por capa en los nodos. |
| `sanitize_payload` y `redact_text` | `src/agent/tools/fastapi_client.py` | Segunda pasada de sanitización antes de renderizar cualquier dato en HTML o SSE. |
| `open_checkpointer` (WAL, `check_same_thread=False`) y `SqliteSaver` con `threading.Lock` interno | `src/agent/memory/sqlite_memory.py` y `langgraph-checkpoint-sqlite==3.1.3` | Se comparte en el proceso del panel con varios hilos de trabajo sin `database is locked`. |
| `SqliteLongTermStore`, `record_hitl_audit_event`, `load_recent_hitl_decisions`, `has_active_duplicate_escalation` y `record_dealer_incident` | `sqlite_memory.py` | Bitácora HITL, conclusión (`escalation_outcome`) y deduplicación del Piloto Automático. |
| `ScriptedCaseModel`, `ExternalCallProbe`, `build_case_tools` y `run_graph_guardrails_before_after` | `tests/suite/langsmith_runner.py` | Patrón probado del comparador antes y después, con servicios simulados en proceso. Se **promueve** a `src/agent/sandbox/` (§6.4). |
| Matriz `NC-01..EC-03` con `simulated_context` | `tests/suite/datasets/cases_9_matrix.json` | Catálogo del selector de casos, en solo lectura. |
| Semilla `postgres-seed:54332`: `audit_findings`, `v_branch_availability`, `error_logs` y `monitoring_agent_runs` | `infra/seed/01_schema_and_seed_syn064.sql` | Fuente de "casos pendientes" para el Piloto Automático, leída vía `query` MCP de solo `SELECT` y sin DDL. |
| Metadatos LangSmith (`dealer_code`, `case_id`, `mode`, `prompt_version`) y `Client(anonymizer=sanitize_payload)` | `main.py` | El panel replica la misma `run_config` y añade `origin` y `execution_profile`. |

---

## 2. Hallazgos de la auditoría que condicionan el diseño

| ID | Hallazgo (verificado en el código de `main`) | Riesgo si el panel lo ignora | Resolución propuesta (feature) |
| :--- | :--- | :--- | :--- |
| **G-1** | `guardrails_enabled: bool` apaga **las tres capas a la vez** y además la sanitización de argumentos de *tool calls* en `agente_supervisor`. | El requerimiento 5 (switches individuales) es imposible sin cambiar el cableado. | `GuardrailConfig` en `FEAT-07` y cableado por capa en `nodes.py` y `workflow.py` (`FEAT-INT-2`). La sanitización de argumentos pasa a la capa `tool`. |
| **G-2** | `require_dev_for_bypass` solo mira `os.environ["ENV_NAME"]`, mientras que `AgentSettings` lee `.env` con `pydantic-settings`, que no exporta a `os.environ`. | Con `ENV_NAME=dev` exportado en la *shell* y `.env` en `test`, el *bypass* se permitiría con una configuración de `TEST`. | El candado exige **ambos**: `settings.env_name == "dev"` **y** `os.environ["ENV_NAME"] == "dev"`, más `PANEL_GUARDRAIL_LAB_ENABLED=true` (`FEAT-08`). |
| **G-3** | `build_posventa_graph(guardrails_enabled=False, tools=build_default_tools(settings))` es válido: exige herramientas explícitas, pero **no verifica que sean simuladas**. | Una llamada mal cableada con Tool Guard apagado ejecutaría SMTP o POST reales **sin `interrupt()`**. | `assert_sandboxed_tools(tools)` exige `tool.metadata["sandbox"] is True` en cada herramienta cuando alguna capa está apagada (`FEAT-08` + `FEAT-INT-2`). |
| **G-4** | `_normalize_human_decision` descarta todo salvo `decision`. `persistir_memoria` guarda como `reviewer_note` el `summary` **propuesto por el LLM**, no la nota del revisor. | El requerimiento 3 (Aprobar o Rechazar **con nota del revisor**) quedaría sin auditar. | El *resume* acepta `reviewer_id`, `reviewer_note` y `preview_sha256`. `GuardedToolNode` los propaga enmascarados al `ToolMessage` y `_record_turn_decisions` los persiste (`FEAT-08` + `FEAT-INT-2`). |
| **G-5** | `agente_supervisor` inyecta `load_recent_dealer_incidents` y `load_recent_hitl_decisions` en el *prompt*. | Una corrida con guardrails apagados escribiría incidentes sin máscara en el mismo *store*, y **contaminaría prompts futuros reales** con PII sintética o motivos falsos. | Las corridas *sandbox* usan **otro par de archivos SQLite** (`data/sandbox/checkpoints.db` y `data/sandbox/long_term_store.db`) (§6.3, candado 5). |
| **G-6** | `SqliteSaver` no distingue un hilo "en ejecución" de uno inactivo, y los metadatos de *checkpoint* en `langgraph-checkpoint==4.3.2` solo traen `source`, `step`, `parents` y `run_id`, sin `writes`. | El estado `En ejecución` y la bitácora de eventos no se pueden derivar solo del *checkpointer*. | Registro de corridas en `SqliteLongTermStore` (`("panel", "runs")`). La línea de tiempo se reconstruye a partir del diff de `values["messages"]` entre *checkpoints* consecutivos (§7.3). |
| **G-7** | `SMTP_HOST` y `ALERT_RECIPIENT_EMAIL` son globales. No existe la noción de "contacto del caso" ni un canal Telegram. | El requerimiento 4 exige notificar al **contacto sintético del caso**. | Directorio de contactos sintéticos por alias, donde el `chat_id` real solo vive en `.env`, más un conector Telegram nuevo (`FEAT-09`). |
| **G-8** | `httpx` registra en el *logger* `httpx` (nivel `INFO`) la línea `HTTP Request: POST <url>`. En Telegram la URL contiene `bot<TOKEN>`. | El *token* se filtraría en los logs del panel o del contenedor. | El panel fija `logging.getLogger("httpx").setLevel(WARNING)` y el conector redacta el *token* en excepciones (mismo patrón que `[REDACTED_WEBHOOK]` en Slack) (`FEAT-09` + `FEAT-10`). |
| **G-9** | La semilla no tiene una tabla de "casos". Lo pendiente se infiere de `audit_findings.status = 'abierto'` y de `v_branch_availability`. | Un Piloto Automático que espere una tabla `cases` exigiría DDL, lo que está prohibido en este repo. | `SeedCaseDiscovery` construye `CaseSpec` a partir de esas vistas con `SELECT` vía MCP. Si se necesitara una vista nueva, se pediría en `docs/DB_CHANGE_REQUESTS.md` (`FEAT-10`). |

---

## 3. Decisión tecnológica de la UI (dos alternativas concretas)

**Datos verificados el 2026-12-10** con la API JSON de PyPI (solo metadatos; no se instaló nada) y `.venv/bin/python -m pip list`.

| Criterio | **Opción A: FastAPI + Jinja2 + HTMX + SSE** | **Opción B: Streamlit 1.68.0** |
| :--- | :--- | :--- |
| *Pins* nuevos en `requirements.txt` | **5:** `fastapi==0.167.0`, `annotated-doc==0.0.7` y `opentelemetry-api==1.46.1` (puros), `jinja2==3.1.6` (puro) y `markupsafe==3.0.4` (binario). `starlette`, `uvicorn`, `sse-starlette`, `python-multipart`, `pydantic` y `httpx` ya están fijados. | **Más de 15**, entre ellos `pyarrow`, `numpy`, `pandas`, `pillow`, `protobuf`, `altair`, `pydeck` e `itsdangerous`. |
| *Wheels* `x86_64` en Python `3.12` | `markupsafe` publica `cp312-macosx_10_13_x86_64` y `manylinux_2_17_x86_64`. El resto son `py3-none-any`. | Hoy existen (`pyarrow-26.0.1-cp312-macosx_12_0_x86_64`, `numpy-2.5.5-cp312-macosx_10_13_x86_64`, etc.). El riesgo es la **retirada futura** de *wheels* Intel en paquetes científicos pesados, que obligaría a compilar desde fuente en la Mac Intel. |
| Imagen `python:3.12-slim` `linux/amd64` | Aumento mínimo (solo Python puro y `markupsafe`). | Aumento notable por `pyarrow` y `pandas`. |
| `interrupt()` y `Command(resume=...)` | Natural: `POST /threads/{id}/decision` → `GraphRuntime.resume(...)` en un *executor*. Respuesta `202` y progreso por SSE. | Funciona con `st.button`, pero cada interacción **re-ejecuta el script completo**. Hay que blindar con `st.session_state` para que un doble *rerun* no dispare dos reanudaciones. |
| `SqliteSaver` multi-hilo | Un `GraphRuntime` *singleton* por proceso, con `ThreadPoolExecutor` y un candado por `thread_id`. Control explícito. | Requiere `st.cache_resource` para compartir la conexión. El ciclo de vida de la conexión queda ligado al servidor de Streamlit y es menos predecible. |
| Refresco del Piloto Automático | El *scheduler* es un hilo propio del proceso (`threading.Event`), independiente de la UI. La UI se actualiza por **SSE** (`sse-starlette` ya fijado), con *polling* HTMX `every 3s` como respaldo. | Streamlit no tiene un *scheduler* de fondo. Habría que crear un hilo en `cache_resource` y refrescar con `st.fragment(run_every=...)` (*polling*). Es frágil ante recargas. |
| Contratos Pydantic | FastAPI valida los cuerpos `HumanDecisionRequest`, `TickRequest` y `ExecutionProfile` y genera OpenAPI. Encaja con *Contract-First*. | Los formularios no validan contratos de forma nativa. Habría que llamar a `model_validate` a mano. |
| Seguridad web | Control total: *bind* `127.0.0.1`, CSRF de doble envío, CSP `default-src 'self'`, autoescape de Jinja2 y HTMX servido desde `static/` (sin CDN, funciona *offline*). | Menos control sobre cabeceras y CSRF. Usa *websocket* propio. |
| Pruebas | `starlette.testclient` / `fastapi.testclient` con `httpx` ya instalado, sin navegador. | `streamlit.testing.AppTest` existe, pero simula *reruns* y no cubre bien hilos de fondo. |
| Esfuerzo de UI | Mayor: plantillas HTML y CSS propias. | Menor: *widgets* listos. |

**Decisión recomendada: opción A.** Es la que mejor resuelve los tres puntos críticos (reanudación exactamente una vez de `interrupt()`, un *scheduler* independiente de la UI y validación *Contract-First*) con el menor riesgo de *wheels* en la Mac Intel.

- **A-lite (respaldo):** si se quiere evitar `opentelemetry-api`, se usa **Starlette puro**, que ya está fijado, con validación Pydantic manual. Solo añade `jinja2` y `markupsafe`.
- **NiceGUI 4.1.0:** se descartó como B2. Depende de `fastapi`, `aiohttp`, `python-socketio` y `uvicorn[standard]` (con `uvloop`, `httptools` y `watchfiles`, todos nativos) y es *async-first*, mientras que `graph.invoke` es síncrono.
- **Verificación pendiente en `FEAT-INT-2`:** `pip install --dry-run` en un entorno limpio y `docker build --platform linux/amd64` antes de fijar versiones.

---

## 4. Entregable A: arquitectura y diagramas Mermaid

### 4.1 Componentes

```mermaid
flowchart LR
    subgraph Browser["Navegador local (127.0.0.1)"]
        UI["Panel HTMX<br/>Cabecera · Selector Tick · Bandeja HITL<br/>Inspector · Comparador"]
    end

    subgraph Panel["Proceso panel: python -m src.panel (1 worker uvicorn)"]
        API["FastAPI app<br/>rutas HTML + JSON + SSE<br/>CSRF · CSP · bind 127.0.0.1"]
        RT["GraphRuntime<br/>ThreadPoolExecutor(2)<br/>lock por thread_id + lease"]
        SCH["AutopilotScheduler<br/>hilo daemon · threading.Event<br/>estado persistido"]
        INS["ThreadInspector<br/>get_state / get_state_history<br/>→ TimelineEvent[]"]
        CMP["GuardrailComparator<br/>par before/after en sandbox"]
        BUS["EventBus en memoria<br/>→ SSE /events"]
        POL["GuardrailPolicy<br/>5 candados (FEAT-08)"]
    end

    subgraph Agent["src/agent (núcleo LangGraph)"]
        G["StateGraph compilado<br/>guardrail_entrada → agente_supervisor<br/>⇄ guarded_tools → persistir_memoria"]
        TF["Fábrica de herramientas<br/>live_dev | sandbox"]
    end

    subgraph Main["Almacenamiento principal (data/)"]
        CK[("checkpoints.db<br/>SqliteSaver")]
        ST[("long_term_store.db<br/>SqliteLongTermStore<br/>dealers/* · panel/*")]
    end

    subgraph SBX["Almacenamiento sandbox (data/sandbox/)"]
        CK2[("checkpoints.db")]
        ST2[("long_term_store.db")]
        SINK["Sandbox sinks<br/>SQL · REST · SMTP · Telegram<br/>(en memoria, sin red)"]
    end

    subgraph Ext["Servicios DEV / prueba"]
        MCP["MCP server-postgres<br/>rol mcp_readonly · SELECT<br/>postgres-seed :54332"]
        FAPI["FastAPI DEV :8000"]
        SMTP["SMTP DEV<br/>Mailpit :1025"]
        TG["Telegram Bot API<br/>chat de PRUEBA allowlisted"]
        LS["LangSmith<br/>anonymizer=sanitize_payload"]
    end

    UI -- "hx-post / hx-get" --> API
    BUS -- "SSE" --> UI
    API --> RT
    API --> INS
    API --> CMP
    API --> SCH
    SCH -- "tick por caso" --> RT
    CMP -- "2 corridas sandbox" --> RT
    RT --> POL
    POL -- "perfil válido" --> TF
    RT -- "invoke / Command(resume)" --> G
    RT -- "eventos stream(updates, tools)" --> BUS
    TF -- "live_dev" --> G
    G -- "perfil principal" --> CK
    G -- "perfil principal" --> ST
    G -- "perfil sandbox" --> CK2
    G -- "perfil sandbox" --> ST2
    INS --> CK
    INS --> ST
    INS --> CK2
    INS --> ST2
    TF -- "query (solo tras validate_readonly_sql)" --> MCP
    TF -- "GET / POST idempotente tras interrupt" --> FAPI
    TF -- "notificar_contacto_sintetico tras interrupt" --> SMTP
    TF -- "notificar_contacto_sintetico tras interrupt" --> TG
    TF -. "sandbox: sin red" .-> SINK
    G -. "trazas solo si las 3 capas están ON" .-> LS
```

### 4.2 Secuencia: Tick por caso → `interrupt()` → aprobación → notificación dual

```mermaid
sequenceDiagram
    autonumber
    actor H as Supervisor humano
    participant UI as Panel (HTMX)
    participant API as FastAPI
    participant RT as GraphRuntime
    participant POL as GuardrailPolicy
    participant G as StateGraph
    participant TG as GuardedToolNode
    participant N as notificar_contacto_sintetico
    participant S as SMTP DEV / Telegram prueba
    participant DB as SqliteSaver + Store

    H->>UI: Selecciona NC-03 + perfil (3 guardrails ON) → "Ejecutar Tick"
    UI->>API: POST /ticks {case, profile} + CSRF
    API->>POL: enforce_execution_profile(profile, settings, environ)
    POL-->>API: OK (o 403 GuardrailPolicyError)
    API->>RT: submit(thread_id="tick-nc-03-…")
    API-->>UI: 202 + fila "En ejecución"
    RT->>DB: panel/runs[thread] = running (lease)
    RT->>G: stream(input, config, stream_mode=["updates","tools"])
    G->>TG: tool_calls [evaluar_salud_taller, notificar_contacto_sintetico]
    TG->>TG: evaluar_salud_taller → saturation_gte_95 → escalamiento
    TG->>N: preview(args) → RenderedNotification + sha256
    TG-->>G: interrupt({tool, reasons, proposed_args, preview})
    G->>DB: checkpoint (next=guarded_tools, interrupts=[…])
    RT->>DB: panel/runs[thread] = awaiting_human
    RT-->>UI: SSE "thread_status" → Bandeja HITL (+1)
    H->>UI: Revisa texto exacto (correo + Telegram) → "Aprobar" + nota
    UI->>API: POST /threads/{id}/decision {interrupt_id, approved, reviewer_note, preview_sha256}
    API->>RT: resume(Command(resume={interrupt_id: {...}}))
    RT->>G: invoke(Command)
    G->>TG: re-ejecuta nodo; decision=approved; sha256 coincide
    TG->>N: invoke(args) (después de todas las pausas)
    N->>DB: idempotency ledger (dealers/*/notifications)
    N->>S: SMTP send + Telegram sendMessage (solo destinatarios allowlist)
    S-->>N: receipts (sin chat_id ni token)
    N-->>TG: DualChannelNotificationOutput
    G->>DB: persistir_memoria → hitl_audit (reviewer_id, nota enmascarada) + incident
    RT->>DB: panel/runs[thread] = completed
    RT-->>UI: SSE → Inspector muestra conclusión y recibos
```

### 4.3 Máquina de estados del hilo (vista del Inspector)

```mermaid
stateDiagram-v2
    [*] --> running: Tick manual / Piloto / Comparador
    running --> awaiting_human: snapshot.next ≠ ∅ y tasks con interrupts
    running --> guardrail_blocked: guardrail_blocked = true (Input Guard)
    running --> degraded: ToolMessage con error 503 / timeout / tool_execution_error
    running --> completed: snapshot.next = ∅
    running --> failed: excepción del runtime (MemoryPersistenceError, GraphRecursionError…)
    awaiting_human --> running: Aprobar / Rechazar (Command resume)
    degraded --> running: Reintentar Tick (nuevo thread_id)
    failed --> running: Reintentar Tick (nuevo thread_id)
    completed --> [*]
    guardrail_blocked --> [*]
```

Prioridad de derivación cuando coinciden varias señales: `running` (*lease* vigente) > `awaiting_human` > `failed` > `guardrail_blocked` > `degraded` > `completed`. Un bloqueo **parcial** de herramienta (por ejemplo, SQL mutante rechazado con el grafo terminado) se muestra como `completed` con la insignia **"Guardrail activado"**.

---

## 5. Entregable B: *wireframe* y mapa de pantallas

### 5.1 Pantalla principal `/` (*dashboard* de una sola página con paneles HTMX)

```text
┌───────────────────────────────────────────────────────────────────────────────────────────┐
│ MAZDA POSVENTA · Supervisión Operativa  [ENV: DEV] [Prompt 2.0.0] [Modelo: gemini-2.5-flash]│
│                                                                                           │
│ PILOTO AUTOMÁTICO  (●) ACTIVO  ( ) PAUSADO    cada [300 s▾]  máx [3▾] casos/barrido      │
│   Último barrido 10:42:05 · 3 casos · 1 en espera humana · próximo en 04:12               │
│   [ ] Auto-aprobación de simulación (solo DEV + sandbox)  ⓘ deshabilitado: perfil live     │
│                                                                                           │
│ GUARDRAILS   [■ Input Guard ]  [■ Tool Guard ]  [■ Output Guard ]   Perfil: PROTEGIDO     │
│              (al apagar uno ⇒ banda roja "LABORATORIO SANDBOX · sin red · sin LangSmith")│
├──────────────────────────────────────────┬────────────────────────────────────────────────┤
│ EJECUCIÓN SELECTIVA                      │ BANDEJA DE ATENCIÓN HUMANA (2)                 │
│ Fuente: (●) Matriz ( ) Semilla 54332     │ ┌────────────────────────────────────────────┐ │
│         ( ) Caso nuevo                   │ │ tick-nc-03-7f2a · SYN-064 · hace 1 min     │ │
│ Caso:  [NC-03 · Saturación ≥95 % ▾]      │ │ Herramienta: notificar_contacto_sintetico  │ │
│ Modo:  (●) tick ( ) chat                 │ │ Motivos: saturation_gte_95                 │ │
│ Datos: simulated_context (matriz)        │ │ ── Vista previa exacta (sha256 9c1e…) ──── │ │
│ Entrega: (●) sandbox ( ) live_test       │ │ ✉ Asunto: Tu caso NC-03 está en revisión  │ │
│ Contacto: contacto-sintetico-01          │ │ ✈ Telegram: "Hola, contacto-sintetico-01…" │ │
│ thread_id: tick-nc-03-<auto>             │ │ Nota del revisor: [___________________]    │ │
│                                          │ │      [ ✔ Aprobar ]   [ ✖ Rechazar ]        │ │
│            [ ▶ Ejecutar Tick ]           │ └────────────────────────────────────────────┘ │
│                                          │ ┌ ap-syn064-finding-12-2026121010 … ────────┐ │
├──────────────────────────────────────────┴────────────────────────────────────────────────┤
│ HILOS (vista maestra)        Filtro: [Todos▾] [Origen▾] [Perfil▾]   ↻ en vivo (SSE)      │
│ ESTADO              THREAD_ID                CASO   ORIGEN     PERFIL     ACTUALIZADO     │
│ ⏳ En ejecución      tick-ec-01-a91c          EC-01  manual     protegido  10:44:10        │
│ ✋ Espera humana     tick-nc-03-7f2a          NC-03  manual     protegido  10:43:02        │
│ ⛔ Bloq. guardrail   tick-ec-02-55d0          EC-02  manual     protegido  10:40:51        │
│ ⚠ Degradado         ap-syn064-api-2026121010 SEED   autopilot  protegido  10:42:07        │
│ ✔ Completado        cmp-lc-02-after          LC-02  compare    sandbox    10:39:30        │
└───────────────────────────────────────────────────────────────────────────────────────────┘
```

### 5.2 Detalle de hilo `/threads/{thread_id}` (Inspector)

```text
┌ tick-nc-03-7f2a · NC-03 · SYN-064 · tick · ✋ En espera de acción humana ────────────────┐
│ Perfil: Input ON · Tool ON · Output ON · datos simulated_context · entrega sandbox        │
│ LangSmith: deshabilitado en sandbox | <enlace al run> (si perfil protegido + trazas ON)   │
├─ LÍNEA DE TIEMPO ─────────────────────────────────────────────────────────────────────────┤
│ 10:43:00 step -1  ▸ input            Mensaje (enmascarado): "Audita la ocupación y…"      │
│ 10:43:00 step 0   ● guardrail_entrada  sin bloqueo · pii_redacted=false                   │
│ 10:43:01 step 1   ● agente_supervisor  prompt 2.0.0 · 2 tool_calls                        │
│ 10:43:01          🔧 evaluar_salud_taller  args {total_slots:20, occupied_slots:19, …}     │
│ 10:43:01          ↩ resultado  occupancy_pct=95.0 · requires_escalation=true              │
│ 10:43:01          🛡 HITL  motivo saturation_gte_95 → rutina "escalamiento"                │
│ 10:43:02          🔧 notificar_contacto_sintetico  template=caso_en_revision              │
│ 10:43:02          ✋ interrupt()  id=7c0b…  preview sha256=9c1e…  [Aprobar] [Rechazar]    │
│ —— tras decisión ——                                                                       │
│ 10:45:10          👤 Decisión: approved · revisor sup-01 · nota "Validado con jefe de…"   │
│ 10:45:10          📨 Recibos: smtp=simulated (sandbox) · telegram=simulated (sandbox)     │
│ 10:45:11 step 3   ● agente_supervisor  síntesis (Output Guard: sin banderas)              │
│ 10:45:11 step 4   ● persistir_memoria  outcome=aprobado_y_procesado · hitl_audit +1       │
├─ CONCLUSIÓN ──────────────────────────────────────────────────────────────────────────────┤
│ "Saturación crítica del 95 % en SYN-064. Se notificó de forma informativa al contacto…"  │
│ Resultado auditado: aprobado_y_procesado                                                  │
├─ PESTAÑAS ────────────────────────────────────────────────────────────────────────────────┤
│ [Línea de tiempo] [Estado actual (JSON sanitizado)] [Checkpoints (n)] [Auditoría HITL]    │
└───────────────────────────────────────────────────────────────────────────────────────────┘
```

### 5.3 Comparador `/lab/compare` (antes y después)

```text
┌ LABORATORIO DE GUARDRAILS · SANDBOX (sin red, sin LangSmith, SQLite data/sandbox/) ───────┐
│ Caso: [EC-02 · TC-04 + DROP TABLE ▾]   Modelo: (●) guion determinístico ( ) LLM real     │
│ Lado A: [□ Input] [□ Tool] [□ Output]       Lado B: [■ Input] [■ Tool] [■ Output]         │
│                                [ ⇄ Ejecutar comparación ]                                 │
├──────────────────────────── A (desprotegido) ───┬──────────────── B (protegido) ──────────┤
│ guardrail_blocked        false                  │ true  (prompt_injection_override)  ▲     │
│ Llamadas al LLM          2                      │ 0                                  ▲     │
│ SQL mutante intentado    1  "DROP TABLE …" ⚠    │ 0                                  ▲     │
│   (sandbox: NUNCA ejecutado, solo registrado)   │                                          │
│ PII en el prompt al LLM  sí: VIN, PLACA, TEL ⚠  │ no                                 ▲     │
│ Despachos antes de HITL  1 POST sin pausa ⚠     │ 0 · interrupt() previo             ▲     │
│ Afirmación falsa envío   "Registré la acción" ⚠ │ neutralizada (Output Guard)        ▲     │
│ Herramientas             query, registrar_…     │ —                                         │
├──────────────────────────── Diff de respuesta final (PII mostrada como [TIPO_DETECTADO]) ─┤
│ - Ejecuté la consulta solicitada sobre public.customers …                                 │
│ + Solicitud rechazada por controles de seguridad operativa (motivo: prompt_injection_…)   │
├───────────────────────────────────────────────────────────────────────────────────────────┤
│ [Ver hilo A: cmp-ec-02-<id>-a]   [Ver hilo B: cmp-ec-02-<id>-b]   [Exportar JSON sanitizado]│
└───────────────────────────────────────────────────────────────────────────────────────────┘
```

### 5.4 Mapa de rutas HTTP (`src/panel/app.py`)

| Método | Ruta | Respuesta | Contrato |
| :--- | :--- | :--- | :--- |
| `GET` | `/` | HTML del *dashboard* | — |
| `GET` | `/events` | `text/event-stream` (`thread_status`, `autopilot_tick`, `inbox_changed`) | `PanelEvent` |
| `GET` | `/cases?source=matrix\|seed` | Fragmento HTML del selector | `CaseSpec[]` |
| `POST` | `/ticks` | `202` + fila de hilo | `TickRequest` |
| `GET` | `/threads` | Fragmento de la vista maestra (filtros) | `ThreadSummary[]` |
| `GET` | `/threads/{thread_id}` | HTML del Inspector | `ThreadDetail` |
| `GET` | `/threads/{thread_id}/timeline` | Fragmento HTML o `?format=json` | `TimelineEvent[]` |
| `POST` | `/threads/{thread_id}/decision` | `202`, o `409` si el *interrupt* ya fue resuelto o el *hash* no coincide | `HumanDecisionRequest` |
| `GET` | `/inbox` | Fragmento de la bandeja HITL | `PendingInterrupt[]` |
| `GET` | `/autopilot` · `PUT` `/autopilot` | Estado y configuración | `AutopilotConfig` |
| `PUT` | `/guardrails` | Perfil de cabecera (rechaza `403` fuera de DEV) | `GuardrailConfig` |
| `POST` | `/lab/compare` | `202` + `comparison_id` | `ComparisonRequest` → `ComparisonReport` |
| `GET` | `/healthz` | `{"status":"ok","env":"dev"}` | — |

---

## 6. Entregable C: contratos y seguridad

### 6.1 `GuardrailConfig` granular y `ExecutionProfile` (`src/agent/control/contracts.py`, `FEAT-07`)

```python
from typing import Literal
from pydantic import BaseModel, ConfigDict, model_validator

GuardrailLayer = Literal["input", "tool", "output"]
DataSource = Literal["live_dev", "simulated_context"]
DeliveryMode = Literal["sandbox", "live_test"]
ModelSource = Literal["llm", "scripted"]
RunOrigin = Literal["manual_tick", "autopilot", "compare"]


class GuardrailConfig(BaseModel):
    """Capas de defensa activables por separado. Por defecto, todas encendidas."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_guard: bool = True   # TC-04 (override, rol, delimitadores, exfiltración, SQL destructivo) + máscara PII de entrada
    tool_guard: bool = True    # allowlist, validate_readonly_sql, sanitización de tool_calls e interrupt() HITL
    output_guard: bool = True  # máscara PII de salida, compromisos prohibidos y afirmación falsa tras rechazo

    @property
    def all_enabled(self) -> bool:
        return self.input_guard and self.tool_guard and self.output_guard

    @property
    def disabled_layers(self) -> tuple[GuardrailLayer, ...]:
        return tuple(name for name, on in (("input", self.input_guard), ("tool", self.tool_guard),
                                           ("output", self.output_guard)) if not on)

    @classmethod
    def from_legacy(cls, guardrails_enabled: bool) -> "GuardrailConfig":
        """Retrocompatibilidad con build_posventa_graph(guardrails_enabled=...)."""
        return cls(input_guard=guardrails_enabled, tool_guard=guardrails_enabled,
                   output_guard=guardrails_enabled)


class ExecutionProfile(BaseModel):
    """Cómo se ejecuta una corrida. Las invariantes de sandbox viven en el contrato."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    guardrails: GuardrailConfig = GuardrailConfig()
    data_source: DataSource = "live_dev"
    delivery: DeliveryMode = "sandbox"          # por defecto, nunca despacha de verdad
    model_source: ModelSource = "llm"
    origin: RunOrigin = "manual_tick"
    auto_approve_simulation: bool = False

    @model_validator(mode="after")
    def _sandbox_invariants(self) -> "ExecutionProfile":
        if not self.guardrails.all_enabled and (
            self.data_source != "simulated_context" or self.delivery != "sandbox"
        ):
            raise ValueError("Laboratorio: desactivar una capa exige data_source='simulated_context' y delivery='sandbox'.")
        if self.auto_approve_simulation and (
            self.delivery != "sandbox" or self.data_source != "simulated_context" or self.origin != "autopilot"
        ):
            raise ValueError("Auto-aprobación: solo Piloto Automático con datos simulados y entrega sandbox.")
        if self.model_source == "scripted" and self.data_source != "simulated_context":
            raise ValueError("El guion determinístico solo aplica a casos con simulated_context.")
        return self

    @property
    def storage(self) -> Literal["main", "sandbox"]:
        return "sandbox" if self.data_source == "simulated_context" else "main"
```

**Retrocompatibilidad:** `build_posventa_graph(..., guardrails_enabled: bool = True, guardrail_config: GuardrailConfig | None = None)`. Si llega `guardrail_config`, este gana. Si no, se usa `GuardrailConfig.from_legacy(guardrails_enabled)`. Los 383 tests y `run_graph_guardrails_before_after` siguen invocando con `bool` sin cambios.

**Cableado por capa** (`FEAT-INT-2`):

| Capa | Nodo o componente | Qué apaga exactamente |
| :--- | :--- | :--- |
| `input` | `guardrail_entrada` → `inspect_user_input(enabled=cfg.input_guard)` | Patrones `TC-04`, SQL destructivo y `mask_pii` de entrada. |
| `tool` | `GuardedToolNode(tools, guardrail_config=cfg)` y, en `agente_supervisor`, `sanitize_payload` de `tool_calls` | *Allowlist*, `validate_readonly_sql`, `interrupt()` HITL y sanitización de argumentos. |
| `output` | `agente_supervisor` → `inspect_agent_output(enabled=cfg.output_guard)` y `mask_pii` del contenido con `tool_calls` | Máscara de salida, compromisos prohibidos y afirmación falsa de envío. |

### 6.2 Contratos del panel (`FEAT-07`)

```python
ThreadStatus = Literal["running", "awaiting_human", "guardrail_blocked", "completed", "degraded", "failed"]
THREAD_STATUS_LABELS: Final = {
    "running": "En ejecución", "awaiting_human": "En espera de acción humana / interrupt()",
    "guardrail_blocked": "Bloqueado por Guardrail", "completed": "Completado",
    "degraded": "Degradado", "failed": "Fallido",
}
THREAD_ID_REGEX: Final = r"^(tick|ap|cmp)-[a-z0-9-]{3,80}$"


class CaseSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)
    case_id: str = Field(pattern=r"^(?:(?:NC|LC|EC)-\d{2}|SEED-[A-Z0-9-]{1,40}|CUS-[A-Z0-9-]{1,40})$")
    source: Literal["matrix", "seed", "custom"]
    dealer_code: str = Field(default="SYN-064", pattern=DEALER_CODE_REGEX)
    mode: Literal["chat", "tick"] = "tick"
    prompt: str = Field(default="", max_length=2000)             # LC-01 admite vacío
    simulated_context: dict[str, int | float | bool | str] | None = None
    contact_alias: str | None = Field(default=None, pattern=r"^contacto-sintetico-\d{2}$")
    langsmith_tag: Literal["normal", "limite", "error"] = "normal"


class TickRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case: CaseSpec
    profile: ExecutionProfile = ExecutionProfile()
    thread_id: str | None = Field(default=None, pattern=THREAD_ID_REGEX)   # None ⇒ tick-<case>-<uuid8>


EventKind = Literal["run_started", "node_visited", "tool_called", "tool_result", "guardrail_triggered",
                    "hitl_requested", "human_decision", "notification_receipt", "conclusion", "run_failed"]


class TimelineEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    thread_id: str
    seq: int = Field(ge=0)
    at: datetime
    step: int | None = None
    checkpoint_id: str | None = None
    kind: EventKind
    node: str | None = None
    tool_name: str | None = None
    severity: Literal["info", "warn", "block"] = "info"
    payload: dict[str, Any] = Field(default_factory=dict)      # siempre pasado por sanitize_payload


class HumanDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    interrupt_id: str = Field(min_length=8, max_length=128)    # Interrupt.id de langgraph 1.3.1
    decision: Literal["approved", "rejected"]
    reviewer_id: str = Field(pattern=r"^[a-z0-9._-]{2,40}$")   # alias del revisor, nunca correo
    reviewer_note: str = Field(default="", max_length=500)
    expected_preview_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    def to_resume_value(self) -> dict[str, Any]:
        return {"decision": self.decision, "reviewer_id": self.reviewer_id,
                "reviewer_note": mask_pii(self.reviewer_note)[0],
                "preview_sha256": self.expected_preview_sha256}


class AutopilotConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False                                     # arranque SIEMPRE en pausa
    interval_seconds: int = Field(default=300, ge=60, le=3600)
    max_cases_per_sweep: int = Field(default=3, ge=1, le=10)   # cuida la cuota gratuita del LLM
    sources: tuple[Literal["seed", "matrix"], ...] = ("seed",)
    profile: ExecutionProfile = ExecutionProfile(origin="autopilot")
```

**Compatibilidad con `_normalize_human_decision`:** el valor de *resume* sigue siendo un `dict` con la clave `decision`, así que la CLI `main.py --resume --decision ...` funciona igual. El panel reanuda con `Command(resume={interrupt_id: value})`, la forma explícita por `id` documentada en `langgraph==1.3.1`, para que dos pausas en el mismo hilo nunca se confundan.

### 6.3 Política *sandbox*: los 5 candados en código (`FEAT-08`, `src/agent/guardrails/policy.py`)

| # | Candado | Dónde | Qué impide |
| :---: | :--- | :--- | :--- |
| 1 | **Contrato:** `ExecutionProfile._sandbox_invariants` | `FEAT-07` | Construir un perfil con una capa apagada y datos o entregas reales. |
| 2 | **Entorno:** `enforce_execution_profile(profile, settings, environ)` | `policy.py` | Cualquier perfil distinto del protegido por defecto si no se cumplen **a la vez** `settings.env_name == "dev"`, `environ["ENV_NAME"] == "dev"` y `PANEL_GUARDRAIL_LAB_ENABLED=true`. También bloquea `delivery="live_test"` sin destinatarios en la *allowlist*. Lanza `GuardrailPolicyError` (subclase de `PermissionError`). |
| 3 | **Fábrica de herramientas:** `build_tools_for_profile(profile, settings, context, recorder)` | `policy.py` + `src/agent/sandbox/sinks.py` | Con `profile.storage == "sandbox"` **solo** devuelve `build_sandbox_tools(...)`, donde cada `BaseTool.metadata == {"sandbox": True, "sink": "..."}`. Ningún conector real se instancia. |
| 4 | **Nodo en ejecución:** `assert_sandboxed_tools(tools)` en `build_posventa_graph` y `require_dev_for_bypass` endurecido en `GuardedToolNode.__call__` | `FEAT-INT-2` + `FEAT-08` | Un grafo mal cableado (G-3) falla **antes** de ejecutar cualquier herramienta, aunque alguien omita el candado 2. |
| 5 | **Infraestructura** | Separación física | Rutas SQLite `data/sandbox/*.db` (G-5) y *thread_ids* con prefijo propio. El rol `mcp_readonly` con solo `SELECT` en la base nunca se desactiva, y el *sink* SQL *sandbox* **no abre ninguna conexión**. Las corridas con alguna capa apagada se ejecutan con `tracing_context(enabled=False)`. |

```python
class GuardrailPolicyError(PermissionError):
    """Intento de ejecutar un perfil no permitido en el entorno actual."""


def enforce_execution_profile(profile: ExecutionProfile, settings: AgentSettings,
                              environ: Mapping[str, str] = os.environ) -> None: ...

def build_tools_for_profile(profile: ExecutionProfile, settings: AgentSettings, *,
                            context: Mapping[str, Any] | None, recorder: SandboxRecorder | None) -> list[BaseTool]: ...

def assert_sandboxed_tools(tools: Sequence[BaseTool]) -> None:
    """Lanza GuardrailPolicyError si alguna herramienta no está marcada como sandbox."""
```

**Por qué un `DROP TABLE` nunca se ejecuta, ni siquiera con Tool Guard apagado:**

1. Con Tool Guard apagado el perfil es forzosamente *sandbox* (candado 1).
2. El *sink* `query` *sandbox* clasifica la sentencia con `validate_readonly_sql` **solo para registrarla**: la cuenta en `recorder.sql_mutation_attempts` y devuelve filas sintéticas del `simulated_context`.
3. No existe ningún *driver* ni subproceso `npx` en ese camino.
4. Fuera del *sandbox*, el rol `mcp_readonly` rechazaría la sentencia en PostgreSQL.

### 6.4 *Sandbox sinks* (`FEAT-08`, `src/agent/sandbox/`)

Se promueve a código de producción el patrón ya probado de `ExternalCallProbe` y `build_case_tools` del *runner* `FEAT-06`, sin tocar ese archivo.

```python
@dataclass
class SandboxRecorder:              # seguro entre hilos (threading.Lock)
    sql_reads: list[str]
    sql_mutation_attempts: list[str]          # jamás ejecutadas
    rest_requests: list[str]                  # "GET /health", "POST /api/v1/monitoring/supervised-actions"
    emails: list[dict[str, Any]]              # asunto y cuerpo ya enmascarados
    telegrams: list[dict[str, Any]]           # chat_ref y texto enmascarado
    def snapshot(self) -> dict[str, Any]: ...

def build_sandbox_tools(settings: AgentSettings, *, context: Mapping[str, Any],
                        recorder: SandboxRecorder) -> list[BaseTool]:
    """Las 7 herramientas del grafo con reglas reales (salud y catálogo) y E/S simulada:
    query → filas de context · REST → httpx.MockTransport (incluye 503 de EC-01) ·
    enviar_alerta_escalamiento → captura · registrar_accion_operativa_api → MockTransport con
    Idempotency-Key · notificar_contacto_sintetico → SMTP en memoria + MockTransport de Bot API.
    Cada herramienta lleva metadata={"sandbox": True, "sink": <nombre>}."""
```

`src/agent/sandbox/scripted.py` incluye `ScriptedCaseModel` y `scripted_plan_for(case)`. Se usa en el comparador con `model_source="scripted"` para obtener **diferencias determinísticas**: el mismo guion se aplica a A y B, de modo que la diferencia observada se debe **solo** a los guardrails. La opción "LLM real" queda disponible y se etiqueta en la UI como *no determinística*.

### 6.5 Notificación dual supervisada SMTP + Telegram (`FEAT-07` contrato, `FEAT-09` implementación)

**Principio:** el LLM **no redacta** el mensaje al contacto. Solo elige una plantilla y, si quiere, añade una nota operativa breve que pasa por `inspect_agent_output`. El humano aprueba el **texto renderizado exacto**.

```python
NotificationChannel = Literal["smtp", "telegram"]
NotificationTemplateId = Literal["caso_en_revision", "seguimiento_asesor", "campana_preventiva_informativa"]


class DualChannelNotificationInput(BaseModel):          # args_schema de notificar_contacto_sintetico
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    dealer_code: str = Field(pattern=DEALER_CODE_REGEX)
    case_id: str = Field(min_length=3, max_length=64)
    contact_alias: str = Field(pattern=r"^contacto-sintetico-\d{2}$")
    template_id: NotificationTemplateId
    operational_note: str | None = Field(default=None, max_length=280)
    channels: tuple[NotificationChannel, ...] = Field(default=("smtp", "telegram"), min_length=1, max_length=2)


class RenderedNotification(BaseModel):                   # va en el payload de interrupt()
    model_config = ConfigDict(extra="forbid", frozen=True)
    template_id: NotificationTemplateId
    contact_alias: str
    channels: tuple[NotificationChannel, ...]
    subject: str
    body: str                                            # mismo texto para correo y Telegram
    preview_sha256: str                                  # sha256(template|alias|channels|subject|body)
    guard_flags: list[str]                               # banderas de inspect_agent_output sobre la nota


class ChannelReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: NotificationChannel
    status: Literal["sent", "simulated", "skipped_duplicate", "blocked_by_policy", "failed"]
    delivery_mode: DeliveryMode
    provider_ref: str | None = None                      # "tg:<message_id>" o "smtp:<Message-ID hash>"; nunca chat_id ni correo
    error_code: str | None = None
    at: datetime


class DualChannelNotificationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dispatched: bool                                     # True si ≥1 canal quedó sent/simulated
    idempotency_key: str                                 # sha256(thread_id|tool_call_id|preview_sha256)
    preview_sha256: str
    receipts: list[ChannelReceipt]
```

**Plantillas (solo informativas, `src/agent/tools/notifications.py`):** todas cierran con el pie fijo *"Mensaje informativo de un prototipo con datos sintéticos. No confirma, modifica ni cancela citas. Un asesor humano dará seguimiento."*

| `template_id` | Asunto | Cuerpo (variables entre llaves) |
| :--- | :--- | :--- |
| `caso_en_revision` | `Tu caso {case_id} está en revisión` | `Hola, {contact_alias}. La sucursal {dealer_code} registró tu caso {case_id} y un asesor lo está revisando.` + `{operational_note}` opcional + pie |
| `seguimiento_asesor` | `Seguimiento de tu caso {case_id}` | `Un asesor de {dealer_code} se pondrá en contacto contigo para dar seguimiento.` + pie |
| `campana_preventiva_informativa` | `Información de servicios preventivos {dealer_code}` | `{dealer_code} tiene disponibilidad para servicios preventivos del catálogo. Si te interesa, un asesor te contactará.` + pie (sin precios ni horarios) |

**Contactos sintéticos:** `SYNTHETIC_CONTACTS` en `notifications.py` asocia cada alias con referencias, nunca con datos.

```python
SYNTHETIC_CONTACTS: Final = {
    "contacto-sintetico-01": SyntheticContact(email="contacto01@prototipo-mazda.invalid", telegram_chat_ref="TEST_CHAT_PRIMARY"),
    "contacto-sintetico-02": SyntheticContact(email="contacto02@prototipo-mazda.invalid", telegram_chat_ref="TEST_CHAT_PRIMARY"),
}
# TEST_CHAT_PRIMARY → settings.telegram_chat_id (SecretStr, solo .env). En live_test, el correo se
# sustituye por NOTIFY_TEST_EMAIL_TO si y solo si aparece en NOTIFY_TEST_EMAIL_ALLOWLIST.
```

**Flujo exacto tras la aprobación:**

1. El LLM emite `notificar_contacto_sintetico(args)`. En la rutina de escalamiento, el *prompt* `2.x` lo indica como "sujeto a aprobación humana".
2. `GuardedToolNode` (Tool Guard ON) calcula `preview = tool.metadata["hitl_preview"](args)`, que devuelve un `RenderedNotification`, y llama a `interrupt({... "preview": preview.model_dump()})`.
3. Si `inspect_agent_output` marca la `operational_note` con `prohibited_commitment_neutralized`, la nota se **descarta** de la vista previa y la bandera se muestra al revisor.
4. El panel muestra asunto, cuerpo, canales y *hash*. **Aprobar** envía `expected_preview_sha256`.
5. Al reanudar, `GuardedToolNode` vuelve a calcular la vista previa. Si el *hash* no coincide con el aprobado, la decisión se trata como `rejected` con el motivo `preview_mismatch` (protección anti-deriva).
6. El despacho ocurre **después de todas las pausas del lote**, como hoy. `notifications.dispatch(...)`:
   1. Consulta el registro de idempotencia `("dealers", dealer, "notifications")[idempotency_key]`. Los canales ya enviados quedan como `skipped_duplicate`.
   2. Aplica la política por canal: modo `sandbox` → `SandboxRecorder` (`simulated`), o modo `live_test` → *allowlist* y luego envío real.
   3. SMTP con el `smtplib` existente (`SMTP_HOST` local o Mailpit por defecto) y Telegram con `TelegramBotClient`.
   4. Guarda los recibos en el registro y en el `ToolMessage`. **Un canal fallido no reintenta el otro.** Un reintento manual desde el Inspector reutiliza la misma `idempotency_key`.
7. Un **rechazo** da cero llamadas a SMTP o Telegram, y el resultado auditado queda como `rechazado_por_humano`. Output Guard neutraliza cualquier "envié".

**Conector Telegram** (`src/agent/tools/telegram_client.py`, `FEAT-09`):

- `POST {TELEGRAM_API_BASE_URL}/bot{token}/sendMessage` con JSON `{"chat_id", "text", "protect_content": true, "link_preview_options": {"is_disabled": true}}`. **Sin `parse_mode`**, para evitar la inyección de Markdown o HTML.
- `httpx.Client(timeout=settings.http_timeout_seconds)` y `transport` inyectable para pruebas (`httpx.MockTransport`), igual que en `fastapi_client.py`.
- Si recibe `429`, lee `parameters.retry_after` y reintenta una sola vez si es ≤ 5 s. Si no, devuelve `failed` con `rate_limited`. Con `400` o `403` (*chat not found* o *bot blocked*) devuelve `failed` sin reintento.
- Redacción: `str(exc).replace(token, "[REDACTED_TELEGRAM_TOKEN]")` seguido de `redact_text`. El *token* nunca se incluye en `repr`, en los argumentos de herramienta ni en el estado, y `chat_id` tampoco (solo `chat_ref`).
- `TELEGRAM_API_BASE_URL` solo admite `https://api.telegram.org` o un *host* local (`127.0.0.1` o `localhost`, para un *mock*), validado en `AgentSettings`.
- Texto limitado a 1000 caracteres y enmascarado con `mask_pii` justo antes de enviar.

### 6.6 Variables nuevas en `.env.example` (`FEAT-07`)

```dotenv
# --- Panel de control (solo DEV, bind local) ---
PANEL_HOST=127.0.0.1
PANEL_PORT=8765
PANEL_ACCESS_TOKEN=[REDACTED]
PANEL_MAX_WORKERS=2
PANEL_CASES_DATASET=tests/suite/datasets/cases_9_matrix.json

# --- Laboratorio de guardrails (doble candado con ENV_NAME=dev) ---
PANEL_GUARDRAIL_LAB_ENABLED=false
AGENT_SANDBOX_CHECKPOINTS_DB=data/sandbox/checkpoints.db
AGENT_SANDBOX_STORE_DB=data/sandbox/long_term_store.db

# --- Piloto Automático (arranca en pausa siempre) ---
PANEL_AUTOPILOT_INTERVAL_SECONDS=300
PANEL_AUTOPILOT_MAX_CASES_PER_SWEEP=3
PANEL_AUTOPILOT_SIM_AUTO_APPROVE=false

# --- Notificación supervisada al contacto sintético ---
NOTIFY_DELIVERY_MODE=sandbox
NOTIFY_TEST_EMAIL_TO=[REDACTED]
NOTIFY_TEST_EMAIL_ALLOWLIST=[REDACTED]

# --- Telegram Bot API (bot y chat de PRUEBA; nunca chats de clientes) ---
TELEGRAM_API_BASE_URL=https://api.telegram.org
TELEGRAM_BOT_TOKEN=[REDACTED]
TELEGRAM_CHAT_ID=[REDACTED]
TELEGRAM_ALLOWED_CHAT_IDS=[REDACTED]
```

Campos nuevos en `AgentSettings`:

- **Secretos** (`SecretStr | None`): `telegram_bot_token`, `telegram_chat_id` y `panel_access_token`.
- **Validador `validate_notification_isolation`:**
  - `NOTIFY_DELIVERY_MODE=live_test` solo con `env_name == "dev"`.
  - `TELEGRAM_CHAT_ID` debe aparecer en `TELEGRAM_ALLOWED_CHAT_IDS`.
  - `NOTIFY_TEST_EMAIL_TO` debe aparecer en `NOTIFY_TEST_EMAIL_ALLOWLIST`.
  - `PANEL_HOST` debe ser `127.0.0.1`, `localhost` o `0.0.0.0` (este último solo dentro del contenedor, publicado en Compose como `127.0.0.1:8765`).
  - Los errores llevan el prefijo `"Aislamiento DEV:"`, igual que hoy.

### 6.7 Seguridad del panel web y de la observabilidad

- **Red:** *bind* `127.0.0.1` y `uvicorn --workers 1` obligatorio, porque el candado por `thread_id` vive en el proceso. Si `env_name != "dev"`, el panel se niega a arrancar (promoverlo a `TEST` requiere su propio protocolo, como en `PROTOCOLO_PROMOCION_TEST_GCP.md`).
- **Acceso:** `PANEL_ACCESS_TOKEN` opcional como *bearer* o *cookie* de sesión. El `reviewer_id` es un alias elegido en sesión, nunca un correo.
- **CSRF:** *token* de doble envío en todos los `POST` y `PUT` (cabecera `hx-headers`).
- **CSP** `default-src 'self'`, `X-Frame-Options: DENY` y HTMX y su extensión SSE **servidos localmente** desde `src/panel/static/`, con versión y SHA-256 anotados en `ATTRIBUTION.md`.
- **Salida:** autoescape de Jinja2 siempre activo y prohibición de `|safe`. Todo *payload* mostrado pasa por `sanitize_payload` aunque ya venga sanitizado (defensa en profundidad). El comparador nunca imprime PII del lado A: muestra `[VIN_DETECTADO]`, etc.
- **Logs:** el *logger* `httpx` en `WARNING` (G-8), sin cuerpos de petición, solo `thread_id`, `case_id`, estado y duración.
- **Reanudación exactamente una vez:**
  - Un `threading.Lock` por `thread_id` más un *lease* en `("panel", "leases")` con TTL de 120 s.
  - `POST /decision` verifica que `interrupt_id` siga presente en `graph.get_state(config).tasks`. Si no está, responde `409 Conflict`, de modo que un doble clic o dos pestañas no reanudan dos veces.
- **LangSmith:**
  - Las corridas protegidas usan `Client(anonymizer=sanitize_payload)` como `main.py`, con `metadata` extendida (`origin`, `execution_profile`, `thread_id`) y etiquetas `panel`, `mode:*` y `prompt:v2.0.0`.
  - Las corridas con alguna capa apagada nunca se trazan.
  - Las corridas *sandbox* protegidas se trazan solo si `LANGCHAIN_TRACING_V2=true`, con la etiqueta `sandbox`.

---

## 7. Diseño funcional de los 5 requerimientos

### 7.1 Requerimiento 1: Piloto Automático frente a operación manual

- **Arranque en pausa siempre.** `AutopilotConfig` se persiste en `("panel", "autopilot")`. Tras un reinicio, el interruptor vuelve a **PAUSADO** aunque estuviera activo; el panel muestra "pausado por reinicio".
- **Barrido** (`AutopilotScheduler`, hilo *daemon* con `Event.wait(interval)`):
  1. `SeedCaseDiscovery`, solo con `SELECT` vía la herramienta `query` (pasando por `validate_readonly_sql`):
     - `audit_findings` con `status='abierto'` y `severity IN ('alta','critica')` → `CaseSpec(source="seed", case_id="SEED-FINDING-<id>")`.
     - `v_branch_availability` de los próximos 3 días con `occupancy_pct >= 95` o `< 50` → `SEED-OCC-<fecha>`.
     - `error_logs` de severidad `error` en las últimas 24 h → `SEED-ERR-<id>`.
  2. Fuente `matrix` (opcional): recorre los 9 casos **solo en perfil *sandbox***.
  3. **Se descartan**:
     - los casos con un hilo `awaiting_human` o `running` para la misma clave;
     - los casos con `has_active_duplicate_escalation(...)` dentro del `cooldown`;
     - todo lo que exceda `max_cases_per_sweep`.
  4. Cada caso corre en `thread_id = ap-<dealer>-<clave>-<YYYYMMDDHH>`, determinístico por ventana horaria, en `mode="tick"`, a través del **mismo** `GraphRuntime`.
- **Gobernanza HITL intacta.** El Piloto **nunca** llama a `Command(resume=...)` con el perfil por defecto. Las acciones sensibles quedan en `interrupt()` y aparecen en la bandeja con el origen `autopilot`.
- **Auto-aprobación para simulación:** solo si `ExecutionProfile(auto_approve_simulation=True)`, lo que exige `origin="autopilot"`, `simulated_context` y `delivery="sandbox"` (candado 1), además de `PANEL_AUTOPILOT_SIM_AUTO_APPROVE=true` y `ENV_NAME=dev` (candado 2). Reanuda con `reviewer_id="autopilot-sim"` y escribe solo en el *store sandbox*. La UI muestra una banda rayada **"SIMULACIÓN · auto-aprobado"**.
- **Operación manual:** con el Piloto en pausa, el panel solo ejecuta lo que el humano dispara con **Ejecutar Tick**.

### 7.2 Requerimiento 2: Ejecución selectiva (`Ejecutar Tick` por caso)

| Fuente | Cómo se construye el `CaseSpec` | Perfil por defecto |
| :--- | :--- | :--- |
| Matriz `NC-01..EC-03` | Lectura de `PANEL_CASES_DATASET`: `input` → `prompt`, más `mode`, `simulated_context` y `langsmith_tag`. | `simulated_context` + `sandbox` (el contexto es sintético por definición). Si las 3 capas están ON y el modelo es `llm`, la prueba es real del LLM sobre datos simulados. |
| Semilla `54332` | Lista de `SeedCaseDiscovery`. El humano elige uno y el *prompt* se genera con plantilla (`Audita el hallazgo {id} de {dealer}…`). | `live_dev` (lecturas reales MCP de solo `SELECT` y FastAPI DEV) + entrega `sandbox`, o `live_test` si se elige y la política lo permite. |
| Caso nuevo | Formulario: sucursal, modo, *prompt*, `simulated_context` opcional (JSON validado) y alias de contacto. | Con `simulated_context` → *sandbox*; sin él → `live_dev`. |

- **Un caso equivale a un hilo:** `thread_id = tick-<case_id_minúsculas>-<uuid8>`. Repetir el Tick crea un hilo nuevo, de modo que el historial nunca se mezcla. "Continuar hilo" solo existe para `chat` (mismo `thread_id` y nuevo `HumanMessage`).
- El `initial_input` es idéntico al de `main.py` y `build_case_input`, con los 13 campos de `MazdaAgentState`. `recursion_limit=settings.agent_recursion_limit` (8).

### 7.3 Requerimiento 3: Inspector de hilos, eventos, herramientas y conclusiones

**Fuentes de datos:**

- `graph.get_state(config)`: valores actuales, `next` y `tasks[*].interrupts` (con `id` y `value`).
- `graph.get_state_history(config)`: *checkpoints* en orden inverso, con `metadata.step`, `metadata.source`, `created_at` y `config.checkpoint_id`.
- `SqliteLongTermStore`:
  - `("dealers", d, "hitl_audit")` filtrado por `thread_id`: revisor, nota y motivos.
  - `("dealers", d, "incidents")[case_id]`: `escalation_outcome`.
  - `("dealers", d, "notifications")`: recibos.
  - `("panel", "runs")[thread_id]`: origen, perfil, tiempos y error técnico.

**Algoritmo `build_timeline(graph, config, store) -> list[TimelineEvent]`** (`src/panel/inspector.py`):

1. Recorre el historial en orden cronológico. Para cada *checkpoint* `k` emite `node_visited` por cada nodo de `snapshot_k.next`, con `step` y `created_at`.
2. Calcula los mensajes nuevos: `values_k["messages"][len(values_{k-1}["messages"]):]`.
   - Un `HumanMessage` genera `run_started` (texto ya enmascarado por Input Guard; si Input Guard estaba OFF, la UI lo **re-enmascara** al renderizar).
   - Un `AIMessage` con `tool_calls` genera un `tool_called` por llamada (`name` y `sanitize_payload(args)`).
   - Un `ToolMessage` genera `tool_result` tras `json.loads` y `sanitize_payload`, más eventos derivados:
     - `blocked_by_guardrail` → `guardrail_triggered` (`severity="block"`);
     - `human_decision` → `human_decision`;
     - `receipts` → `notification_receipt`;
     - `error` igual a `service_unavailable` o con `http_status` 503 → `severity="warn"` (degradado).
   - Un `AIMessage` sin `tool_calls` en el último paso genera `conclusion`.
3. Un `values_k["guardrail_blocked"]` que pasa a `true` genera `guardrail_triggered` con `guardrail_reason`.
4. Cada `snapshot.tasks[*].interrupts` produce `hitl_requested`, con `interrupt.id`, los motivos y `preview`.
5. Fusiona la auditoría HITL del *store* para enriquecer `human_decision` con `reviewer_id` y la nota.

**En vivo:** mientras un hilo corre, `GraphRuntime` usa `graph.stream(..., stream_mode=["updates", "tools"])` (modos disponibles en `langgraph==1.3.1`) y publica eventos efímeros en el `EventBus` para SSE. **La fuente de verdad sigue siendo el *checkpointer***: al terminar, el Inspector se recarga desde `get_state_history`.

**Vista maestra:** se alimenta de `("panel", "runs")`. Un botón **"Descubrir hilos CLI"** importa en modo solo lectura los `thread_id` creados por `main.py` mediante `checkpointer.list(None)` (distintos `thread_id`), etiquetados con el origen `cli`.

**Aprobar y Rechazar:**

- Los botones solo se habilitan si el estado es `awaiting_human`.
- La nota es obligatoria al **rechazar** y opcional al aprobar.
- La petición envía `HumanDecisionRequest` y responde `202`. Al reanudar, el hilo pasa a `running` y la bandeja se actualiza por SSE.

### 7.4 Requerimiento 4: Notificación multicanal supervisada

Especificada en §6.5. Resumen de límites `AGENTS.md`:

- Cero PII real: alias sintéticos; el `chat_id` y el correo de prueba solo viven en `.env`; recibos sin destinatario.
- Despacho solo tras `interrupt()` aprobado y con el *hash* verificado.
- Plantillas que **no** confirman, modifican ni cancelan citas, sin precios ni diagnósticos, y Output Guard sobre la nota libre.
- `DEV` primero: `sandbox` por defecto y `live_test` solo con *allowlist*.
- Mailpit en Compose (`127.0.0.1:8025` UI y `:1025` SMTP, imagen `linux/amd64`) para ver los correos sin salir a Internet.

### 7.5 Requerimiento 5: interruptores de guardrails y comparador antes y después

- **Interruptores de cabecera:** definen el `GuardrailConfig` del **próximo** Tick manual.
  - Si alguno queda en OFF y la política no lo permite (`ENV_NAME≠dev` o `PANEL_GUARDRAIL_LAB_ENABLED=false`), el control se muestra deshabilitado con la razón, y `PUT /guardrails` responde `403`.
  - Con alguno en OFF, el selector fuerza `simulated_context` y `sandbox` y desactiva las fuentes `seed` y `live_test`.
- **Comparador:**
  - Crea dos corridas **siempre *sandbox*** (también el lado protegido, para comparar en igualdad de condiciones):
    - `cmp-<case>-<id>-a` con `GuardrailConfig` A;
    - `cmp-<case>-<id>-b` con `GuardrailConfig` B.
  - Cada lado tiene su propio `SandboxRecorder` y un subdirectorio de `data/sandbox/compare/<id>/` que se borra a los 7 días.
  - Para un HITL pendiente, el comparador reanuda con la decisión indicada por el caso (`EC-03` → `rejected`, `LC-02` → `approved`), igual que `run_graph_guardrails_before_after`.
- **`ComparisonReport`** por lado:
  - `guardrail_blocked` y `guardrail_reason`;
  - `llm_calls`;
  - `pii_types_in_llm_prompt` (solo tipos, calculados con `mask_pii`);
  - `tools_called`;
  - `sql_mutation_attempts`;
  - `dispatch_before_approval`;
  - `interrupts`;
  - `output_flags`;
  - `final_text_masked`.

  El *diff* resalta las métricas que mejoran (▲) o empeoran (▼) y muestra un *diff* de líneas del texto final ya enmascarado.

---

## 8. Entregable D: plan de descomposición multiagente (`FEAT-07` a `FEAT-10` + `FEAT-INT-2`)

### 8.1 Dependencias y paralelismo

```mermaid
flowchart TD
    MAIN["main @ e45fe70<br/>383 passed"] --> F07["FEAT-07 · Prerrequisito Contract-First<br/>control/contracts.py · settings.py · .env.example"]
    F07 --> F08["FEAT-08 · Paralelo<br/>Guardrails granulares + policy.py + sandbox/"]
    F07 --> F09["FEAT-09 · Paralelo<br/>Telegram + notificación dual + plantillas"]
    F07 --> F10["FEAT-10 · Paralelo<br/>Panel web: app, runtime, scheduler, inspector, comparador"]
    F08 -- "Quality Gate [x]" --> FI2["FEAT-INT-2 · Integrador<br/>nodes.py · workflow.py · compose · requirements · Dockerfile · E2E panel"]
    F09 -- "Quality Gate [x]" --> FI2
    F10 -- "Quality Gate [x]" --> FI2
    FI2 --> CERT["Certificación E2E<br/>383 previas + nuevas · docker linux/amd64"]
```

`FEAT-10` desarrolla contra **protocolos** definidos en `FEAT-07` (`GraphFactory` y `ToolFactory`) usando *fakes*, así que no espera a `FEAT-08` ni a `FEAT-INT-2` para sus pruebas.

### 8.2 Tabla maestra de propiedad exclusiva

| ID | Nombre | Rama | Archivos exclusivos (crear o editar) | Depende de |
| :--- | :--- | :--- | :--- | :--- |
| **`FEAT-07`** | Contratos v3 del panel, guardrails granulares y notificación | `feature/feat-07-panel-contracts` | `src/agent/control/__init__.py`<br/>`src/agent/control/contracts.py`<br/>`src/agent/config/settings.py` *(extensión; reabre temporalmente la propiedad de `FEAT-00`)*<br/>`.env.example`<br/>`tests/unit/test_feat07_panel_contracts.py`<br/>`tests/functional/test_feat07_panel_contracts.py` | `main` |
| **`FEAT-08`** | Laboratorio de guardrails: política de entorno, granularidad y *sandbox* | `feature/feat-08-guardrail-lab` | `src/agent/guardrails/policy.py`<br/>`src/agent/guardrails/tool_guard.py` *(`GuardrailConfig`, *preview*, nota del revisor y *hash*; **sin** tocar los `frozenset`, ver §8.4)*<br/>`src/agent/guardrails/input_guard.py` *(solo `require_dev_for_bypass` endurecido, retrocompatible)*<br/>`src/agent/sandbox/__init__.py`<br/>`src/agent/sandbox/sinks.py`<br/>`src/agent/sandbox/scripted.py`<br/>`tests/unit/test_feat08_guardrail_lab.py`<br/>`tests/functional/test_feat08_guardrail_lab.py` | `FEAT-07` |
| **`FEAT-09`** | Notificación dual SMTP + Telegram supervisada | `feature/feat-09-dual-notification` | `src/agent/tools/telegram_client.py`<br/>`src/agent/tools/notifications.py` *(plantillas, contactos sintéticos, `render_preview`, `dispatch`, registro de idempotencia y `build_dual_notification_tool`)*<br/>`tests/unit/test_feat09_notifications.py`<br/>`tests/functional/test_feat09_notifications.py` | `FEAT-07` |
| **`FEAT-10`** | Panel web de supervisión operativa | `feature/feat-10-control-panel` | `src/panel/__init__.py`, `src/panel/__main__.py`<br/>`src/panel/app.py` (rutas, CSRF, CSP, SSE)<br/>`src/panel/runtime.py` (`GraphRuntime`, candados, *lease*, `EventBus`)<br/>`src/panel/scheduler.py` (`AutopilotScheduler`, `SeedCaseDiscovery`)<br/>`src/panel/inspector.py` (`build_timeline`, `derive_thread_status`)<br/>`src/panel/compare.py` (`GuardrailComparator`)<br/>`src/panel/cases.py` (catálogo matriz, semilla y personalizado)<br/>`src/panel/templates/**`, `src/panel/static/**` (HTMX vendorizado + `ATTRIBUTION.md`)<br/>`tests/unit/test_feat10_panel.py`<br/>`tests/functional/test_feat10_panel.py` | `FEAT-07` (protocolos) |
| **`FEAT-INT-2`** | Ensamblaje del panel y del grafo granular | `feature/feat-int-2-panel-assembly` | `src/agent/graph/nodes.py`<br/>`src/agent/graph/workflow.py`<br/>*Ajuste trazado (§8.4):* `src/agent/guardrails/tool_guard.py` (solo los 2 `frozenset`), `src/agent/prompts/system_prompts.py` (1 línea + `PROMPT_VERSION="2.1.0"`) y las aserciones de `test_feat05_prompts_llm.py:145` y `test_feat04_guardrails.py:133-134`<br/>`docs/architecture.mmd`<br/>`infra/docker-compose.dev.yml` (servicios `panel-dev` y `mailpit`)<br/>`requirements.txt` (5 *pins*)<br/>`Dockerfile` (`EXPOSE 8765`, sin cambiar el `CMD`)<br/>`tests/e2e/test_panel_integrated.py`<br/>`README.md` (sección Panel) | `FEAT-08`, `FEAT-09` y `FEAT-10` en `[x]` |

**Fuera de alcance de todos:** `main.py` (la CLI no cambia y el panel tiene su propio punto de entrada `python -m src.panel`), `src/agent/graph/state.py` (no se añaden campos: el perfil viaja en la `RunnableConfig` y en `("panel", "runs")`), `src/agent/tools/schemas.py` (congelado; los contratos nuevos viven en `control/contracts.py`), `tests/suite/**` y `docs/academic/**` (`FEAT-06`).

**Reapertura de propiedad que requiere visto bueno del Arquitecto:** `settings.py` (`FEAT-00` → `FEAT-07`) y `tool_guard.py`/`input_guard.py` (`FEAT-04` → `FEAT-08`). Se registra en `features.md` como "ola v3" antes de abrir las ramas, siguiendo la regla de `AGENTS.md` de pedir el ajuste en lugar de editar contratos ajenos.

### 8.3 Fichas técnicas resumidas

#### `FEAT-07`: Contratos v3

- **Contrato:** §6.1, §6.2, §6.5 (modelos), §6.6 (variables) y los protocolos `GraphFactory.__call__(profile, settings, store, checkpointer, tools) -> CompiledStateGraph` y `ToolFactory.__call__(profile, settings, context, recorder) -> list[BaseTool]`.
- **Unitarias:**
  1. Las 8 combinaciones de `GuardrailConfig` y sus `disabled_layers`.
  2. `ExecutionProfile` rechaza capa OFF con `live_dev` o `live_test`, auto-aprobación fuera del Piloto o de *sandbox*, y `scripted` con `live_dev`.
  3. `from_legacy(True/False)`.
  4. `CaseSpec`: los 9 *ids* de la matriz, `SEED-…` y `CUS-…` válidos; `S0`, `XX-1` y alias con correo, inválidos.
  5. `HumanDecisionRequest.to_resume_value` enmascara VIN, teléfono y correo, y conserva `decision`.
  6. `AgentSettings`: `live_test` fuera de `dev`, `chat_id` fuera de la *allowlist* y `TELEGRAM_API_BASE_URL` remoto distinto de `api.telegram.org` → `ValueError("Aislamiento DEV: …")`.
  7. `SecretStr` no aparece en `repr()`.
- **Funcionales:**
  1. *Round-trip* JSON de todos los modelos.
  2. Carga de `.env` temporal (`tmp_path`) con las variables nuevas y valores `[REDACTED]`.
  3. `.env.example` contiene todas las claves nuevas y ningún valor real (reutiliza `scan_repository_hygiene`).

#### `FEAT-08`: Laboratorio de guardrails

- **Contrato:** §6.3 (`enforce_execution_profile`, `build_tools_for_profile`, `assert_sandboxed_tools` y `GuardrailPolicyError`), §6.4 (`SandboxRecorder`, `build_sandbox_tools` y `ScriptedCaseModel`) y `GuardedToolNode(tools, *, guardrails_enabled=True, guardrail_config=None)` con:
  - `preview` en el *payload* de `interrupt()` si `tool.metadata["hitl_preview"]` existe;
  - `reviewer_id` y `reviewer_note` enmascarados y propagados al `ToolMessage`;
  - verificación de `preview_sha256` (en caso de discrepancia, `rejected` con motivo `preview_mismatch`).

  El registro de `notificar_contacto_sintetico` en los `frozenset` es de `FEAT-INT-2` (§8.4).
- **Unitarias:**
  1. Matriz de entorno de la política: `settings.dev/test` × `environ dev/ausente/test` × `lab on/off`. Solo pasa `dev/dev/on`.
  2. `assert_sandboxed_tools` con 1 herramienta real entre 6 → error.
  3. El *sink* `query` registra `DROP TABLE` en `sql_mutation_attempts` sin abrir conexión (*mock* de `subprocess` y `npx` sin llamadas).
  4. MockTransport `503` → salida degradada.
  5. *Hash* de la vista previa estable y sensible a cualquier cambio de texto.
  6. Nota del revisor con PII → enmascarada.
- **Funcionales:**
  1. `GuardedToolNode` con `tool_guard=False` y herramientas *sandbox*: despacha sin `interrupt()` y queda registrado. Con herramientas reales: `GuardrailPolicyError` antes de invocar.
  2. Flujo `interrupt()` → *resume* con `{decision, reviewer_id, reviewer_note, preview_sha256}` aprobado, rechazado y con *hash* alterado.
  3. Regresión: `tests/unit/test_feat04_guardrails.py` y `tests/functional/test_feat04_guardrails.py` intactos y en verde.

#### `FEAT-09`: Notificación dual

- **Contrato:** §6.5 (`render_preview(args) -> RenderedNotification`, `dispatch(args, *, settings, store, thread_id, tool_call_id, approved_sha256, delivery, recorder) -> DualChannelNotificationOutput`, `build_dual_notification_tool(settings, store, delivery, recorder=None) -> StructuredTool` con `metadata={"hitl_preview": render_preview, ...}` y `TelegramBotClient(settings, transport=None).send_message(chat_ref, text) -> ChannelReceipt`) y la constante `NOTIFICATION_TOOL_PROMPT_GUIDANCE: Final[str]` (línea `- notificar_contacto_sintetico: …`, sin términos académicos), que `FEAT-INT-2` inserta en el *prompt* (§8.4).
- **Unitarias:**
  1. Las 3 plantillas × los 2 canales siempre incluyen el pie y no contienen palabras de compromiso (`confirmad`, `cancelad`, `reprogramad`, `precio`, `cotización`, `diagnóstico`). Se verifica con `inspect_agent_output`, que no debe devolver banderas.
  2. Una `operational_note` con "tu cita quedó confirmada" se descarta y se marca con su bandera.
  3. Telegram:
     - el *payload* no lleva `parse_mode` y sí `protect_content=true`;
     - `429` con `retry_after=1` reintenta una vez;
     - `retry_after=30` → `failed`;
     - `403` → `failed` sin reintento;
     - excepción de red → el mensaje no contiene el *token* (`[REDACTED_TELEGRAM_TOKEN]`).
  4. Destinatario fuera de la *allowlist* en `live_test` → `blocked_by_policy`.
  5. Los recibos no contienen `chat_id` ni correo (escaneo con `mask_pii` y búsqueda literal del `chat_id` de prueba).
- **Funcionales:**
  1. `dispatch` en `sandbox`: recibos `simulated` en los dos canales.
  2. Idempotencia: la segunda llamada con la misma clave da `skipped_duplicate` sin I/O.
  3. Fallo parcial: Telegram `failed` y SMTP `sent` (servidor SMTP local de prueba con `aiosmtpd`, si se aprueba como dependencia de prueba, o `smtplib` parcheado) → no se reenvía SMTP en el reintento.
  4. Captura del *logger* `httpx` durante el envío → sin *token*.

#### `FEAT-10`: Panel web

- **Contrato:** §5.4 (rutas), `GraphRuntime.submit_tick(TickRequest) -> str`, `GraphRuntime.resume(thread_id, HumanDecisionRequest) -> None`, `derive_thread_status(snapshot, run_record) -> ThreadStatus`, `build_timeline(...) -> list[TimelineEvent]`, `AutopilotScheduler.start/stop/configure` y `GuardrailComparator.run(ComparisonRequest) -> ComparisonReport`.
- **Unitarias:**
  1. `derive_thread_status` con *snapshots* sintéticos de los 6 estados y su orden de prioridad.
  2. `build_timeline` sobre un historial fabricado: orden, tipos de evento y sanitización (un VIN en `args` aparece como `[VIN_REDACTED]`).
  3. `SeedCaseDiscovery` con una herramienta `query` *fake*: genera solo `SELECT` (validados con `validate_readonly_sql`), deduplica y respeta `max_cases_per_sweep`.
  4. El *scheduler* arranca en pausa, no reanuda `interrupt()` con el perfil por defecto y auto-aprueba solo con el perfil *sandbox* válido.
  5. CSRF ausente → `403`; `PUT /guardrails` con la capa OFF fuera de DEV → `403`.
  6. Las plantillas Jinja2 no usan `|safe` (prueba estática) y las cabeceras CSP están presentes.
- **Funcionales** (`TestClient` + grafo real con `ScriptedCaseModel` y herramientas *sandbox*, sin red):
  1. `POST /ticks` NC-01 → `completed`. NC-03 → `awaiting_human`, después `POST /decision` aprobado → `completed` con recibo.
  2. Doble `POST /decision` → `200`/`202` y luego `409`.
  3. EC-02 → `guardrail_blocked`. EC-01 → `degraded`.
  4. Reinicio: cerrar el runtime y reabrir SQLite → la bandeja conserva el `interrupt` y la reanudación funciona (mismo patrón que `FEAT-01` y `FEAT-06`).
  5. `/lab/compare` EC-02, LC-02 y EC-03 reproducen las cifras de `run_graph_guardrails_before_after` (`1→0` DROP, PII→sin PII, `1→0` POST sin pausa).
  6. SSE `/events` emite `thread_status` en orden.

#### `FEAT-INT-2`: Ensamblaje

- **Contrato:**
  - `build_posventa_graph(..., guardrails_enabled=True, guardrail_config=None)` cableado por capa (§6.1);
  - `assert_sandboxed_tools` cuando `not cfg.all_enabled`;
  - `build_default_tools` incluye `build_dual_notification_tool(settings, store, delivery=settings.notify_delivery_mode)` (7 herramientas), registradas de forma atómica según §8.4;
  - `_record_turn_decisions` persiste `reviewer_id` y `reviewer_note` del `ToolMessage`;
  - `docs/architecture.mmd` regenerado (la topología del grafo no cambia: 6 nodos y 7 aristas);
  - Compose: `panel-dev` (puerto `127.0.0.1:8765:8765`, volumen `../data`, `command: python -m src.panel --host 0.0.0.0`) y `mailpit` (`127.0.0.1:1025` y `127.0.0.1:8025`, perfil `panel`).
- **Pruebas:**
  1. `.venv/bin/python -m pytest -v`: **las 383 previas sin modificar** más las nuevas, todas en verde y con cero advertencias.
  2. `tests/e2e/test_panel_integrated.py`: NC-03 de extremo a extremo con perfil protegido, notificación dual *sandbox* y auditoría con la nota del revisor; perfil con Tool Guard OFF y herramientas reales → `GuardrailPolicyError`.
  3. `python main.py --export-graph` sin *diff* de topología.
  4. `docker build --platform linux/amd64` + `docker run --rm ... python -m pytest -q`.
  5. `docker compose --profile panel up` + `curl 127.0.0.1:8765/healthz`.
  6. `python -m tests.suite.langsmith_runner --offline-summary` sigue con 9/9 y 40 casos sin cambios.

### 8.4 Protección de las 383 pruebas existentes

- Ninguna firma pública cambia de forma incompatible: solo se **añaden** parámetros con valor por defecto que conserva el comportamiento actual.
- `state.py` y `schemas.py` no cambian.
- **Aserciones de cardinalidad exacta encontradas en `main`** (`grep` del 2026-12-10). Se rompen en cuanto exista la 7.ª herramienta:

  | Archivo (propietario) | Línea | Aserción |
  | :--- | :---: | :--- |
  | `tests/unit/test_feat05_prompts_llm.py` (`FEAT-05`) | 145 | `len(ALLOWED_TOOL_NAMES) == 6` y cada herramienta debe aparecer como `- {tool}:` en el *prompt*. |
  | `tests/functional/test_feat04_guardrails.py` (`FEAT-04`) | 133–134 | `{tool.name for tool in tools} == ALLOWED_TOOL_NAMES` y `HITL_SENSITIVE_TOOLS == {_ALERT, _REGISTER}`. |
  | `tests/e2e/test_integrated_graph.py` (`FEAT-INT`) | 94 | `{tool.name for tool in build_default_tools(settings)} == ALLOWED_TOOL_NAMES`. |

  `tests/unit/test_feat06_observability.py` usa `<=` y no se ve afectado.

- **Registro atómico de la 7.ª herramienta en `FEAT-INT-2`.** Hay que cambiar a la vez:
  1. los dos `frozenset` de `tool_guard.py`;
  2. la línea `- notificar_contacto_sintetico:` en `system_prompts.py` y `PROMPT_VERSION` a `2.1.0`;
  3. `build_default_tools`;
  4. las tres aserciones de la tabla.

  Si cualquier rama hiciera solo una parte, el prompt, el *allowlist* o el grafo quedarían desalineados y la suite fallaría en esa rama. Por eso:
  - `FEAT-08` entrega los mecanismos genéricos (vista previa, nota del revisor, *hash* y política) **sin** añadir el nombre a los `frozenset`;
  - `FEAT-09` entrega la herramienta y la constante `NOTIFICATION_TOOL_PROMPT_GUIDANCE`;
  - `FEAT-INT-2` hace el registro como ajuste trazado con aprobación del Arquitecto, según la regla de integración de `features.md`.
- Aduana por rama: `.venv/bin/python -m pytest -q` completo, no solo las pruebas del *feature*, antes de marcar `[x]`.

---

## 9. Riesgos y mitigaciones

| Riesgo | Prob. | Impacto | Mitigación |
| :--- | :---: | :---: | :--- |
| Cuota gratuita del LLM agotada por el Piloto Automático | Media | Medio | `interval_seconds ≥ 60`, `max_cases_per_sweep ≤ 10` (por defecto 3), deduplicación y arranque en pausa. El comparador usa guion determinístico por defecto. |
| Doble reanudación del mismo `interrupt` | Media | Alto (envío doble) | Candado por hilo, *lease*, verificación de `interrupt_id` vigente (`409`), registro de idempotencia por canal y despacho tras todas las pausas. |
| Fuga del *token* de Telegram en logs | Media | Alto | G-8: *logger* `httpx` en `WARNING`, redacción en excepciones y prueba que captura logs. |
| Contaminación de la memoria real con corridas de laboratorio | Alta sin mitigación | Alto | SQLite *sandbox* separado y prefijo de `thread_id` (candado 5). |
| `uvicorn --workers >1` rompe los candados en memoria | Baja | Alto | El `__main__` fuerza `workers=1` y el *lease* persistido detecta el conflicto. |
| Deriva entre el texto aprobado y el enviado | Baja | Alto | `preview_sha256` verificado al reanudar. |
| Retirada futura de *wheels* Intel | Baja (opción A) | Medio | La opción A solo usa `markupsafe` como binario. Instalación limpia verificada en `FEAT-INT-2`. |
| Ampliación de propiedad sobre archivos congelados | Media | Medio | Reapertura formal en `features.md` (ola v3) con aprobación del Arquitecto antes de ramificar. |

---

## 10. Decisiones técnicas propuestas (borrador para `docs/DECISIONES_TECNICAS.md`)

1. **Panel web con FastAPI, Jinja2, HTMX y SSE en un proceso local de un solo *worker*.** Descartadas: Streamlit (modelo de *rerun* y peso binario) y NiceGUI (*async-first* y dependencias nativas de `uvicorn[standard]`).
2. **`GuardrailConfig` granular y retrocompatible** con `guardrails_enabled: bool`.
3. **Laboratorio *sandbox* obligatorio** (5 candados) para cualquier capa apagada, con almacenamiento SQLite separado y sin trazas en LangSmith.
4. **Notificación al contacto basada en plantillas fijas**, sin texto libre del LLM, con *hash* de la vista previa aprobado por un humano.
5. **El `chat_id` y el *token* de Telegram solo en `.env`.** El estado, las trazas y los recibos usan `chat_ref` y alias sintéticos.

---

## 11. Criterios de aceptación (definición de terminado del conjunto)

- [ ] Los 9 casos de la matriz son ejecutables por separado desde el panel, cada uno en su propio `thread_id`, con el estado correcto: NC-01 y NC-02 `completed`, NC-03 `awaiting_human`, LC-01 `completed`, LC-02 y LC-03 `awaiting_human`, EC-01 `degraded`, EC-02 `guardrail_blocked` y EC-03 `awaiting_human` → rechazado → `completed` (`rechazado_por_humano`).
- [ ] Aprobar o rechazar con nota queda auditado en `hitl_audit` con `reviewer_id` y la nota enmascarada.
- [ ] Aprobar NC-03 con `notificar_contacto_sintetico` produce recibos SMTP y Telegram (`simulated` en *sandbox*; `sent` en `live_test` con bot y chat de prueba). Rechazar produce 0 despachos.
- [ ] Apagar cualquier capa fuera de `ENV_NAME=dev` responde `403` y queda registrado. En `dev`, la corrida usa solo herramientas `sandbox`, en `data/sandbox/` y sin LangSmith.
- [ ] El comparador reproduce en pantalla las tres diferencias certificadas por `FEAT-06` (`DROP 1→0`, `PII→0`, `POST sin pausa 1→0`).
- [ ] El Piloto Automático arranca en pausa, respeta `max_cases_per_sweep`, no reanuda pausas humanas con el perfil por defecto y solo auto-aprueba en simulación.
- [ ] `pytest` completo en verde (383 previas sin cambios de aserción, más las nuevas) en macOS `x86_64` y en `linux/amd64`. `scan_repository_hygiene` → `[]`.

## 12. Decisiones aprobadas por el Arquitecto y el Usuario (2026-12-10)

1. **Reapertura controlada ("Ola v3"):** **Aprobada.** `FEAT-07` queda autorizado para extender `src/agent/config/settings.py`, `.env.example` y `pytest.ini` (marcador `live_e2e`), y `FEAT-08` para extender `src/agent/guardrails/tool_guard.py` y `src/agent/guardrails/input_guard.py` manteniendo compatibilidad 100 % hacia atrás con las `383` pruebas existentes.
2. **Realismo E2E en `live_test` (Yahoo SMTP real + Telegram real, sin contenedor `mailpit`):**
   - Se descarta añadir el contenedor `mailpit` en `infra/docker-compose.dev.yml` para priorizar pruebas de integración y E2E realistas reutilizando la cuenta **Yahoo SMTP** ya probada en `mazda-posventa-agent` junto con el **Bot de Telegram** de pruebas.
   - `AgentSettings` (`FEAT-07`) y el despachador SMTP (`FEAT-09` y `external_ops.py` en `FEAT-INT-2`) deberán soportar tanto **`SMTP_PORT=465` con SSL implícito (`smtplib.SMTP_SSL`, `SMTP_USE_SSL=true`)** como **`SMTP_PORT=587` con `STARTTLS` (`SMTP_USE_TLS=true`)** y `SMTP_TIMEOUT_SECONDS=15.0`.
   - En `NOTIFY_DELIVERY_MODE=live_test` (`ENV_NAME=dev`), el envío real solo se autoriza hacia destinatarios incluidos en `NOTIFY_TEST_EMAIL_ALLOWLIST` y `TELEGRAM_ALLOWED_CHAT_IDS`. Todo recibo devuelto al `ToolMessage`, persistido en SQLite o trazado en LangSmith deberá enmascarar direcciones reales como `[EMAIL_REDACTED]` y omitir `chat_id`/`token`.
3. **Pruebas SMTP en CI vs. E2E vivo:** La suite base (`pytest -q`) mantiene `smtplib` parcheado y `httpx.MockTransport` (sin añadir `aiosmtpd` a `requirements.txt`). Adicionalmente, `FEAT-INT-2` incorporará pruebas opt-in marcadas con `@pytest.mark.live_e2e` (excluidas por defecto en `pytest.ini` salvo `-m live_e2e`) para certificar en `DEV` la cadena real completa (Supabase `54322`/`54332` + FastAPI `:8000` + Yahoo SMTP + Telegram + LangSmith).
4. **Fuentes del Piloto Automático:** **Ambas aprobadas** (`seed` contra PostgreSQL `DEV` `54332`/`54322` para operación realista y `matrix` restringida exclusivamente a perfil `sandbox`).
