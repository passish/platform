"""Scoped mission state, immutable plans and history, outbox, request replay and inbox."""

from alembic import op

revision = "0002_missions"
down_revision = "0001_registry"
branch_labels = None
depends_on = None

STATES = (
    "'created','planning','awaiting_approval','queued','running','paused','blocked',"
    "'recovering','evaluating','cancelling','completed','failed','cancelled'"
)
COMMANDS = (
    "'create','begin_planning','submit_plan','approve','deny','replan','start','pause',"
    "'block','resume','interrupt','reconcile','begin_evaluation','complete','fail','cancel',"
    "'finish_cancellation','record_cleanup','coalesce','request_approval'"
)
DOCUMENT = "jsonb_typeof({0}) = 'object' AND octet_length({0}::text) <= 1048576"


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE missions (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            mission_id uuid NOT NULL,
            document jsonb NOT NULL CHECK ({DOCUMENT.format("document")}),
            schema_version integer GENERATED ALWAYS AS
                ((document->>'schema_version')::integer) STORED CHECK (schema_version = 1),
            revision integer GENERATED ALWAYS AS
                ((document->>'revision')::integer) STORED NOT NULL CHECK (revision >= 1),
            state text GENERATED ALWAYS AS (document->>'state') STORED NOT NULL
                CHECK (state IN ({STATES})),
            plan_count integer GENERATED ALWAYS AS
                ((document->>'plan_count')::integer) STORED NOT NULL CHECK (plan_count >= 0),
            repeats_mission_id uuid GENERATED ALWAYS AS ((document->>'repeats')::uuid) STORED,
            PRIMARY KEY (organization_id, product_id, mission_id),
            FOREIGN KEY (organization_id, product_id) REFERENCES products(organization_id, id),
            FOREIGN KEY (organization_id, product_id, repeats_mission_id)
                REFERENCES missions(organization_id, product_id, mission_id),
            CHECK (repeats_mission_id IS DISTINCT FROM mission_id),
            CHECK (document->>'blocked_from' IS NULL OR state = 'blocked')
        );
        CREATE TABLE mission_plans (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            mission_id uuid NOT NULL,
            plan_revision integer NOT NULL CHECK (plan_revision >= 1),
            parent_revision integer GENERATED ALWAYS AS (NULLIF(plan_revision - 1, 0)) STORED,
            document jsonb NOT NULL CHECK ({DOCUMENT.format("document")}
                AND (document->>'revision')::integer = plan_revision),
            recorded_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (organization_id, product_id, mission_id, plan_revision),
            FOREIGN KEY (organization_id, product_id, mission_id)
                REFERENCES missions(organization_id, product_id, mission_id),
            FOREIGN KEY (organization_id, product_id, mission_id, parent_revision)
                REFERENCES mission_plans(organization_id, product_id, mission_id, plan_revision)
        );
        CREATE TABLE mission_history (
            event_id uuid PRIMARY KEY,
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            mission_id uuid NOT NULL,
            revision integer NOT NULL CHECK (revision >= 1),
            event_type text NOT NULL CHECK (event_type = 'mission.' || (envelope->>'command')),
            schema_version integer NOT NULL CHECK (schema_version = 1),
            envelope jsonb NOT NULL CHECK ({DOCUMENT.format("envelope")}
                AND envelope->>'command' IN ({COMMANDS})
                AND envelope->>'event_id' = event_id::text
                AND envelope->>'organization_id' = organization_id::text
                AND envelope->>'product_id' = product_id::text
                AND envelope->>'mission_id' = mission_id::text
                AND (envelope->>'revision')::integer = revision
                AND (envelope->>'schema_version')::integer = schema_version),
            recorded_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (organization_id, product_id, mission_id, revision),
            FOREIGN KEY (organization_id, product_id, mission_id)
                REFERENCES missions(organization_id, product_id, mission_id)
        );
        CREATE TABLE mission_outbox (
            position bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            mission_id uuid NOT NULL,
            revision integer NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (organization_id, product_id, mission_id, revision),
            FOREIGN KEY (organization_id, product_id, mission_id, revision)
                REFERENCES mission_history(organization_id, product_id, mission_id, revision)
        );
        CREATE TABLE mission_requests (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            principal_id text NOT NULL CHECK (char_length(principal_id) BETWEEN 1 AND 120),
            command text NOT NULL CHECK (command IN ({COMMANDS})),
            request_key text NOT NULL CHECK (char_length(request_key) BETWEEN 1 AND 200),
            fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{{64}}$'),
            mission_id uuid NOT NULL,
            response jsonb NOT NULL CHECK ({DOCUMENT.format("response")}),
            recorded_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (organization_id, product_id, principal_id, command, request_key),
            FOREIGN KEY (organization_id, product_id, mission_id)
                REFERENCES missions(organization_id, product_id, mission_id)
        );
        CREATE TABLE mission_inbox (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            source text NOT NULL CHECK (char_length(source) BETWEEN 1 AND 200),
            event_id text NOT NULL CHECK (char_length(event_id) BETWEEN 1 AND 200),
            mission_id uuid NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (organization_id, product_id, source, event_id),
            FOREIGN KEY (organization_id, product_id, mission_id)
                REFERENCES missions(organization_id, product_id, mission_id)
        );
        CREATE INDEX mission_outbox_scope ON mission_outbox (organization_id, product_id, position);

        CREATE FUNCTION mission_revision_advances() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF (NEW.document->>'revision')::integer
                    <> (OLD.document->>'revision')::integer + 1 THEN
                RAISE EXCEPTION 'mission revision must advance by exactly one'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER missions_revision_advances BEFORE UPDATE ON missions
            FOR EACH ROW EXECUTE FUNCTION mission_revision_advances();

        CREATE FUNCTION mission_change_recorded() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM mission_history h JOIN mission_outbox o
                    USING (organization_id, product_id, mission_id, revision)
                WHERE h.organization_id = NEW.organization_id
                    AND h.product_id = NEW.product_id
                    AND h.mission_id = NEW.mission_id
                    AND h.revision = NEW.revision
            ) THEN
                RAISE EXCEPTION 'mission revision lacks history and outbox records'
                    USING ERRCODE = 'integrity_constraint_violation';
            END IF;
            RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER missions_change_recorded AFTER INSERT OR UPDATE ON missions
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION mission_change_recorded();
    """)


def downgrade() -> None:
    raise RuntimeError(
        "Destructive downgrade disabled; restore a reviewed backup or reset disposable DB"
    )
