"""PostgreSQL adapter for the prototype's Passish-side operation ledger."""

import hashlib
import logging
import time
from dataclasses import dataclass

import psycopg
from psycopg.rows import dict_row

from v002dapr.decision import OperationView, OpState, Step, plan, state_after_lookup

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
        self, operation_key: str, mission_id: str, product: str, max_attempts: int
    ) -> bool:
        """Persist intent once; a duplicate delivery returns False without changing state."""
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO operations (operation_key, mission_id, product, state, max_attempts)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (operation_key) DO NOTHING",
                (operation_key, mission_id, product, OpState.INTENDED, max_attempts),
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
            view = OperationView(
                state=OpState(row["state"]),
                attempts=row["attempts"],
                max_attempts=row["max_attempts"],
                cancel_requested=row["cancel_requested"],
                lease_active=bool(row["lease_active"]),
            )
            step = plan(view)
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
        self, operation_key: str, generation: int, found: bool | None, effect_id: int | None
    ) -> OpState | None:
        state = state_after_lookup(found)
        reason = "lookup inconclusive; review required" if state is OpState.BLOCKED else ""
        ok = self.finish(
            operation_key, generation, state, effect_id=effect_id, reason=reason, kind="lookup"
        )
        return state if ok else None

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

    def complete(self, mission_id: str, operation_key: str, outcome: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO completions (mission_id, operation_key, outcome, worker)"
                " VALUES (%s, %s, %s, %s)",
                (mission_id, operation_key, outcome, self.worker),
            )

    def snapshot(self, operation_key: str) -> dict[str, object]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT state, attempts, effect_id, cancel_requested, reason FROM operations"
                " WHERE operation_key = %s",
                (operation_key,),
            ).fetchone()
            return dict(row) if row else {}

    def chaos(self, mission_id: str, point: str) -> None:
        """Fire a harness-planned interruption once, then hold (until killed by default)."""
        with self._connect() as conn, conn.transaction():
            fired = conn.execute(
                "UPDATE chaos SET remaining = remaining - 1"
                " WHERE mission_id = %s AND point = %s AND remaining > 0"
                " RETURNING hold_seconds",
                (mission_id, point),
            ).fetchone()
            if fired:
                conn.execute(
                    "INSERT INTO chaos_fired (mission_id, point, worker) VALUES (%s, %s, %s)",
                    (mission_id, point, self.worker),
                )
        if not fired:
            return
        hold = fired["hold_seconds"]
        LOG.warning("chaos point %s reached for %s; hold=%s", point, mission_id, hold)
        deadline = time.monotonic() + hold if hold is not None else None
        while deadline is None or time.monotonic() < deadline:
            time.sleep(0.5)
        LOG.warning("chaos hold ended for %s at %s; continuing", mission_id, point)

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
            "UPDATE operations SET state = %s, reason = %s, updated_at = clock_timestamp()"
            " WHERE operation_key = %s",
            (state, reason, operation_key),
        )
