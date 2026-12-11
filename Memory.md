# Memory.md — Relevo compartido y Semáforo Multi-Agente (`mazda-posventa-langgraph`)

## 1. Cabecera Global de Sincronización (mantenida por Orquestador / Integrador)
- **Fecha y objetivo:** 2026-12-10 · ensamblaje FEAT-INT-2 en `feature/feat-int-2-panel-assembly`, desde `main` y `HEAD` inicial `ef76a06` (599 pruebas base).
- **Entrega local:** panel A-lite (`Starlette + SSE`), siete herramientas y prompt `2.1.0`, capas de guardrails independientes, auditoría HITL y `panel-dev` en `127.0.0.1:8765`. Cambios y comandos en `docs/PROJECT_STATUS.md`. Las 14 capturas no rastreadas se preservaron.
- **Verificación DEV:** `.venv/bin/python -m pytest -q` en copia aislada → 607 verdes, 4 excluidas, 0 advertencias. Docker `linux/amd64` → mismo resultado. Resumen offline: 9/9 y 40 casos, `0/20 → 20/20` bloqueos. Higiene `[]` y `/healthz` de Compose OK.

## 2. Tabla Semáforo por Feature (cada agente edita SOLO su propia fila)
> Estados: `[ ]` Pendiente · `[~]` En desarrollo · `[!]` Bloqueado · `[x]` Unit+Functional OK (listo para `FEAT-INT`) · `[✓]` Integrado E2E en la rama indicada por el relevo.

| Feature | Rama Asignada | Estado | Última Evidencia `pytest` / Notas de Contexto |
| :--- | :--- | :---: | :--- |
| **`FEAT-00`..`FEAT-INT`** | *(Ola v1–v2 cerrada en `e45fe70`)* | `[✓]` | `383 passed` (`macOS x86_64` y Docker `linux/amd64`), 9/9 casos E2E, eval 40 casos, higiene `[]` y trazas vivas `c3a197d9` en LangSmith. |
| **`FEAT-07`** | `feature/feat-07-panel-contracts` | `[✓]` | Contratos y configuración v3 integrados. Las cuatro pruebas `live_e2e` quedan excluidas en pytest ordinario. |
| **`FEAT-08`** | `feature/feat-08-guardrail-lab` | `[✓]` | Tres capas comprobadas por separado en `/lab/compare`. El grafo rechaza herramientas reales con cualquier capa apagada. |
| **`FEAT-09`** | `feature/feat-09-dual-notification` | `[✓]` | Aprobación con huella, dos recibos simulados, nota humana sanitizada y persistencia compartida. Rechazo con cero despachos. |
| **`FEAT-10`** | `feature/feat-10-control-panel` | `[✓]` | 31 pruebas previas en verde. Panel `Starlette + SSE`, auditoría y comparador ensamblados. Compose respondió `/healthz`. |
| **`FEAT-INT-2`** | `feature/feat-int-2-panel-assembly` | `[✓]` | Integración local sobre `ef76a06`. 607 pruebas verdes en macOS Intel y Docker, resumen 9/9, higiene `[]`. Lectura MCP y descubrimiento comprobados en `54322`. |

## 3. Siguiente paso concreto
1. Completar la certificación viva opcional cuando FastAPI Posventa esté disponible en `8000` y exista autorización para los destinos de prueba. La corrida viva en modo sandbox obtuvo 1 pase y 3 omisiones: en `8000` otro servicio devuelve 404 para `/health`, y los dos canales de entrega quedaron excluidos. TEST y PROD sin uso.
