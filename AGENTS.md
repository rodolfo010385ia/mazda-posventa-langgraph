# Instrucciones para agentes y colaboradores (`mazda-posventa-langgraph`)

## Propósito y fuente de verdad
Este repositorio implementa en código Python (**LangGraph + MCP + LangSmith**) el **Agente Ambiental de Supervisión Operativa y Escalamiento Posventa**, complemento del ecosistema académico [mazda-posventa-agent](https://github.com/rodolfo010385ia/mazda-posventa-agent).
- Uso exclusivamente académico y con **datos sintéticos**. No representa una integración oficial ni debe conectarse a sistemas productivos de Mazda.
- Antes de proponer cambios o escribir código en cada sesión:
  1. Lee este archivo (`AGENTS.md`) completo.
  2. Lee `Memory.md` para recuperar el relevo vigente y el semáforo global por feature.
  3. Lee `features.md` y `todo.md` para verificar contratos congelados, estado del tablero y archivos permitidos de tu feature.
  4. Consulta `docs/PROJECT_STATUS.md`, `docs/ROADMAP.md`, `docs/DECISIONES_TECNICAS.md` y `docs/DB_CHANGE_REQUESTS.md`.
  5. Revisa el código y archivos existentes antes de crear o reemplazar algo.
- Si una instrucción en conversación contradice el estado documentado en el repositorio, señala la diferencia y pide validación antes de actuar.

## Memoria compartida y relevos entre agentes
- `Memory.md` es el relevo rápido compartido entre sesiones y agentes (máximo absoluto **100 líneas**). Nunca incluyas secretos, credenciales, API keys, correos reales ni datos personales.
- Al terminar cada incremento relevante o cambio de turno, actualiza `Memory.md` y `docs/PROJECT_STATUS.md` registrando:
  - Fecha, objetivo, rama y `HEAD` vigente.
  - Archivos modificados y trabajo local preservado.
  - Qué se implementó y qué se comprobó **con comandos y resultados reales**.
  - Qué no se ejecutó, estado de `DEV` y `TEST`, bloqueos y siguiente paso concreto.
- Distingue siempre entre **planeado**, **implementado**, **comprobado**, **simulado**, **pendiente** y **bloqueado**. No declares probado lo que no tenga evidencia ejecutada tras tu último cambio.
- Actualiza `docs/ROADMAP.md` únicamente con evidencia suficiente y registra toda decisión arquitectónica nueva o modificada en `docs/DECISIONES_TECNICAS.md`.

## Separación estricta operativo vs. académico
- Todo el código productivo en `src/agent/` (especialmente `src/agent/prompts/`) debe permanecer **libre de referencias académicas** ("Rúbrica", "Unidad 4", "INFOTEC", "evaluación") para no degradar la precisión del modelo ni contaminar las trazas de LangSmith.
- Toda documentación académica, matrices de cumplimiento y borradores de reporte residen exclusivamente en `docs/academic/`.
- Las capturas de evidencia numeradas residen en `evidence/` (`setup/`, `langgraph/`, `langsmith/`, `guardrails/`), verificando que no aparezcan llaves, tokens ni PII.

## Entorno de desarrollo (macOS Intel `x86_64`)
- Sistema del usuario: **macOS con procesador Intel (`x86_64`)**. No asumas Apple Silicon / `ARM64`.
- Verifica compatibilidad `x86_64` / `linux/amd64` en dependencias Python e imágenes Docker antes de recomendar o fijar paquetes.
- **Versión de Python obligatoria:** usar **Python `3.11` o `3.12`** (en `.venv` e imagen `python:3.12-slim`), **no `Python 3.15`**, para evitar fallos de compilación o falta de *wheels* en `pydantic-core`, `langgraph-checkpoint-sqlite` o `grpcio`.
- Fijar todas las versiones en `requirements.txt` (`==`, sin rangos abiertos) y validar la instalación limpia desde cero siguiendo `README.md`.

## Arquitectura acordada y frontera con `mazda-posventa-agent`
- **Orquestación:** Python modular (`.py`, prohibido `.ipynb`) + `langgraph` (`StateGraph`, estado mínimo en `TypedDict`, `SqliteSaver`, `BaseStore`, aristas condicionales, `interrupt()` humano y `recursion_limit=8`).
- **LLM (capa gratuita):** `langchain-google-genai` (`temperature=0`, llave en `.env`) encapsulado en fábrica limpia (`src/agent/config/llm.py`) intercambiable con `langchain-groq`.
- **Observabilidad:** `langsmith` (`LANGCHAIN_TRACING_V2=true`) con metadatos (`dealer_code`, `case_id`, `mode`) y etiquetas (`normal`, `limite`, `error`).
- **Único dueño del esquema SQL (Single Source of Truth):** el repositorio hermano `mazda-posventa-agent` (`supabase/migrations/`) es el **único propietario** del esquema DDL en Supabase.
  - En `mazda-posventa-langgraph` está **estrictamente prohibido** definir o ejecutar `CREATE`, `ALTER`, `DROP`, `INSERT`, `UPDATE` o `DELETE` directos contra Supabase/PostgreSQL.
  - Si falta una vista, columna o rol, documéntalo en `docs/DB_CHANGE_REQUESTS.md` para aplicarlo primero mediante migración en `mazda-posventa-agent` (en rama `feature/...` y en `DEV`).
- **Frontera de datos:**
  - *Lecturas operativas:* vía protocolo **MCP** (`@modelcontextprotocol/server-postgres` conectado con rol de privilegios mínimos solo `SELECT`) y endpoints `GET` de FastAPI `DEV`.
  - *Escrituras / notificaciones externas:* nunca mediante SQL generado por el LLM; únicamente vía endpoints REST validados de FastAPI o envío SMTP/Slack **previa pausa `interrupt()` y aprobación humana explícita**.
  - *Memoria del agente:* `SqliteSaver` (`data/checkpoints.db`) y `Store` (`data/long_term_store.db`) residen en SQLite local, excluidos de Git en `.gitignore`.

## Límites funcionales y de seguridad
- El agente **no** emite diagnósticos mecánicos definitivos ni cotizaciones vinculantes de reparaciones correctivas.
- El agente **no** confirma, modifica ni cancela citas de clientes por cuenta propia.
- Ninguna acción externa no segura (enviar correo, publicar alerta en Slack o disparar mutaciones) se ejecuta sin **`interrupt()` y aprobación humana explícita**.
- Los controles de seguridad (filtro anti-inyección, enmascaramiento de PII, *allowlist* de herramientas, bloqueo de SQL no-`SELECT`, validación Pydantic y límites de recursión) **deben vivir en código** (`guardrails/`), nunca solo en el *prompt*.
- Enmascarar PII (VIN de 17 caracteres, placas, teléfonos, correos) antes de enviar al modelo o registrar en LangSmith.
- Nunca subir `.env`, secretos, tokens, API keys ni archivos `.db` a Git.

## Política obligatoria `DEV` primero, promoción después
- Toda funcionalidad, prueba con MCP, consulta a FastAPI, contenedor Docker y evaluación en LangSmith se ejecuta primero en **`DEV` local** (`127.0.0.1:54322` / `127.0.0.1:8000` o Postgres semilla local para portabilidad del `README.md`).
- **Prohibido** apuntar conexiones, desplegar contenedores, publicar o ejecutar pruebas contra **`TEST` o `PROD`** de `mazda-posventa-agent` sin autorización explícita del usuario para esa promoción concreta.
- Antes de cualquier promoción a `TEST`, presentar SHA exacto, diff, evidencia de pruebas en `DEV`, variables requeridas, impacto y plan de reversa. Un `push` en GitHub no equivale a autorización de despliegue.

## Flujo de Trabajo Multi-Desarrollador y Protocolo de Integración
- **Lectura obligatoria previa:** antes de tocar cualquier línea de código, todo agente o desarrollador debe leer `Memory.md`, `features.md` y `todo.md` para confirmar su alcance exacto y el estado de dependencias (`FEAT-00`).
- **Propiedad exclusiva de archivos (*Zero-Conflict Ownership*):** cada agente debe trabajar **únicamente** dentro de los archivos exclusivos asignados a su `FEAT-XX` en `features.md`.
  - Está **estrictamente prohibido** para cualquier desarrollador de `FEAT-00` a `FEAT-06` modificar `src/agent/graph/nodes.py`, `src/agent/graph/workflow.py`, `main.py`, `docs/architecture.mmd` o `infra/docker-compose.dev.yml` (archivos exclusivos del **Orquestador/Integrador `FEAT-INT`**), así como archivos pertenecientes a otro feature.
- **Contratos Primero (*Contract-First*):** tras congelar `FEAT-00`, `src/agent/graph/state.py` y `src/agent/tools/schemas.py` son contratos inmutables para la ola paralela (`FEAT-01`..`FEAT-06`). Si un desarrollador detecta que falta un campo, debe marcar `[!]` en su sección de `todo.md` y solicitar el ajuste al Arquitecto/Integrador en lugar de editar contratos ajenos.
- **Aduana de Calidad (*Quality Gate* obligatorio):** ningún feature puede marcarse como listo para integración (`[x]` en `todo.md`) ni entregarse a `FEAT-INT` sin haber creado y ejecutado en verde con `.venv/bin/python -m pytest`:
  1. Pruebas unitarias aisladas en `tests/unit/test_featXX_<tema>.py`.
  2. Pruebas funcionales del módulo en `tests/functional/test_featXX_<tema>.py`.
  3. Evidencia real del comando `pytest` y su resultado documentada en el bloque correspondiente de `todo.md`.
- **Sincronización de contexto en `Memory.md` sin colisiones:** `Memory.md` (`<= 100` líneas) incluye una cabecera global mantenida por `FEAT-INT` y una **Tabla Semáforo con 1 fila fija por Feature**. Cada agente de feature actualiza **únicamente su propia sección** en `todo.md` y **su propia fila** en `Memory.md`, evitando conflictos de `git merge` entre ramas paralelas.

## Flujo Git y idioma obligatorio
- `main` es la rama estable; prohibido trabajar o hacer commits directos a `main`.
- Cada tarea se desarrolla en rama dedicada creada desde `main` actualizado (`feature/<tema>`, `fix/<tema>`, `docs/<tema>`, `test/<tema>`, `infra/<tema>`) e integra vía Pull Request revisado.
- Commits breves, descriptivos y en **español** (`docs:`, `feat:`, `fix:`, `test:`, `infra:`, `chore:`).
- El idioma oficial de comunicación, documentación, comentarios y reportes es el **español** (conservando nombres técnicos en inglés propios de Python, LangGraph, MCP, APIs y comandos).
