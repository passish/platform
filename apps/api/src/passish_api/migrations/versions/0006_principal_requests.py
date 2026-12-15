"""Policy control versions and durable principal request keys (#47)."""

from alembic import op

revision = "0006_principal_requests"
down_revision = "0005_recovery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        -- Every owner write advances the control version by one; bookkeeping keeps it.
        -- The grant revision (``revision``) is untouched so admitted work stays bound.
        UPDATE mission_policies SET document = document || '{"version": 1}'::jsonb
            WHERE NOT document ? 'version';

        CREATE FUNCTION mission_policy_versioned() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            old_version integer := (OLD.document->>'version')::integer;
            new_version integer := (NEW.document->>'version')::integer;
        BEGIN
            IF new_version IS NULL OR new_version NOT IN (old_version, old_version + 1) THEN
                RAISE EXCEPTION 'a policy control version advances by one'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF new_version = old_version
                    AND (OLD.document - 'next_evaluation_at' - 'last_admitted_at')
                        IS DISTINCT FROM
                        (NEW.document - 'next_evaluation_at' - 'last_admitted_at') THEN
                RAISE EXCEPTION 'a policy control change needs a new version'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER mission_policies_versioned BEFORE UPDATE ON mission_policies
            FOR EACH ROW EXECUTE FUNCTION mission_policy_versioned();

        -- A principal's request key, reserved with its input fingerprint before any
        -- effect. Policy writes store their response in the same transaction as the
        -- write. Reconciliation reserves here before any round and records its mission
        -- result in mission_requests once the rounds are done.
        CREATE TABLE principal_requests (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            principal_id text NOT NULL CHECK (char_length(principal_id) BETWEEN 1 AND 120),
            command text NOT NULL
                CHECK (command IN ('put_policy', 'set_policy_status', 'reconcile')),
            request_key text NOT NULL CHECK (char_length(request_key) BETWEEN 1 AND 200),
            fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
            response jsonb,
            reserved_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (organization_id, product_id, principal_id, command, request_key),
            FOREIGN KEY (organization_id, product_id)
                REFERENCES products(organization_id, id),
            CHECK ((command = 'reconcile') = (response IS NULL))
        );
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE principal_requests;
        DROP TRIGGER mission_policies_versioned ON mission_policies;
        DROP FUNCTION mission_policy_versioned();
        UPDATE mission_policies SET document = document - 'version';
    """)
