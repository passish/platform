"""PostgreSQL adapter for the prototype's Passish-side operation ledger."""

import hashlib
import logging
import time
from dataclasses import dataclass

import psycopg
from psycopg.rows import dict_row

from v002dapr.decision import OperationView, OpState, Step, plan, state_after_lookup
from v002dapr.target_client import Lookup

LOG = logging.getLogger("v002dapr.ledger")
LEASE_SECONDS = 10


@dataclass(frozen=True)
class Claim:
    step: Step
    generation: int
    effect_id: int | None
    lease_remaining: float


class Ledger:
    def __init__(self, dsn: str, worker: str) -> None:
        self._dsn = dsn
        self.worker = worker

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=5)

    def record_intent(
        self,
        operation_key: str,
        mission_id: str,
        product: str,
        max_attempts: int,
        org: str = "org-synthetic",
        target_fencing: bool = False,
        instance_id: str | None = None,
    ) -> bool:
        """Persist intent once; a duplicate delivery returns False without changing state.

        Any uniqueness conflict (operation key, engine instance or the scoped business key)
        inserts nothing; a different operation key reusing a scope then fails at claim.
        """
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO operations (operation_key, mission_id, instance_id, org, product,"
                " target_fencing, state, max_attempts) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT DO NOTHING",
                (
                    operation_key,
                    mission_id,
                    instance_id or mission_id,
                    org,
                    product,
                    target_fencing,
                    OpState.INTENDED,
                    max_attempts,
                ),
            )
            return cur.rowcount == 1

    def claim(self, operation_key: str) -> Claim:
        """Plan and, for SUBMIT/LOOKUP, take a fenced lease in one transaction."""
        with self._connect() as conn, conn.transaction():
            row = conn.execute(
                "SELECT *, lease_until > clock_timestamp() AS lease_active,"
                " GREATEST(0, EXTRACT(EPOCH FROM lease_until - clock_timestamp())) AS remaining"
                " FROM operations WHERE operation_key = %s FOR UPDATE",
                (operation_key,),
            ).fetchone()
            if row is None:
                raise LookupError(f"unknown operation {operation_key}")
            # Lock order everywhere: operation row, then budget row.
            policy = conn.execute(
                "SELECT revoked FROM policies WHERE org = %s AND product = %s",
                (row["org"], row["product"]),
            ).fetchone()
            budget = conn.execute(
                "SELECT submit_limit, submit_used FROM budgets WHERE org = %s AND product = %s"
                " FOR UPDATE",
                (row["org"], row["product"]),
            ).fetchone()
            view = OperationView(
                state=OpState(row["state"]),
                attempts=row["attempts"],
                max_attempts=row["max_attempts"],
                cancel_requested=row["cancel_requested"],
                lease_active=bool(row["lease_active"]),
                revoked=bool(policy and policy["revoked"]),
                budget_available=budget is None or budget["submit_used"] < budget["submit_limit"],
            )
            step = plan(view)
            if step is Step.SUBMIT and budget is not None:
                conn.execute(
                    "UPDATE budgets SET submit_used = submit_used + 1"
                    " WHERE org = %s AND product = %s",
                    (row["org"], row["product"]),
                )
            generation = row["generation"]
            if step in (Step.SUBMIT, Step.LOOKUP):
                generation += 1
                is_submit = step is Step.SUBMIT
                conn.execute(
                    "UPDATE operations SET generation = %s,"
                    " lease_until = clock_timestamp() + make_interval(secs => %s),"
                    " attempts = attempts + %s, state = CASE WHEN %s THEN %s ELSE state END,"
                    " updated_at = clock_timestamp() WHERE operation_key = %s",
                    (
                        generation,
                        LEASE_SECONDS,
                        int(is_submit),
                        is_submit,
                        OpState.SUBMITTING,
                        operation_key,
                    ),
                )
                self._attempt(conn, operation_key, generation, step, "started")
            elif step is Step.CANCEL:
                self._set(conn, operation_key, OpState.CANCELLED, "cancel requested before submit")
            elif step is Step.FAIL:
                self._set(conn, operation_key, OpState.FAILED, "attempt budget exhausted")
            elif step is Step.REVOKED:
                self._set(conn, operation_key, OpState.CANCELLED, "policy revoked before submit")
            elif step is Step.BUDGET_EXHAUSTED:
                self._set(conn, operation_key, OpState.FAILED, "submission budget exhausted")
            return Claim(step, generation, row["effect_id"], float(row["remaining"] or 0))

    def finish(
        self,
        operation_key: str,
        generation: int,
        state: OpState,
        *,
        effect_id: int | None = None,
        reason: str = "",
        kind: str,
    ) -> bool:
        """Fenced transition: only the current lease generation may advance the operation."""
        with self._connect() as conn, conn.transaction():
            cur = conn.execute(
                "UPDATE operations SET state = %s, effect_id = COALESCE(%s, effect_id),"
                " reason = NULLIF(%s, ''), lease_until = NULL, updated_at = clock_timestamp()"
                " WHERE operation_key = %s AND generation = %s",
                (state, effect_id, reason, operation_key, generation),
            )
            if cur.rowcount == 0:
                conn.execute(
                    "INSERT INTO stale_rejections (operation_key, generation, worker, detail)"
                    " VALUES (%s, %s, %s, %s)",
                    (operation_key, generation, self.worker, f"{kind}->{state}"),
                )
                LOG.warning("stale %s rejected for %s gen %s", kind, operation_key, generation)
                return False
            self._attempt(conn, operation_key, generation, kind, str(state))
            return True

    def resolve_lookup(
        self, operation_key: str, generation: int, lookup: Lookup, *, settle: bool = False
    ) -> OpState | None:
        """Record a lookup under the caller's lease generation.

        Absence is authoritative only if the target fenced this lookup or an operator
        confirmed absence (one-shot). With ``settle`` (reconciler), authoritative absence
        settles the operation as cancelled instead of permitting a resubmission.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT absence_confirmed FROM operations WHERE operation_key = %s",
                (operation_key,),
            ).fetchone()
        confirmed = bool(row and row["absence_confirmed"])
        state = state_after_lookup(lookup.found, lookup.fenced or confirmed)
        reason = ""
        if state is OpState.BLOCKED:
            reason = (
                "lookup inconclusive; review required"
                if lookup.found is None
                else "absence not authoritative: target did not fence; confirm-absent required"
            )
        if state is OpState.INTENDED and settle:
            state, reason = OpState.CANCELLED, "settled: authoritative absence, not resubmitted"
        ok = self.finish(
            operation_key,
            generation,
            state,
            effect_id=lookup.effect_id,
            reason=reason,
            kind="settle_lookup" if settle else "lookup",
        )
        if ok and state is not OpState.BLOCKED and confirmed:
            with self._connect() as conn:
                conn.execute(
                    "UPDATE operations SET absence_confirmed = false WHERE operation_key = %s",
                    (operation_key,),
                )
        return state if ok else None

    def record_unknown(self, operation_key: str, generation: int, detail: str) -> bool:
        """Log an unknown submit outcome under the caller's generation; state is unchanged.

        A caller whose generation was superseded (a late callback) is recorded as a stale
        rejection instead, so late results are observable even when they carry no outcome.
        """
        with self._connect() as conn, conn.transaction():
            row = conn.execute(
                "SELECT generation FROM operations WHERE operation_key = %s FOR UPDATE",
                (operation_key,),
            ).fetchone()
            if row is None or row["generation"] != generation:
                conn.execute(
                    "INSERT INTO stale_rejections (operation_key, generation, worker, detail)"
                    " VALUES (%s, %s, %s, %s)",
                    (operation_key, generation, self.worker, f"submit->unknown ({detail})"),
                )
                return False
            self._attempt(conn, operation_key, generation, "submit", f"unknown ({detail})")
            return True

    def capture_evidence(self, operation_key: str, effect_id: int, point: object) -> str:
        fingerprint = hashlib.sha256(f"{operation_key}:{effect_id}".encode()).hexdigest()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO evidence_writes (operation_key, worker) VALUES (%s, %s)",
                (operation_key, self.worker),
            )
        if callable(point):
            point()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO evidence (operation_key, effect_id, fingerprint, worker)"
                " VALUES (%s, %s, %s, %s) ON CONFLICT (operation_key) DO NOTHING",
                (operation_key, effect_id, fingerprint, self.worker),
            )
        return fingerprint

    def complete(
        self, mission_id: str, operation_key: str, outcome: str, *, settled_by: str = "workflow"
    ) -> tuple[bool, str]:
        """Record the business completion once per (org, product, mission).

        Every call is logged (``completions`` keeps the raw call log of the baseline;
        ``completion_attempts`` records accepted or duplicate). Returns (accepted, the
        recorded outcome), so a duplicate delivery reports the first outcome.
        """
        with self._connect() as conn, conn.transaction():
            op = conn.execute(
                "SELECT org, product FROM operations WHERE operation_key = %s", (operation_key,)
            ).fetchone()
            if op is None:
                raise LookupError(f"unknown operation {operation_key}")
            conn.execute(
                "INSERT INTO completions (mission_id, operation_key, outcome, worker)"
                " VALUES (%s, %s, %s, %s)",
                (mission_id, operation_key, outcome, self.worker),
            )
            inserted = conn.execute(
                "INSERT INTO business_completions"
                " (org, product, mission_id, operation_key, outcome, settled_by)"
                " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING outcome",
                (op["org"], op["product"], mission_id, operation_key, outcome, settled_by),
            ).fetchone()
            recorded = (
                inserted["outcome"]
                if inserted
                else conn.execute(
                    "SELECT outcome FROM business_completions"
                    " WHERE org = %s AND product = %s AND mission_id = %s",
                    (op["org"], op["product"], mission_id),
                ).fetchone()["outcome"]
            )
            conn.execute(
                "INSERT INTO completion_attempts"
                " (org, product, mission_id, outcome, actor, accepted)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (op["org"], op["product"], mission_id, outcome, self.worker, inserted is not None),
            )
            return inserted is not None, recorded

    # --- independent reconciler -------------------------------------------------------
    def unsettled(self, org: str, product: str) -> list[dict[str, object]]:
        with self._connect() as conn:
            return conn.execute(
                "SELECT o.operation_key, o.mission_id, o.instance_id, o.state FROM operations o"
                " WHERE o.org = %s AND o.product = %s AND NOT EXISTS ("
                "  SELECT 1 FROM business_completions b WHERE b.org = o.org"
                "  AND b.product = o.product AND b.mission_id = o.mission_id)"
                " ORDER BY o.operation_key",
                (org, product),
            ).fetchall()

    def settle_claim(self, operation_key: str) -> tuple[str, int, dict[str, object]]:
        """Take over an operation whose workflow no longer runs; never prepares a submit.

        Returns (action, generation, row). Every action except the skips advances the
        generation, so a late callback from the old worker is rejected as stale.
        """
        with self._connect() as conn, conn.transaction():
            row = conn.execute(
                "SELECT *, lease_until > clock_timestamp() AS lease_active FROM operations"
                " WHERE operation_key = %s FOR UPDATE",
                (operation_key,),
            ).fetchone()
            if row is None:
                raise LookupError(f"unknown operation {operation_key}")
            done = conn.execute(
                "SELECT 1 FROM business_completions WHERE org = %s AND product = %s"
                " AND mission_id = %s",
                (row["org"], row["product"], row["mission_id"]),
            ).fetchone()
            if done:
                return "already_settled", row["generation"], dict(row)
            if row["lease_active"]:
                return "skip_lease_active", row["generation"], dict(row)
            generation = row["generation"] + 1
            state = OpState(row["state"])
            lease = state in (OpState.SUBMITTING, OpState.BLOCKED)
            new_state = OpState.CANCELLED if state is OpState.INTENDED else state
            reason = "engine stopped before submit" if state is OpState.INTENDED else row["reason"]
            conn.execute(
                "UPDATE operations SET generation = %s, state = %s, reason = %s,"
                " lease_until = CASE WHEN %s THEN clock_timestamp()"
                " + make_interval(secs => %s) END, updated_at = clock_timestamp()"
                " WHERE operation_key = %s",
                (generation, new_state, reason, lease, LEASE_SECONDS, operation_key),
            )
            self._attempt(conn, operation_key, generation, "settle", f"{state}->{new_state}")
            action = "lookup" if lease else f"complete_{new_state}"
            return action, generation, dict(row)

    def snapshot(self, operation_key: str) -> dict[str, object]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT state, attempts, effect_id, cancel_requested, reason FROM operations"
                " WHERE operation_key = %s",
                (operation_key,),
            ).fetchone()
            return dict(row) if row else {}

    def chaos(self, instance_id: str, point: str) -> None:
        """Fire a harness-planned interruption once, then hold (until killed by default)."""
        with self._connect() as conn, conn.transaction():
            fired = conn.execute(
                "UPDATE chaos SET remaining = remaining - 1"
                " WHERE instance_id = %s AND point = %s AND remaining > 0"
                " RETURNING hold_seconds",
                (instance_id, point),
            ).fetchone()
            if fired:
                conn.execute(
                    "INSERT INTO chaos_fired (instance_id, point, worker) VALUES (%s, %s, %s)",
                    (instance_id, point, self.worker),
                )
        if not fired:
            return
        hold = fired["hold_seconds"]
        LOG.warning("chaos point %s reached for %s; hold=%s", point, instance_id, hold)
        deadline = time.monotonic() + hold if hold is not None else None
        while deadline is None or time.monotonic() < deadline:
            time.sleep(0.5)
        LOG.warning("chaos hold ended for %s at %s; continuing", instance_id, point)

    def _attempt(
        self, conn: psycopg.Connection, operation_key: str, generation: int, kind: str, outcome: str
    ) -> None:
        conn.execute(
            "INSERT INTO attempts (operation_key, generation, worker, kind, outcome)"
            " VALUES (%s, %s, %s, %s, %s)",
            (operation_key, generation, self.worker, str(kind), outcome),
        )

    def _set(
        self, conn: psycopg.Connection, operation_key: str, state: OpState, reason: str
    ) -> None:
        conn.execute(
            "UPDATE operations SET state = %s, reason = %s, generation = generation + 1,"
            " updated_at = clock_timestamp() WHERE operation_key = %s",
            (state, reason, operation_key),
        )
