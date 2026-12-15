"""BC11 environment leases, cleanup accounting and their history (#49)."""

from alembic import op

revision = "0007_environment_leases"
down_revision = "0006_principal_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        -- One row per acquisition. The generation advances by exactly one per
        -- environment, and at most one lease per environment is not yet released, so
        -- a second holder cannot take an environment whose cleanup is unconfirmed.
        CREATE TABLE environment_leases (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            lease_id uuid NOT NULL,
            environment_id uuid NOT NULL,
            mission_id uuid NOT NULL,
            generation integer NOT NULL CHECK (generation >= 1),
            state text NOT NULL
                CHECK (state IN ('provisioning', 'ready', 'releasing', 'released', 'orphaned')),
            expires_at timestamptz NOT NULL,
            retry_at timestamptz,
            document jsonb NOT NULL,
            PRIMARY KEY (organization_id, product_id, lease_id),
            UNIQUE (organization_id, product_id, environment_id, generation),
            FOREIGN KEY (organization_id, product_id, environment_id)
                REFERENCES environments(organization_id, product_id, id),
            FOREIGN KEY (organization_id, product_id, mission_id)
                REFERENCES missions(organization_id, product_id, mission_id),
            CHECK ((state = 'orphaned') = (retry_at IS NOT NULL))
        );
        CREATE UNIQUE INDEX environment_leases_one_open ON environment_leases
            (organization_id, product_id, environment_id) WHERE state <> 'released';
        CREATE INDEX environment_leases_due ON environment_leases (expires_at)
            WHERE state IN ('provisioning', 'ready', 'releasing');
        CREATE INDEX environment_leases_orphans ON environment_leases (retry_at)
            WHERE state = 'orphaned';

        CREATE FUNCTION environment_lease_generation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.generation <> COALESCE((
                    SELECT max(generation) FROM environment_leases l
                    WHERE l.organization_id = NEW.organization_id
                        AND l.product_id = NEW.product_id
                        AND l.environment_id = NEW.environment_id), 0) + 1 THEN
                RAISE EXCEPTION 'an environment lease generation advances by one'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER environment_leases_generation BEFORE INSERT ON environment_leases
            FOR EACH ROW EXECUTE FUNCTION environment_lease_generation();

        -- Released leases are final: confirmed cleanup cannot be reopened.
        CREATE FUNCTION environment_lease_final() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.state = 'released' THEN
                RAISE EXCEPTION 'a released environment lease is final'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER environment_leases_final BEFORE UPDATE ON environment_leases
            FOR EACH ROW EXECUTE FUNCTION environment_lease_final();

        CREATE TABLE environment_log (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            environment_id uuid NOT NULL,
            lease_id uuid NOT NULL,
            generation integer NOT NULL CHECK (generation >= 1),
            event_type text NOT NULL CHECK (char_length(event_type) BETWEEN 1 AND 80),
            detail jsonb NOT NULL CHECK (octet_length(detail::text) <= 8192),
            recorded_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (organization_id, product_id, lease_id)
                REFERENCES environment_leases(organization_id, product_id, lease_id)
        );
        CREATE INDEX environment_log_lease ON environment_log
            (organization_id, product_id, lease_id, id);
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE environment_log;
        DROP TABLE environment_leases;
        DROP FUNCTION environment_lease_final();
        DROP FUNCTION environment_lease_generation();
    """)
