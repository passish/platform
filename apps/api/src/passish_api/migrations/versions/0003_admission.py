"""Admission decisions, policies, readiness, workers, budgets, reservations and assignments."""

from alembic import op

revision = "0003_admission"
down_revision = "0002_missions"
branch_labels = None
depends_on = None

DOCUMENT = "jsonb_typeof({0}) = 'object' AND octet_length({0}::text) <= 262144"
KINDS = (
    "'worker_slots','browser_slots','cpu_millis','memory_mb','elapsed_seconds','tokens',"
    "'spend_micros','storage_mb','external_calls'"
)
TEXT = "char_length({0}) BETWEEN 1 AND 200"


def upgrade() -> None:
    op.execute(f"""
        ALTER TABLE environments
            ADD CONSTRAINT environments_scope UNIQUE (organization_id, product_id, id);
        CREATE INDEX missions_pending_work ON missions
            (organization_id, product_id, (document->>'work_fingerprint'))
            WHERE state IN ('created', 'planning', 'awaiting_approval', 'queued');

        CREATE TABLE mission_policies (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            policy_id text NOT NULL CHECK ({TEXT.format("policy_id")}),
            document jsonb NOT NULL CHECK ({DOCUMENT.format("document")}
                AND document->>'policy_id' = policy_id),
            revision integer GENERATED ALWAYS AS ((document->>'revision')::integer) STORED
                NOT NULL CHECK (revision >= 1),
            status text GENERATED ALWAYS AS (document->>'status') STORED NOT NULL
                CHECK (status IN ('disabled', 'enabled', 'suspended', 'revoked')),
            PRIMARY KEY (organization_id, product_id, policy_id),
            FOREIGN KEY (organization_id, product_id) REFERENCES products(organization_id, id)
        );
        CREATE TABLE mission_admissions (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            mission_id uuid NOT NULL,
            work jsonb NOT NULL CHECK ({DOCUMENT.format("work")}),
            work_fingerprint text NOT NULL CHECK (work_fingerprint ~ '^[0-9a-f]{{64}}$'),
            policy_id text,
            policy_revision integer CHECK (policy_revision >= 1),
            admitted_at timestamptz NOT NULL,
            PRIMARY KEY (organization_id, product_id, mission_id),
            FOREIGN KEY (organization_id, product_id, mission_id)
                REFERENCES missions(organization_id, product_id, mission_id),
            FOREIGN KEY (organization_id, product_id, policy_id)
                REFERENCES mission_policies(organization_id, product_id, policy_id),
            CHECK ((policy_id IS NULL) = (policy_revision IS NULL))
        );
        CREATE INDEX mission_admissions_policy ON mission_admissions
            (organization_id, product_id, policy_id, admitted_at) WHERE policy_id IS NOT NULL;
        CREATE TABLE admission_decisions (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            origin_key text NOT NULL CHECK (char_length(origin_key) BETWEEN 1 AND 700),
            fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{{64}}$'),
            outcome text GENERATED ALWAYS AS (response->>'outcome') STORED NOT NULL
                CHECK (outcome IN ('created', 'coalesced', 'proposed', 'deferred',
                                   'suppressed', 'rejected')),
            mission_id uuid,
            response jsonb NOT NULL CHECK ({DOCUMENT.format("response")}),
            recorded_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (organization_id, product_id, origin_key),
            FOREIGN KEY (organization_id, product_id) REFERENCES products(organization_id, id),
            FOREIGN KEY (organization_id, product_id, mission_id)
                REFERENCES missions(organization_id, product_id, mission_id),
            CHECK ((mission_id IS NOT NULL) = (outcome IN ('created', 'coalesced')))
        );
        CREATE TABLE environment_readiness (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            environment_id uuid NOT NULL,
            target_revision text NOT NULL CHECK ({TEXT.format("target_revision")}),
            fingerprint text NOT NULL CHECK ({TEXT.format("fingerprint")}),
            ready boolean NOT NULL,
            valid_until timestamptz NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (organization_id, product_id, environment_id),
            FOREIGN KEY (organization_id, product_id, environment_id)
                REFERENCES environments(organization_id, product_id, id)
        );
        CREATE TABLE admission_workers (
            organization_id uuid NOT NULL REFERENCES organizations(id),
            worker_id text NOT NULL CHECK ({TEXT.format("worker_id")}),
            products uuid[] NOT NULL CHECK (cardinality(products) BETWEEN 1 AND 64),
            capabilities text[] NOT NULL CHECK (cardinality(capabilities) <= 32),
            enabled boolean NOT NULL,
            PRIMARY KEY (organization_id, worker_id)
        );
        -- Where a worker's truncated scan of one candidate group continues; a hint only.
        CREATE TABLE scheduler_cursors (
            organization_id uuid NOT NULL,
            worker_id text NOT NULL,
            product_id uuid NOT NULL,
            kind text NOT NULL CHECK (kind IN ('regression', 'exploration', 'cleanup')),
            priority text NOT NULL CHECK (priority IN ('urgent', 'standard', 'background')),
            after_enqueued_at timestamptz,
            after_assignment_id uuid,
            CHECK ((after_enqueued_at IS NULL) = (after_assignment_id IS NULL)),
            PRIMARY KEY (organization_id, worker_id, product_id, kind, priority),
            FOREIGN KEY (organization_id, worker_id)
                REFERENCES admission_workers(organization_id, worker_id),
            FOREIGN KEY (organization_id, product_id) REFERENCES products(organization_id, id)
        );
        CREATE TABLE budget_accounts (
            organization_id uuid NOT NULL REFERENCES organizations(id),
            level text NOT NULL CHECK (level IN ('organization', 'product', 'mission')),
            scope_id uuid NOT NULL,
            kind text NOT NULL CHECK (kind IN ({KINDS})),
            product_id uuid,
            mission_id uuid GENERATED ALWAYS AS
                (CASE WHEN level = 'mission' THEN scope_id END) STORED,
            capacity bigint NOT NULL CHECK (capacity >= 0),
            cleanup_reserve bigint NOT NULL CHECK (cleanup_reserve BETWEEN 0 AND capacity),
            reserved bigint NOT NULL CHECK (reserved >= 0),
            consumed bigint NOT NULL CHECK (consumed >= 0),
            overrun bigint NOT NULL CHECK (overrun >= 0),
            PRIMARY KEY (organization_id, level, scope_id, kind),
            FOREIGN KEY (organization_id, product_id) REFERENCES products(organization_id, id),
            FOREIGN KEY (organization_id, product_id, mission_id)
                REFERENCES missions(organization_id, product_id, mission_id),
            -- Concurrent reservations can never overspend, whatever the application does.
            CONSTRAINT budget_not_overspent CHECK (reserved + consumed <= capacity),
            CHECK (CASE level
                WHEN 'organization' THEN product_id IS NULL AND scope_id = organization_id
                WHEN 'product' THEN scope_id = product_id
                ELSE product_id IS NOT NULL END)
        );
        CREATE TABLE work_assignments (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            assignment_id uuid NOT NULL,
            mission_id uuid NOT NULL,
            plan_revision integer NOT NULL,
            task_id text NOT NULL,
            document jsonb NOT NULL CHECK ({DOCUMENT.format("document")}
                AND document->>'assignment_id' = assignment_id::text
                AND document->>'mission_id' = mission_id::text
                AND document->>'task_id' = task_id
                AND (document->>'plan_revision')::integer = plan_revision),
            status text GENERATED ALWAYS AS (document->>'status') STORED NOT NULL
                CHECK (status IN ('eligible', 'claimed', 'completed', 'failed', 'cancelled',
                                  'uncertain')),
            generation integer GENERATED ALWAYS AS ((document->>'generation')::integer) STORED
                NOT NULL CHECK (generation >= 0),
            delivery text GENERATED ALWAYS AS (document->>'delivery') STORED NOT NULL
                CHECK (delivery IN ('none', 'pending', 'sending', 'delivered', 'unknown')),
            enqueued_at timestamptz NOT NULL,
            lease_expires_at timestamptz,
            PRIMARY KEY (organization_id, product_id, assignment_id),
            UNIQUE (organization_id, product_id, mission_id, plan_revision, task_id),
            FOREIGN KEY (organization_id, product_id, mission_id, plan_revision)
                REFERENCES mission_plans(organization_id, product_id, mission_id, plan_revision),
            CHECK ((status = 'claimed') = (lease_expires_at IS NOT NULL))
        );
        -- Scheduler pages: one keyset per product, kind and priority class.
        CREATE INDEX work_assignments_eligible ON work_assignments
            (organization_id, product_id, (document->>'kind'), (document->>'priority'),
             enqueued_at, assignment_id) WHERE status = 'eligible';
        CREATE INDEX work_assignments_leases ON work_assignments (lease_expires_at)
            WHERE status = 'claimed';
        CREATE INDEX work_assignments_delivery ON work_assignments (organization_id)
            WHERE status = 'claimed' AND delivery IN ('pending', 'unknown');
        CREATE TABLE assignment_claims (
            position bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            assignment_id uuid NOT NULL,
            generation integer NOT NULL CHECK (generation >= 1),
            kind text NOT NULL CHECK (kind IN ('regression', 'exploration', 'cleanup')),
            worker_id text NOT NULL CHECK ({TEXT.format("worker_id")}),
            claimed_at timestamptz NOT NULL DEFAULT now(),
            -- One allocation per generation, even if two claims raced past the application.
            UNIQUE (organization_id, product_id, assignment_id, generation),
            FOREIGN KEY (organization_id, product_id, assignment_id)
                REFERENCES work_assignments(organization_id, product_id, assignment_id)
        );
        CREATE INDEX assignment_claims_recent ON assignment_claims (organization_id, position);
        CREATE TABLE reservations (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            reservation_id uuid NOT NULL,
            mission_id uuid NOT NULL,
            assignment_id uuid,
            document jsonb NOT NULL CHECK ({DOCUMENT.format("document")}),
            status text GENERATED ALWAYS AS (document->>'status') STORED NOT NULL
                CHECK (status IN ('active', 'released')),
            purpose text GENERATED ALWAYS AS (document->>'purpose') STORED NOT NULL
                CHECK (purpose IN ('work', 'cleanup')),
            expires_at timestamptz NOT NULL,
            PRIMARY KEY (organization_id, product_id, reservation_id),
            FOREIGN KEY (organization_id, product_id, mission_id)
                REFERENCES missions(organization_id, product_id, mission_id),
            FOREIGN KEY (organization_id, product_id, assignment_id)
                REFERENCES work_assignments(organization_id, product_id, assignment_id),
            CHECK ((purpose = 'work') = (assignment_id IS NOT NULL))
        );
        -- Reserve once per logical allocation.
        CREATE UNIQUE INDEX reservations_one_active ON reservations
            (organization_id, product_id, assignment_id) WHERE status = 'active';
        CREATE INDEX reservations_expiry ON reservations (expires_at) WHERE status = 'active';
        CREATE TABLE usage_events (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            usage_event_id text NOT NULL CHECK ({TEXT.format("usage_event_id")}),
            reservation_id uuid NOT NULL,
            amount jsonb NOT NULL CHECK ({DOCUMENT.format("amount")}),
            recorded_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (organization_id, product_id, usage_event_id),
            FOREIGN KEY (organization_id, product_id, reservation_id)
                REFERENCES reservations(organization_id, product_id, reservation_id)
        );
        CREATE TABLE admission_log (
            position bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            mission_id uuid,
            event_type text NOT NULL CHECK (event_type ~ '^[a-z_]+\\.[a-z_]+$'),
            detail jsonb NOT NULL CHECK ({DOCUMENT.format("detail")}),
            recorded_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (organization_id, product_id) REFERENCES products(organization_id, id),
            FOREIGN KEY (organization_id, product_id, mission_id)
                REFERENCES missions(organization_id, product_id, mission_id)
        );
        CREATE INDEX admission_log_mission ON admission_log
            (organization_id, product_id, mission_id, position);

        -- Stored generated columns are computed after BEFORE triggers, so read documents.
        CREATE FUNCTION assignment_generation_fenced() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            old_generation integer := (OLD.document->>'generation')::integer;
            new_generation integer := (NEW.document->>'generation')::integer;
        BEGIN
            IF new_generation < old_generation
                    OR new_generation > old_generation + 1
                    OR (new_generation = old_generation + 1
                        AND NEW.document->>'status' <> 'claimed') THEN
                RAISE EXCEPTION 'assignment generation advances only by one claim'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF OLD.document->>'status' IN ('completed', 'failed', 'cancelled')
                    AND NEW.document IS DISTINCT FROM OLD.document THEN
                RAISE EXCEPTION 'a settled assignment is immutable'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER work_assignments_fenced BEFORE UPDATE ON work_assignments
            FOR EACH ROW EXECUTE FUNCTION assignment_generation_fenced();

        CREATE FUNCTION assignment_claim_recorded() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.generation > OLD.generation AND NOT EXISTS (
                SELECT 1 FROM assignment_claims c
                WHERE c.organization_id = NEW.organization_id
                    AND c.product_id = NEW.product_id
                    AND c.assignment_id = NEW.assignment_id
                    AND c.generation = NEW.generation
            ) THEN
                RAISE EXCEPTION 'a claim needs its allocation record'
                    USING ERRCODE = 'integrity_constraint_violation';
            END IF;
            RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER work_assignments_claim_recorded AFTER UPDATE
            ON work_assignments DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION assignment_claim_recorded();

        CREATE FUNCTION reservation_released_once() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.document->>'status' = 'released'
                    AND NEW.document->>'status' <> 'released' THEN
                RAISE EXCEPTION 'a released reservation cannot become active'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER reservations_released_once BEFORE UPDATE ON reservations
            FOR EACH ROW EXECUTE FUNCTION reservation_released_once();
    """)


def downgrade() -> None:
    raise RuntimeError(
        "Destructive downgrade disabled; restore a reviewed backup or reset disposable DB"
    )
