"""Reconciliation rounds and resolvable submission intents (#46)."""

from alembic import op

revision = "0005_recovery"
down_revision = "0004_runtime"
branch_labels = None
depends_on = None

TEXT = "char_length({0}) BETWEEN 1 AND 100"


def upgrade() -> None:
    op.execute(f"""
        -- One round per independent lookup of an uncertain generation. It is recorded
        -- before the target is contacted and finished once with what was found.
        CREATE TABLE recovery_rounds (
            organization_id uuid NOT NULL,
            product_id uuid NOT NULL,
            round_id uuid NOT NULL,
            assignment_id uuid NOT NULL,
            generation integer NOT NULL CHECK (generation >= 1),
            mission_id uuid NOT NULL,
            operation_key text NOT NULL CHECK (char_length(operation_key) BETWEEN 1 AND 300),
            reconciler text NOT NULL CHECK ({TEXT.format("reconciler")}),
            started_at timestamptz NOT NULL,
            finished_at timestamptz,
            result text CHECK (result IN ('present', 'absent', 'inconclusive')),
            fenced_through integer CHECK (fenced_through >= 1),
            proof text CHECK (proof IN ('no_intent', 'target_fenced', 'none')),
            decision text CHECK (decision IN ('completed', 'retry', 'failed', 'cancelled',
                                              'blocked', 'superseded')),
            detail text CHECK ({TEXT.format("detail")}),
            PRIMARY KEY (organization_id, product_id, round_id),
            FOREIGN KEY (organization_id, product_id, assignment_id)
                REFERENCES work_assignments(organization_id, product_id, assignment_id),
            FOREIGN KEY (organization_id, product_id, mission_id)
                REFERENCES missions(organization_id, product_id, mission_id),
            CHECK ((finished_at IS NULL) = (decision IS NULL)),
            CHECK ((finished_at IS NULL) = (result IS NULL)),
            CHECK (decision IS NULL OR decision = 'superseded' OR proof IS NOT NULL)
        );
        CREATE INDEX recovery_rounds_assignment ON recovery_rounds
            (organization_id, product_id, assignment_id, generation, started_at DESC);
        CREATE INDEX work_assignments_uncertain ON work_assignments (enqueued_at, assignment_id)
            WHERE status = 'uncertain';

        CREATE FUNCTION recovery_round_finished_once() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.finished_at IS NOT NULL THEN
                RAISE EXCEPTION 'a finished recovery round is immutable'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER recovery_rounds_finished_once BEFORE UPDATE ON recovery_rounds
            FOR EACH ROW EXECUTE FUNCTION recovery_round_finished_once();

        -- An uncertain generation leaves uncertainty only through a finished round of
        -- that generation whose decision matches the new status.
        CREATE FUNCTION assignment_uncertainty_reconciled() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            decision_for text := CASE NEW.document->>'status'
                WHEN 'completed' THEN 'completed'
                WHEN 'eligible' THEN 'retry'
                WHEN 'failed' THEN 'failed'
                WHEN 'cancelled' THEN 'cancelled'
            END;
        BEGIN
            IF OLD.document->>'status' = 'uncertain'
                    AND NEW.document->>'status' <> 'uncertain'
                    AND NOT EXISTS (
                        SELECT 1 FROM recovery_rounds r
                        WHERE r.organization_id = OLD.organization_id
                            AND r.product_id = OLD.product_id
                            AND r.assignment_id = OLD.assignment_id
                            AND r.generation = (OLD.document->>'generation')::integer
                            AND r.decision = decision_for) THEN
                RAISE EXCEPTION 'uncertain work settles only through reconciliation'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER work_assignments_reconciled BEFORE UPDATE ON work_assignments
            FOR EACH ROW EXECUTE FUNCTION assignment_uncertainty_reconciled();

        -- A mission's unknown effect is cleared only once none of its assignments may
        -- still hold an unsettled effect, whichever path writes the mission.
        CREATE FUNCTION mission_effects_settled() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF (OLD.document->>'unknown_effect')::boolean
                    AND NOT (NEW.document->>'unknown_effect')::boolean
                    AND EXISTS (
                        SELECT 1 FROM work_assignments w
                        WHERE w.organization_id = OLD.organization_id
                            AND w.product_id = OLD.product_id
                            AND w.mission_id = OLD.mission_id
                            AND (w.status = 'uncertain'
                                OR (w.status = 'claimed'
                                    AND (w.document->>'stop_requested')::boolean
                                    AND w.delivery IN ('sending', 'delivered', 'unknown')))) THEN
                RAISE EXCEPTION 'an assignment effect is unsettled; reconcile it first'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER missions_effects_settled BEFORE UPDATE ON missions
            FOR EACH ROW EXECUTE FUNCTION mission_effects_settled();

        -- A submission intent is resolved once. Absence frees the operation key for an
        -- authorized retry by a later generation; it requires a round that proved it.
        ALTER TABLE runtime_submission_intents
            ADD COLUMN resolution text CHECK (resolution IN ('present', 'absent')),
            ADD COLUMN resolved_at timestamptz,
            ADD CHECK ((resolution IS NULL) = (resolved_at IS NULL)),
            DROP CONSTRAINT runtime_submission_intents_pkey,
            ADD PRIMARY KEY (organization_id, product_id, operation_key, generation);
        CREATE UNIQUE INDEX runtime_submission_intents_live ON runtime_submission_intents
            (organization_id, product_id, operation_key)
            WHERE resolution IS NULL OR resolution = 'present';

        CREATE FUNCTION submission_intent_resolved() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.resolution IS NOT NULL THEN
                RAISE EXCEPTION 'a resolved submission intent is immutable'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF NEW.resolution = 'absent' AND NOT EXISTS (
                    SELECT 1 FROM recovery_rounds r
                    WHERE r.organization_id = OLD.organization_id
                        AND r.product_id = OLD.product_id
                        AND r.operation_key = OLD.operation_key
                        AND r.generation >= OLD.generation
                        AND r.result = 'absent'
                        AND r.proof = 'target_fenced'
                        AND r.fenced_through >= OLD.generation
                        AND r.decision IN ('retry', 'failed', 'cancelled')) THEN
                RAISE EXCEPTION 'absence of an intended submission needs a fenced lookup'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER runtime_submission_intents_resolved
            BEFORE UPDATE ON runtime_submission_intents
            FOR EACH ROW EXECUTE FUNCTION submission_intent_resolved();
    """)


def downgrade() -> None:
    raise RuntimeError(
        "Destructive downgrade disabled; restore a reviewed backup or reset disposable DB"
    )
