# Protocolo de promoción DEV → TEST en Google Cloud Run

El agente se ejecuta como **Cloud Run Job** con `python main.py --mode tick`. Cada promoción
requiere autorización explícita para el SHA, la imagen y el destino concretos. El código y los
datos del agente en TEST se limitan a la sucursal sintética `SYN-064`.

## 1. Evidencia y autorización

1. Ejecutar la suite completa en DEV con `.venv/bin/python -m pytest -v` en macOS Intel y
   con `docker run --rm mazda-posventa-langgraph:dev python -m pytest -v` sobre la imagen
   construida mediante `docker build --platform linux/amd64 -t mazda-posventa-langgraph:dev .`.
   Exigir que pase el 100 % en ambos entornos. Adjuntar arquitectura de la imagen, exportación
   Mermaid verificada, escaneo de higiene y lectura MCP viva de la semilla `54332`.
2. Preparar el expediente con el SHA Git completo, el diff contra el SHA activo en TEST, impacto,
   evidencia DEV, variables requeridas, identidad de servicio, permisos y plan de reversa. Registrar
   el ID de la imagen certificada y el digest de Artifact Registry después de su publicación
   autorizada. Promover ese mismo artefacto por digest, con referencia `[REDACTED]`.
3. Obtener autorización explícita para consultar o cambiar TEST. Tras recibirla, exportar la
   configuración vigente del Job mediante `gcloud run jobs describe` con `--format=export`
   y guardar en el expediente protegido el proyecto, región, Job, digest previo, argumentos,
   variables, versiones de secretos, identidad, red y configuración del programador. Si existe
   estado durable, respaldar ambos SQLite con una copia consistente mediante la API de backup
   de SQLite antes del cambio. Registrar cómo se restauró y verificó el respaldo en DEV.

## 2. Configuración de la tarea

