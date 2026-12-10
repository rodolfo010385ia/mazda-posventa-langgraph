-- =============================================================================
-- ROL DE SOLO LECTURA PARA MCP · SEMILLA SINTÉTICA LOCAL
-- Uso EXCLUSIVO del contenedor aislado `postgres-seed` (127.0.0.1:54332,
-- base `mazda_posventa_seed`). NUNCA ejecutar contra Supabase (54322) ni contra
-- ningún otro entorno. La contraseña 'local_dev_only' solo vale para pruebas
-- locales. Requiere haber ejecutado antes 01_schema_and_seed_syn064.sql.
-- =============================================================================

BEGIN;

DO $$
BEGIN
    IF current_database() <> 'mazda_posventa_seed' THEN
        RAISE EXCEPTION 'Semilla local: base % no permitida', current_database();
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mcp_readonly') THEN
        CREATE ROLE mcp_readonly
            LOGIN PASSWORD 'local_dev_only'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END
$$;

-- Defensa adicional: las sesiones del rol inician en modo de solo lectura.
ALTER ROLE mcp_readonly SET default_transaction_read_only = on;

REVOKE TEMPORARY ON DATABASE mazda_posventa_seed FROM PUBLIC;
GRANT CONNECT ON DATABASE mazda_posventa_seed TO mcp_readonly;
GRANT USAGE ON SCHEMA public TO mcp_readonly;
REVOKE CREATE ON SCHEMA public FROM mcp_readonly;

GRANT SELECT ON
    public.dealers,
    public.services,
    public.dealer_services,
    public.maintenance_catalog,
    public.availability_slots,
    public.v_branch_availability,
    public.audit_findings,
    public.monitoring_agent_runs,
    public.error_logs
TO mcp_readonly;

ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO mcp_readonly;

COMMIT;
