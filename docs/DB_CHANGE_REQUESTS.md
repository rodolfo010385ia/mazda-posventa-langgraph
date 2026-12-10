# Solicitudes de cambios de base de datos (`DB_CHANGE_REQUESTS`)

> El repositorio `mazda-posventa-agent` (`supabase/migrations/`) es el **único propietario** del esquema SQL. Ningún script DDL (`CREATE`, `ALTER`, `DROP`) debe ejecutarse desde `mazda-posventa-langgraph`. Toda necesidad nueva se registra aquí primero y se implementa en rama `feature/...` dentro de `mazda-posventa-agent` (primero en `DEV`).

---

## `DCR-001` — Rol PostgreSQL de privilegios mínimos solo `SELECT` para MCP

- **Estado:** Pendiente (bloqueante previo a conectar `@modelcontextprotocol/server-postgres` contra Supabase `DEV` real).
- **Fecha:** 2026-12-09.
- **Motivo:** Las migraciones vigentes hasta `033` en `mazda-posventa-agent` no definen un rol dedicado solo lectura para clientes MCP (`anon` está bloqueado por RLS y `authenticated` depende de JWT de asesor).
- **Cambio solicitado en `mazda-posventa-agent` (migración en `DEV`):**
  1. Crear rol `mcp_readonly` (con `NOINHERIT`, `NOCREATEDB`, `NOCREATEROLE`, contraseña privada cargada solo en `.env` local de `DEV`).
  2. Conceder `USAGE` sobre `schema public` y **`SELECT` exclusivamente** sobre tablas/vistas operativas no-PII requeridas por el agente ambiental:
     - `public.dealers` (catálogo de sucursales, ej. `SYN-064`)
     - `public.services`, `public.dealer_services`, `public.maintenance_catalog`
     - `public.v_branch_availability` / `public.availability_slots`
     - `public.audit_findings`, `public.monitoring_agent_runs`, `public.error_logs` (solo columnas sanitizadas/agregadas)
     - Vista agregada o consulta segura sin PII (nombre, correo, teléfono, VIN completo) sobre conteos/estados de `public.service_requests` y `public.slot_holds`.
  3. Revocar expresamente acceso a `public.customers`, `public.vehicles`, `public.customer_email_confirmations` y `auth.*`, garantizando que RLS o vistas seguras impidan exfiltrar PII desde el servidor MCP.
- **Ambiente objetivo inicial:** Exclusivamente **`DEV` local** (`127.0.0.1:54322`). No promover a `TEST` sin autorización explícita del usuario.
