"""Durable submission path per dispatch and proof bases for recovery rounds (#73).

A missing submission intent proves that a generation can no longer submit only when
every submission of that generation must record an intent first. Each dispatch
mapping now records, before the engine is contacted, whether its engine guarantees
that (``guarded``) or may submit without one (``external``). Mappings recorded
before this revision keep ``NULL``: their path is unknown, so they never support a
``no_intent`` proof. The database refuses a ``no_intent`` round without a guarded
mapping of that generation and a ``target_fenced`` round whose fence does not cover
the generation, whichever writer finishes the round, and a round inserted already
finished, which would bypass both checks.
"""

from alembic import op

revision = "0009_dispatch_submission"
down_revision = "0008_product_access"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE runtime_dispatches
            ADD COLUMN submission text CHECK (submission IN ('guarded', 'external'));

        -- New mappings must state their path; existing ones stay unknown. The runtime
        -- role cannot update the column, and nobody may change it once recorded.
        CREATE FUNCTION runtime_dispatch_submission() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' AND NEW.submission IS NULL THEN
                RAISE EXCEPTION 'a dispatch records its submission path'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF TG_OP = 'UPDATE' AND NEW.submission IS DISTINCT FROM OLD.submission THEN
                RAISE EXCEPTION 'a dispatch submission path is immutable'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER runtime_dispatches_submission
            BEFORE INSERT OR UPDATE ON runtime_dispatches
            FOR EACH ROW EXECUTE FUNCTION runtime_dispatch_submission();

        -- A round is recorded unfinished and finished once by update; a finished round
        -- states a proof only on its own basis.
        CREATE FUNCTION recovery_round_proof_basis() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' AND (NEW.finished_at IS NOT NULL OR NEW.proof IS NOT NULL
                    OR NEW.decision IS NOT NULL OR NEW.result IS NOT NULL) THEN
                RAISE EXCEPTION 'a recovery round is recorded unfinished'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF NEW.proof = 'target_fenced'
                    AND (NEW.fenced_through IS NULL OR NEW.fenced_through < NEW.generation) THEN
                RAISE EXCEPTION 'target_fenced needs a fence covering the generation'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF NEW.proof = 'no_intent' AND NOT EXISTS (
                    SELECT 1 FROM runtime_dispatches d
                    WHERE d.organization_id = NEW.organization_id
                        AND d.product_id = NEW.product_id
                        AND d.assignment_id = NEW.assignment_id
                        AND d.generation = NEW.generation
                        AND d.submission = 'guarded') THEN
                RAISE EXCEPTION 'no_intent needs a guarded dispatch of the generation'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF NEW.proof = 'no_intent' AND EXISTS (
                    SELECT 1 FROM runtime_submission_intents i
                    WHERE i.organization_id = NEW.organization_id
                        AND i.product_id = NEW.product_id
                        AND i.operation_key = NEW.operation_key
                        AND i.resolution IS DISTINCT FROM 'absent') THEN
                RAISE EXCEPTION 'no_intent contradicts a live or present intent'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER recovery_rounds_proof_basis BEFORE INSERT OR UPDATE ON recovery_rounds
            FOR EACH ROW EXECUTE FUNCTION recovery_round_proof_basis();
    """)


def downgrade() -> None:
    """Refuse while external work is unsettled: earlier code would accept ``no_intent``.

    Otherwise the guards and the recorded paths are dropped. Upgrading again leaves
    the existing mappings with an unknown path, which recovery treats as unproven.
    """

    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                    SELECT 1 FROM runtime_dispatches d JOIN work_assignments w
                        ON w.organization_id = d.organization_id
                        AND w.product_id = d.product_id
                        AND w.assignment_id = d.assignment_id
                        AND w.generation = d.generation
                    WHERE d.submission IS DISTINCT FROM 'guarded'
                        AND w.status IN ('claimed', 'uncertain')) THEN
                RAISE EXCEPTION 'settle external or unknown dispatches before downgrading'
                    USING ERRCODE = 'check_violation';
            END IF;
        END $$;
        DROP TRIGGER recovery_rounds_proof_basis ON recovery_rounds;
        DROP FUNCTION recovery_round_proof_basis();
        DROP TRIGGER runtime_dispatches_submission ON runtime_dispatches;
        DROP FUNCTION runtime_dispatch_submission();
        ALTER TABLE runtime_dispatches DROP COLUMN submission;
    """)
