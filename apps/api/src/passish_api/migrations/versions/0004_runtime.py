"""Runtime engine pins, engine instance mappings and outbox consumption (#45)."""

from alembic import op

revision = "0004_runtime"
down_revision = "0003_admission"
branch_labels = None
depends_on = None

DOCUMENT = "jsonb_typeof({0}) = 'object' AND octet_length({0}::text) <= 16384"
ENGINE = "engine ~ '^[a-z][a-z0-9-]{0,62}$'"
STATUSES = "'pending','running','suspended','completed','failed','terminated'"


def upgrade() -> None:
    op.execute(f"""
        -- A mission keeps the engine of its first dispatch; changing the default engine
        -- never switches work in flight.
        CREATE TABLE runtime_mission_engines (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            mission_id uuid NOT NULL,
            engine text NOT NULL CHECK ({ENGINE}),
            pinned_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (organization_id, product_id, mission_id),
            UNIQUE (organization_id, product_id, mission_id, engine),
            FOREIGN KEY (organization_id, product_id, mission_id)
                REFERENCES missions(organization_id, product_id, mission_id)
        );
        -- One engine instance per scoped assignment generation; an instance ID is never
        -- mapped twice.
        CREATE TABLE runtime_dispatches (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            assignment_id uuid NOT NULL,
            generation integer NOT NULL CHECK (generation >= 1),
            mission_id uuid NOT NULL,
            engine text NOT NULL CHECK ({ENGINE}),
            instance_id text NOT NULL UNIQUE CHECK (char_length(instance_id) BETWEEN 1 AND 200),
            attempt jsonb NOT NULL CHECK ({DOCUMENT.format("attempt")}
                AND attempt->>'instance_id' = instance_id
                AND attempt->>'engine' = engine
                AND attempt->>'assignment_id' = assignment_id::text
                AND attempt->>'mission_id' = mission_id::text
                AND attempt->>'organization_id' = organization_id::text
                AND attempt->>'product_id' = product_id::text
                AND (attempt->>'generation')::integer = generation),
            state text NOT NULL DEFAULT 'intended'
                CHECK (state IN ('intended', 'started', 'settled')),
            stop_sent boolean NOT NULL DEFAULT false,
            engine_status text CHECK (engine_status IN ({STATUSES})),
            callback text CHECK (char_length(callback) BETWEEN 1 AND 100),
            observed_at timestamptz,
            send_until timestamptz,
            send_token uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (organization_id, product_id, assignment_id, generation),
            FOREIGN KEY (organization_id, product_id, assignment_id)
                REFERENCES work_assignments(organization_id, product_id, assignment_id),
            FOREIGN KEY (organization_id, product_id, mission_id, engine)
                REFERENCES runtime_mission_engines(organization_id, product_id, mission_id, engine),
            CHECK ((state = 'settled') = (callback IS NOT NULL))
        );
        CREATE INDEX runtime_dispatches_open ON runtime_dispatches
            (observed_at NULLS FIRST, created_at) WHERE state <> 'settled';

        CREATE FUNCTION runtime_dispatch_forward() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.state = 'settled' AND (NEW.state, NEW.stop_sent, NEW.engine_status,
                    NEW.callback) IS DISTINCT FROM (OLD.state, OLD.stop_sent,
                    OLD.engine_status, OLD.callback) THEN
                RAISE EXCEPTION 'a settled dispatch is immutable'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF (OLD.state = 'started' AND NEW.state = 'intended')
                    OR (OLD.stop_sent AND NOT NEW.stop_sent) THEN
                RAISE EXCEPTION 'dispatch state only moves forward'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER runtime_dispatches_forward BEFORE UPDATE ON runtime_dispatches
            FOR EACH ROW EXECUTE FUNCTION runtime_dispatch_forward();

        -- At most one submission per scoped operation key, recorded before the target is
        -- contacted; reconciliation (#46) owns any later authorized retry.
        CREATE TABLE runtime_submission_intents (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            operation_key text NOT NULL CHECK (char_length(operation_key) BETWEEN 1 AND 300),
            assignment_id uuid NOT NULL,
            generation integer NOT NULL CHECK (generation >= 1),
            instance_id text NOT NULL REFERENCES runtime_dispatches(instance_id),
            recorded_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (organization_id, product_id, operation_key),
            FOREIGN KEY (organization_id, product_id, assignment_id)
                REFERENCES work_assignments(organization_id, product_id, assignment_id)
        );

        -- Consumption is recorded per consumer and outbox position, so a missing earlier
        -- position that commits late is still consumed.
        CREATE TABLE mission_outbox_acks (
            consumer text NOT NULL CHECK (consumer ~ '^[a-z][a-z0-9-]{{0,62}}$'),
            position bigint NOT NULL REFERENCES mission_outbox(position),
            outcome text NOT NULL CHECK (char_length(outcome) BETWEEN 1 AND 100),
            acknowledged_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (consumer, position)
        );
    """)


def downgrade() -> None:
    raise RuntimeError(
        "Destructive downgrade disabled; restore a reviewed backup or reset disposable DB"
    )