| Variable de entorno | Valor o criterio de TEST |
| --- | --- |
| `ENV_NAME` | `test` |
| `DEFAULT_DEALER_CODE` | `SYN-064` |
| `LLM_PROVIDER` | `google` o `groq`, según lo aprobado |
| `GEMINI_MODEL`, `GROQ_MODEL` | `gemini-2.5-flash`, `llama-3.3-70b-versatile`, respectivamente, o los modelos certificados para la corrida |
| `LANGCHAIN_TRACING_V2` | `true` con credencial y proyecto TEST autorizados. `false` para una prueba que no requiera trazas |
| `LANGCHAIN_ENDPOINT` | `[REDACTED]` |
| `LANGCHAIN_PROJECT` | `mazda-posventa-langgraph-test` |
| `MCP_POSTGRES_PACKAGE` | `@modelcontextprotocol/server-postgres@0.6.2` |
| `FASTAPI_BASE_URL` | `[REDACTED]`, URL aprobada de FastAPI TEST |
| `HTTP_TIMEOUT_SECONDS`, `HTTP_MAX_RETRIES` | `5`, `2` |
| `AGENT_CHECKPOINTS_DB`, `AGENT_STORE_DB` | `/tmp/checkpoints.db`, `/tmp/long_term_store.db` para una ejecución efímera |
| `AGENT_RECURSION_LIMIT` | `8` |
| `HITL_MAX_DURATION_MINUTES`, `GUARDRAIL_EVAL_BYPASS_FORBIDDEN_IN_PROD` | `120`, `true` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_FROM`, `ALERT_RECIPIENT_EMAIL`, `SMTP_USE_TLS` | Solo para un canal SMTP autorizado con destino sintético. Host, puerto y TLS aprobados, identidad y direcciones `[REDACTED]` |

| Variable desde Secret Manager | Uso |
| --- | --- |
| `MCP_POSTGRES_URI` | `[REDACTED]`, conexión de solo lectura a PostgreSQL TEST |
| `GEMINI_API_KEY`, `GROQ_API_KEY` | `[REDACTED]`, credencial del proveedor activo y del respaldo si se habilita |
| `LANGCHAIN_API_KEY` | `[REDACTED]`, obligatoria si se habilitan trazas |
| `FASTAPI_API_KEY` | `[REDACTED]`, según el contrato de autenticación de FastAPI TEST |
| `SMTP_PASSWORD`, `SLACK_ALERT_WEBHOOK_URL` | `[REDACTED]`, solo si se autoriza el canal correspondiente |

Inyectar los secretos como referencias a **versiones numéricas**. Conceder acceso exclusivamente
a los secretos aprobados para la cuenta de servicio del Job. Verificar la conectividad privada
a PostgreSQL y FastAPI, los permisos `SELECT` de `mcp_readonly` sobre datos operativos sin PII
y el acceso de salida requerido por `npx`, el proveedor LLM y LangSmith. La provisión del rol
en el PostgreSQL del sistema hermano sigue `DCR-001`. [Secret Manager para Jobs](https://docs.cloud.google.com/run/docs/configuring/jobs/secrets).

### Memoria e interrupciones entre ejecuciones

Los archivos de `/tmp` y de un volumen efímero se pierden al terminar la tarea. Usarlos para
una corrida de lectura que pueda descartarse. Si aparece `paused_for_human_approval`, tratar
la salida como pendiente y detener la prueba. Para reanudar en otra ejecución se requiere un
checkpoint recuperable por el mismo `thread_id` y el Store asociado. Validar primero en DEV
la restauración de copias de ambos SQLite sobre disco local de la tarea o un volumen compatible
con SQLite WAL y de acceso exclusivo. SQLite WAL requiere que los procesos compartan el mismo
host. Excluir NFS y montajes de objetos como directorio activo para estos archivos.
[Disco efímero de Cloud Run](https://docs.cloud.google.com/run/docs/configuring/jobs/ephemeral-disk) · [SQLite WAL](https://sqlite.org/wal.html).

## 3. Promoción y verificación

1. Pausar el programador de TEST del agente e identificar ejecuciones en curso. Actualizar el
   Job al digest aprobado sin ejecución inmediata, con una tarea, paralelismo uno, tiempo límite
   acordado y reintentos desactivados para la prueba inicial controlada. Verificar en la
   configuración resuelta el digest, las referencias a secretos, la red y el comando efectivo.
2. Ejecutar manualmente una auditoría de lectura de `SYN-064` con un `case_id` propio de
   la promoción y un hilo nuevo. Confirmar salida esperada, consulta MCP de solo lectura,
   respuesta de FastAPI, síntesis sin PII y trazas con `dealer_code`, `case_id`, `mode`,
   `prompt_version`, proveedor y modelo si están habilitadas. Confirmar que cualquier propuesta
   de notificación o escritura queda en `interrupt()` hasta recibir decisión explícita.
   Un código de salida cero acompañado por `paused_for_human_approval` confirma la pausa,
   no el cierre de la auditoría.
3. Registrar los identificadores de la ejecución, la traza sanitizada, las comprobaciones y el
   resultado de aceptación. Reactivar el programador cuando se hayan cerrado las comprobaciones.
   [Configurar Jobs](https://docs.cloud.google.com/run/docs/create-jobs) · [Ejecutar Jobs](https://docs.cloud.google.com/run/docs/execute/jobs).

## 4. Reversa inmediata

Ante un fallo de conectividad, pérdida de memoria, exposición de datos o acción inesperada,
mantener pausado el programador, cancelar la ejecución candidata que siga activa y reaplicar
la configuración exportada del Job con el digest y las versiones de secretos previos. En Cloud Run
Jobs se restaura la especificación anterior con `gcloud run jobs replace` y el manifiesto
respaldado. Para un servicio HTTP que ya tenga revisiones, devolver el 100 % del tráfico a la
revisión estable con `gcloud run services update-traffic --to-revisions REVISION_ESTABLE=100`.
Verificar la configuración, restaurar ambos SQLite si procede y repetir la auditoría de lectura
antes de reactivar el programador. Revisar cualquier efecto externo ya registrado con el
responsable operativo. [Reversa de revisiones de servicios](https://docs.cloud.google.com/run/docs/rollouts-rollbacks-traffic-migration).
