"""Initial scoped registry, membership and append-only history."""

from alembic import op

revision = "0001_registry"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE organizations (
            id uuid PRIMARY KEY,
            key text NOT NULL UNIQUE CHECK (key ~ '^[a-z][a-z0-9-]{0,62}$'),
            display_name text NOT NULL CHECK (char_length(btrim(display_name)) BETWEEN 1 AND 120),
            revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1)
        );
        CREATE TABLE memberships (
            organization_id uuid NOT NULL REFERENCES organizations(id),
            principal_id text NOT NULL CHECK (char_length(principal_id) BETWEEN 1 AND 120),
            role text NOT NULL CHECK (role IN ('owner', 'reader')),
            PRIMARY KEY (organization_id, principal_id)
        );
        CREATE TABLE products (
            id uuid PRIMARY KEY,
            organization_id uuid NOT NULL REFERENCES organizations(id),
            key text NOT NULL CHECK (key ~ '^[a-z][a-z0-9-]{0,62}$'),
            display_name text NOT NULL CHECK (char_length(btrim(display_name)) BETWEEN 1 AND 120),
            revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
            UNIQUE (organization_id, key), UNIQUE (organization_id, id)
        );
        CREATE TABLE systems (
            id uuid PRIMARY KEY, organization_id uuid NOT NULL, product_id uuid NOT NULL,
            key text NOT NULL CHECK (key ~ '^[a-z][a-z0-9-]{0,62}$'),
            display_name text NOT NULL CHECK (char_length(btrim(display_name)) BETWEEN 1 AND 120),
            revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
            FOREIGN KEY (organization_id, product_id) REFERENCES products(organization_id, id),
            UNIQUE (organization_id, product_id, key)
        );
        CREATE TABLE environments (
            id uuid PRIMARY KEY, organization_id uuid NOT NULL, product_id uuid NOT NULL,
            key text NOT NULL CHECK (key ~ '^[a-z][a-z0-9-]{0,62}$'),
            display_name text NOT NULL CHECK (char_length(btrim(display_name)) BETWEEN 1 AND 120),
            revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
            FOREIGN KEY (organization_id, product_id) REFERENCES products(organization_id, id),
            UNIQUE (organization_id, product_id, key)
        );
        CREATE TABLE registry_history (
            event_id uuid PRIMARY KEY,
            organization_id uuid NOT NULL REFERENCES organizations(id), product_id uuid,
            entity_id uuid NOT NULL,
            entity_kind text NOT NULL CHECK (
                entity_kind IN ('organization','product','system','environment')),
            revision integer NOT NULL CHECK (revision >= 1),
            actor_id text NOT NULL CHECK (char_length(actor_id) BETWEEN 1 AND 120),
            request_id text NOT NULL CHECK (char_length(request_id) BETWEEN 1 AND 120),
            occurred_at timestamptz NOT NULL, recorded_at timestamptz NOT NULL,
            payload jsonb NOT NULL CHECK (octet_length(payload::text) <= 4096),
            schema_version integer NOT NULL CHECK (schema_version = 1),
            event_type text NOT NULL CHECK (
                event_type = 'registry.' || entity_kind || '_' || (payload->>'action')),
            FOREIGN KEY (organization_id, product_id) REFERENCES products(organization_id, id),
            CHECK ((entity_kind = 'organization' AND product_id IS NULL
                    AND entity_id = organization_id)
                OR (entity_kind <> 'organization' AND product_id IS NOT NULL)),
            CHECK (entity_kind <> 'product' OR entity_id = product_id),
            CHECK (jsonb_typeof(payload) = 'object'),
            CHECK (coalesce(payload->>'action', '') IN ('registered', 'renamed'))
        );
        CREATE INDEX registry_history_timeline ON registry_history
            (organization_id, product_id, recorded_at, event_id);
        CREATE INDEX memberships_principal ON memberships(principal_id, organization_id);
    """)


def downgrade() -> None:
    raise RuntimeError(
        "Destructive downgrade disabled; restore a reviewed backup or reset disposable DB"
    )
