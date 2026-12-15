"""Product-restricted organization readers (#69, ADR 0028).

Adds the ``product_reader`` role and positive per-product read grants. Existing
``owner`` and ``reader`` memberships keep organization-wide scope unchanged. A
grant can exist only for a ``product_reader`` membership and only for a product of
the same organization; deleting the last grant leaves the role, so scope narrows
to nothing rather than widening.
"""

from alembic import op

revision = "0008_product_access"
down_revision = "0007_environment_leases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE memberships DROP CONSTRAINT memberships_role_check;
        ALTER TABLE memberships ADD CONSTRAINT memberships_role_check
            CHECK (role IN ('owner', 'reader', 'product_reader'));
        -- Target for the grant foreign key; the primary key already makes it unique.
        ALTER TABLE memberships ADD CONSTRAINT memberships_role_key
            UNIQUE (organization_id, principal_id, role);
        CREATE TABLE membership_products (
            organization_id uuid NOT NULL,
            principal_id text NOT NULL,
            role text NOT NULL CHECK (role = 'product_reader'),
            product_id uuid NOT NULL,
            PRIMARY KEY (organization_id, principal_id, product_id),
            FOREIGN KEY (organization_id, principal_id, role)
                REFERENCES memberships(organization_id, principal_id, role),
            FOREIGN KEY (organization_id, product_id) REFERENCES products(organization_id, id)
        );
    """)


def downgrade() -> None:
    # Never widen: a restricted membership cannot become an organization-wide reader.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM memberships WHERE role = 'product_reader') THEN
                RAISE EXCEPTION 'remove product_reader memberships before downgrading';
            END IF;
        END $$;
        DROP TABLE membership_products;
        ALTER TABLE memberships DROP CONSTRAINT memberships_role_key;
        ALTER TABLE memberships DROP CONSTRAINT memberships_role_check;
        ALTER TABLE memberships ADD CONSTRAINT memberships_role_check
            CHECK (role IN ('owner', 'reader'));
    """)
