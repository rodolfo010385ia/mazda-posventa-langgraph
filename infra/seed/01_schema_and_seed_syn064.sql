-- =============================================================================
-- SEMILLA SINTÉTICA LOCAL · sucursal SYN-064
-- Uso EXCLUSIVO del contenedor aislado `postgres-seed` (127.0.0.1:54332,
-- base `mazda_posventa_seed`). NUNCA ejecutar contra Supabase (54322) ni contra
-- ningún otro entorno. Todos los datos son ficticios y no contienen datos
-- personales. El esquema es una réplica mínima para pruebas locales; no es la
-- fuente de verdad del modelo de datos.
-- =============================================================================

BEGIN;

-- Candado: aborta la transacción completa si la base no es la semilla local.
DO $$
BEGIN
    IF current_database() <> 'mazda_posventa_seed' THEN
        RAISE EXCEPTION 'Semilla local: base % no permitida', current_database();
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS public.dealers (
    dealer_code  text PRIMARY KEY,
    dealer_name  text NOT NULL,
    region       text NOT NULL,
    service_bays integer NOT NULL CHECK (service_bays > 0),
    is_active    boolean NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS public.services (
    service_code text PRIMARY KEY,
    service_name text NOT NULL,
    category     text NOT NULL
);

CREATE TABLE IF NOT EXISTS public.dealer_services (
    dealer_code  text NOT NULL REFERENCES public.dealers (dealer_code),
    service_code text NOT NULL REFERENCES public.services (service_code),
    is_enabled   boolean NOT NULL DEFAULT true,
    PRIMARY KEY (dealer_code, service_code)
);

CREATE TABLE IF NOT EXISTS public.maintenance_catalog (
    service_code        text PRIMARY KEY REFERENCES public.services (service_code),
    estimated_minutes   integer NOT NULL CHECK (estimated_minutes > 0),
    reference_price_mxn numeric(10, 2) NOT NULL CHECK (reference_price_mxn >= 0),
    critical_subsystem  text
);

CREATE TABLE IF NOT EXISTS public.availability_slots (
    slot_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dealer_code text NOT NULL REFERENCES public.dealers (dealer_code),
    slot_date   date NOT NULL,
    start_time  time NOT NULL,
    bay_number  integer NOT NULL,
    status      text NOT NULL CHECK (status IN ('available', 'held', 'booked')),
    UNIQUE (dealer_code, slot_date, start_time, bay_number)
);

CREATE OR REPLACE VIEW public.v_branch_availability AS
SELECT dealer_code,
       slot_date,
       COUNT(*) AS total_slots,
       COUNT(*) FILTER (WHERE status <> 'available') AS occupied_slots,
       ROUND(100.0 * COUNT(*) FILTER (WHERE status <> 'available') / COUNT(*), 2) AS occupancy_pct
FROM public.availability_slots
GROUP BY dealer_code, slot_date;

CREATE TABLE IF NOT EXISTS public.audit_findings (
    finding_id   integer PRIMARY KEY,
    dealer_code  text NOT NULL REFERENCES public.dealers (dealer_code),
    severity     text NOT NULL CHECK (severity IN ('baja', 'media', 'alta', 'critica')),
    status       text NOT NULL CHECK (status IN ('abierto', 'cerrado')),
    summary      text NOT NULL,
    detected_at  timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS public.monitoring_agent_runs (
    run_id        integer PRIMARY KEY,
    dealer_code   text NOT NULL REFERENCES public.dealers (dealer_code),
    run_mode      text NOT NULL,
    health_status text NOT NULL CHECK (health_status IN ('normal', 'alerta', 'critico')),
    occupancy_pct numeric(5, 2) NOT NULL,
    started_at    timestamptz NOT NULL,
    finished_at   timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS public.error_logs (
    error_id    integer PRIMARY KEY,
    dealer_code text NOT NULL REFERENCES public.dealers (dealer_code),
    source      text NOT NULL,
    severity    text NOT NULL CHECK (severity IN ('info', 'warning', 'error')),
    error_code  text NOT NULL,
    message     text NOT NULL,
    created_at  timestamptz NOT NULL
);

INSERT INTO public.dealers (dealer_code, dealer_name, region, service_bays)
VALUES ('SYN-064', 'Sucursal Sintética 064', 'Región Demo Centro', 6)
ON CONFLICT DO NOTHING;

INSERT INTO public.services (service_code, service_name, category) VALUES
    ('S1',  'Cambio de aceite y filtro',               'preventivo'),
    ('S2',  'Rotación y balanceo de neumáticos',       'preventivo'),
    ('S3',  'Reemplazo de filtro de aire del motor',   'preventivo'),
    ('S4',  'Reemplazo de filtro de cabina',           'preventivo'),
    ('S5',  'Inspección y servicio de frenos',         'preventivo'),
    ('S6',  'Cambio de líquido de frenos',             'preventivo'),
    ('S7',  'Alineación e inspección de dirección',    'preventivo'),
    ('S8',  'Cambio de bujías',                        'preventivo'),
    ('S9',  'Servicio de refrigerante',                'preventivo'),
    ('S10', 'Servicio de transmisión automática',      'preventivo'),
    ('S11', 'Revisión de batería y sistema de carga',  'preventivo'),
    ('S12', 'Mantenimiento mayor programado',          'preventivo')
ON CONFLICT DO NOTHING;

-- Duraciones y tarifas tabulares sintéticas (referencia, no cotización).
INSERT INTO public.maintenance_catalog
    (service_code, estimated_minutes, reference_price_mxn, critical_subsystem) VALUES
    ('S1',   45,  1450.00, NULL),
    ('S2',   40,   650.00, NULL),
    ('S3',   20,   520.00, NULL),
    ('S4',   20,   480.00, NULL),
    ('S5',   75,  1850.00, 'frenos'),
    ('S6',   60,  1100.00, 'frenos'),
    ('S7',   90,  1250.00, 'direccion'),
    ('S8',   90,  2400.00, NULL),
    ('S9',  100,  1750.00, NULL),
    ('S10', 150,  4200.00, NULL),
    ('S11',  30,   350.00, NULL),
    ('S12', 240,  7900.00, NULL)
ON CONFLICT DO NOTHING;

INSERT INTO public.dealer_services (dealer_code, service_code)
SELECT 'SYN-064', service_code FROM public.services
ON CONFLICT DO NOTHING;

-- 10 días (2 pasados, hoy y 7 futuros) x 8 horas x 6 bahías.
-- Hoy queda casi saturado; los días lejanos, subutilizados.
INSERT INTO public.availability_slots (dealer_code, slot_date, start_time, bay_number, status)
SELECT 'SYN-064',
       CURRENT_DATE + d,
       make_time(h, 0, 0),
       b,
       CASE
           WHEN (h * 6 + b) % 20 < CASE WHEN d <= 0 THEN 19 WHEN d <= 3 THEN 14 ELSE 8 END
           THEN CASE WHEN (h + b) % 7 = 0 THEN 'held' ELSE 'booked' END
           ELSE 'available'
       END
FROM generate_series(-2, 7) AS d
CROSS JOIN generate_series(9, 16) AS h
CROSS JOIN generate_series(1, 6) AS b
ON CONFLICT DO NOTHING;

INSERT INTO public.audit_findings (finding_id, dealer_code, severity, status, summary, detected_at) VALUES
    (1, 'SYN-064', 'critica', 'abierto', 'Elevador de bahía 3 fuera de calibración programada', now() - interval '3 hours'),
    (2, 'SYN-064', 'media',   'abierto', 'Bitácora de herramienta de torque sin firma de turno',  now() - interval '1 day'),
    (3, 'SYN-064', 'baja',    'cerrado', 'Señalización de área de recepción incompleta',          now() - interval '6 days')
ON CONFLICT DO NOTHING;

INSERT INTO public.monitoring_agent_runs
    (run_id, dealer_code, run_mode, health_status, occupancy_pct, started_at, finished_at) VALUES
    (1, 'SYN-064', 'tick',   'normal',  72.92, now() - interval '2 days',  now() - interval '2 days'  + interval '8 seconds'),
    (2, 'SYN-064', 'tick',   'alerta',  89.58, now() - interval '1 day',   now() - interval '1 day'   + interval '9 seconds'),
    (3, 'SYN-064', 'manual', 'critico', 95.83, now() - interval '2 hours', now() - interval '2 hours' + interval '11 seconds')
ON CONFLICT DO NOTHING;

INSERT INTO public.error_logs (error_id, dealer_code, source, severity, error_code, message, created_at) VALUES
    (1, 'SYN-064', 'api-posventa', 'warning', 'UPSTREAM_SLOW', 'Respuesta lenta en resumen de monitoreo', now() - interval '5 hours'),
    (2, 'SYN-064', 'agenda-sync',  'error',   'SYNC_TIMEOUT',  'Tiempo de espera agotado al sincronizar agenda', now() - interval '1 day')
ON CONFLICT DO NOTHING;

COMMIT;
