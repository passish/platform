"""PostgreSQL adapter for admission, scheduling, leases and budgets (#44).

Extends the mission transaction so admissions, mission events and outbox entries share
one unit of work. Every query is constrained by organization and, where applicable,
product. Budget rows are locked in key order and a CHECK constraint rejects overspend.
Assignment updates compare-and-swap on the previous document, and a claim must insert
its allocation record, unique per assignment and generation.
"""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from passish_api.adapters.mission_postgres import PostgresMissionTransaction, key
from passish_api.adapters.postgres import PostgresStore
from passish_api.application.admission import (
    AccountKey,
    AdmissionRecord,
    AdmissionTransaction,
    CandidateGroup,
    Cursor,
    Readiness,
    ReservationRecord,
    Scoped,
    Worker,
)
from passish_api.application.admission_contract import (
    AdmissionResult,
    decode_admission,
    decode_assignment,
    decode_policy,
    decode_reservation,
    decode_resources,
    decode_work,
    encode_admission,
    encode_assignment,
    encode_policy,
    encode_reservation,
    encode_resources,
    encode_work,
)
from passish_api.application.mission_contract import Json
from passish_api.domain.admission import Policy, Served
from passish_api.domain.assignment import Assignment, PriorityClass, WorkKind
from passish_api.domain.mission import MissionRef, MissionScope
from passish_api.domain.resources import BudgetAccount, BudgetLevel, ResourceKind, Resources

ACCOUNT_FIELDS = ("capacity", "cleanup_reserve", "reserved", "consumed", "overrun")
ACCOUNTS = (
    "SELECT level, scope_id, kind, capacity, cleanup_reserve, reserved, consumed, overrun "
    "FROM budget_accounts WHERE organization_id = %s "
    "AND (level, scope_id) IN (SELECT * FROM unnest(%s::text[], %s::uuid[])) "
    "ORDER BY level, scope_id, kind"
)
# Rows are locked in key order, so concurrent reservations cannot deadlock.
ACCOUNTS_FOR_UPDATE = (
    "SELECT level, scope_id, kind, capacity, cleanup_reserve, reserved, consumed, overrun "
    "FROM budget_accounts WHERE organization_id = %s "
    "AND (level, scope_id) IN (SELECT * FROM unnest(%s::text[], %s::uuid[])) "
    "ORDER BY level, scope_id, kind FOR UPDATE"
)
RESERVATION = (
    "SELECT * FROM reservations WHERE organization_id = %s AND product_id = %s "
    "AND reservation_id = %s"
)
RESERVATION_FOR_UPDATE = (
    "SELECT * FROM reservations WHERE organization_id = %s AND product_id = %s "
    "AND reservation_id = %s FOR UPDATE"
)
ASSIGNMENT = (
    "SELECT document FROM work_assignments WHERE organization_id = %s AND product_id = %s "
    "AND assignment_id = %s"
)
ASSIGNMENT_FOR_UPDATE = (
    "SELECT document FROM work_assignments WHERE organization_id = %s AND product_id = %s "
    "AND assignment_id = %s FOR UPDATE"
)


def _scope(scope: MissionScope) -> tuple[UUID, UUID]:
    return UUID(scope.organization_id), UUID(scope.product_id)


def _scoped(row: dict[str, Any]) -> Scoped[Assignment]:
    scope = MissionScope(str(row["organization_id"]), str(row["product_id"]))
    return Scoped(scope, decode_assignment(row["document"]))


def _reservation(row: dict[str, Any]) -> ReservationRecord:
    return ReservationRecord(
        str(row["reservation_id"]),
        str(row["organization_id"]),
        str(row["product_id"]),
        str(row["mission_id"]),
        None if row["assignment_id"] is None else str(row["assignment_id"]),
        decode_reservation(row["document"]),
    )


class PostgresAdmissionTransaction(PostgresMissionTransaction):
    @contextmanager
    def savepoint(self) -> Generator[None]:
        with self.connection.transaction():
            yield

    # -- decisions and admissions ---------------------------------------------------------

    def find_decision(
        self, scope: MissionScope, origin_key: str
    ) -> tuple[str, AdmissionResult] | None:
        row = self.connection.execute(
            "SELECT fingerprint, response FROM admission_decisions WHERE organization_id = %s "
            "AND product_id = %s AND origin_key = %s",
            (*_scope(scope), origin_key),
        ).fetchone()
        if row is None:
            return None
        return str(row["fingerprint"]), decode_admission(row["response"])

    def record_decision(
        self, scope: MissionScope, origin_key: str, digest: str, result: AdmissionResult
    ) -> None:
        mission = None if result.mission is None else UUID(result.mission.ref.mission_id)
        self.connection.execute(
            "INSERT INTO admission_decisions (organization_id, product_id, origin_key, "
            "fingerprint, mission_id, response) VALUES (%s,%s,%s,%s,%s,%s)",
            (*_scope(scope), origin_key, digest, mission, Jsonb(encode_admission(result))),
        )

    def pending_equivalent(self, scope: MissionScope, work_fingerprint: str) -> str | None:
        row = self.connection.execute(
            "SELECT mission_id FROM missions WHERE organization_id = %s AND product_id = %s "
            "AND document->>'work_fingerprint' = %s "
            "AND state IN ('created', 'planning', 'awaiting_approval', 'queued') "
            "ORDER BY mission_id LIMIT 1",
            (*_scope(scope), work_fingerprint),
        ).fetchone()
        return None if row is None else str(row["mission_id"])

    def admission(self, ref: MissionRef) -> AdmissionRecord | None:
        row = self.connection.execute(
            "SELECT * FROM mission_admissions WHERE organization_id = %s AND product_id = %s "
            "AND mission_id = %s",
            key(ref),
        ).fetchone()
        if row is None:
            return None
        return AdmissionRecord(
            ref,
            decode_work(row["work"], "/work"),
            row["work_fingerprint"],
            row["policy_id"],
            row["policy_revision"],
            row["admitted_at"],
        )

    def record_admission(self, record: AdmissionRecord) -> None:
        self.connection.execute(
            "INSERT INTO mission_admissions (organization_id, product_id, mission_id, work, "
            "work_fingerprint, policy_id, policy_revision, admitted_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                *key(record.ref),
                Jsonb(encode_work(record.work)),
                record.work_fingerprint,
                record.policy_id,
                record.policy_revision,
                record.admitted_at,
            ),
        )

    # -- policies -----------------------------------------------------------------------------

    def policy(self, scope: MissionScope, policy_id: str) -> Policy | None:
        row = self.connection.execute(
            "SELECT document FROM mission_policies WHERE organization_id = %s "
            "AND product_id = %s AND policy_id = %s",
            (*_scope(scope), policy_id),
        ).fetchone()
        return None if row is None else decode_policy(row["document"])

    def put_policy(self, scope: MissionScope, policy: Policy, previous: Policy | None) -> bool:
        document = Jsonb(encode_policy(policy))
        if previous is None:
            cursor = self.connection.execute(
                "INSERT INTO mission_policies (organization_id, product_id, policy_id, document) "
                "VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (*_scope(scope), policy.policy_id, document),
            )
        else:
            cursor = self.connection.execute(
                "UPDATE mission_policies SET document = %s WHERE organization_id = %s "
                "AND product_id = %s AND policy_id = %s AND document = %s",
                (document, *_scope(scope), policy.policy_id, Jsonb(encode_policy(previous))),
            )
        return cursor.rowcount == 1

    def policy_activity(
        self, scope: MissionScope, policy_id: str, since: datetime
    ) -> tuple[int, Resources]:
        rows = self.connection.execute(
            "SELECT a.work->'estimate' AS estimate, a.admitted_at >= %s AS recent, "
            "m.state NOT IN ('completed', 'failed', 'cancelled') AS active "
            "FROM mission_admissions a JOIN missions m USING "
            "(organization_id, product_id, mission_id) WHERE a.organization_id = %s "
            "AND a.product_id = %s AND a.policy_id = %s "
            "AND (a.admitted_at >= %s OR m.state NOT IN ('completed', 'failed', 'cancelled'))",
            (since, *_scope(scope), policy_id, since),
        ).fetchall()
        spend = Resources()
        for row in rows:
            if row["recent"]:
                spend = spend + decode_resources(row["estimate"], "/estimate")
        return sum(1 for row in rows if row["active"]), spend

    def policy_missions(self, scope: MissionScope, policy_id: str) -> list[MissionRef]:
        rows = self.connection.execute(
            "SELECT m.mission_id FROM missions m WHERE m.organization_id = %s "
            "AND m.product_id = %s AND m.state NOT IN ('completed', 'failed', 'cancelled') "
            "AND EXISTS (SELECT 1 FROM jsonb_array_elements(m.document->'origins') o "
            "WHERE o->>'kind' = 'policy' AND o->>'policy_id' = %s) ORDER BY m.mission_id",
            (*_scope(scope), policy_id),
        ).fetchall()
        return [MissionRef(scope, str(row["mission_id"])) for row in rows]

    # -- environments and workers -----------------------------------------------------------

    def environment_exists(self, scope: MissionScope, environment_id: str) -> bool:
        return (
            self.connection.execute(
                "SELECT 1 FROM environments WHERE organization_id = %s AND product_id = %s "
                "AND id = %s",
                (*_scope(scope), UUID(environment_id)),
            ).fetchone()
            is not None
        )

    def readiness(self, scope: MissionScope, environment_id: str) -> Readiness | None:
        row = self.connection.execute(
            "SELECT * FROM environment_readiness WHERE organization_id = %s AND product_id = %s "
            "AND environment_id = %s",
            (*_scope(scope), UUID(environment_id)),
        ).fetchone()
        if row is None:
            return None
        return Readiness(
            str(row["environment_id"]),
            row["target_revision"],
            row["fingerprint"],
            row["ready"],
            row["valid_until"],
        )

    def put_readiness(self, scope: MissionScope, readiness: Readiness) -> None:
        self.connection.execute(
            "INSERT INTO environment_readiness (organization_id, product_id, environment_id, "
            "target_revision, fingerprint, ready, valid_until) VALUES (%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (organization_id, product_id, environment_id) DO UPDATE SET "
            "target_revision = EXCLUDED.target_revision, fingerprint = EXCLUDED.fingerprint, "
            "ready = EXCLUDED.ready, valid_until = EXCLUDED.valid_until, recorded_at = now()",
            (
                *_scope(scope),
                UUID(readiness.environment_id),
                readiness.target_revision,
                readiness.fingerprint,
                readiness.ready,
                readiness.valid_until,
            ),
        )

    def worker(self, organization_id: str, worker_id: str) -> Worker | None:
        row = self.connection.execute(
            "SELECT * FROM admission_workers WHERE organization_id = %s AND worker_id = %s",
            (UUID(organization_id), worker_id),
        ).fetchone()
        return None if row is None else self._worker(row)

    @staticmethod
    def _worker(row: dict[str, Any]) -> Worker:
        return Worker(
            row["worker_id"],
            frozenset(str(p) for p in row["products"]),
            frozenset(row["capabilities"]),
            row["enabled"],
        )

    def workers(self, organization_id: str) -> list[Worker]:
        rows = self.connection.execute(
            "SELECT * FROM admission_workers WHERE organization_id = %s ORDER BY worker_id",
            (UUID(organization_id),),
        ).fetchall()
        return [self._worker(row) for row in rows]

    def put_worker(self, organization_id: str, worker: Worker) -> None:
        self.connection.execute(
            "INSERT INTO admission_workers (organization_id, worker_id, products, capabilities, "
            "enabled) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (organization_id, worker_id) DO UPDATE "
            "SET products = EXCLUDED.products, capabilities = EXCLUDED.capabilities, "
            "enabled = EXCLUDED.enabled",
            (
                UUID(organization_id),
                worker.worker_id,
                sorted(UUID(p) for p in worker.products),
                sorted(worker.capabilities),
                worker.enabled,
            ),
        )

    # -- budgets and reservations -------------------------------------------------------------

    def accounts(
        self, organization_id: str, keys: Sequence[AccountKey], lock: bool
    ) -> dict[AccountKey, BudgetAccount]:
        if not keys:
            return {}
        rows = self.connection.execute(
            ACCOUNTS_FOR_UPDATE if lock else ACCOUNTS,
            (
                UUID(organization_id),
                [k.level.value for k in keys],
                [UUID(k.scope_id) for k in keys],
            ),
        ).fetchall()
        grouped: dict[AccountKey, dict[str, dict[ResourceKind, int]]] = {}
        for row in rows:
            account_key = AccountKey(BudgetLevel(row["level"]), str(row["scope_id"]))
            fields = grouped.setdefault(account_key, {name: {} for name in ACCOUNT_FIELDS})
            for name in ACCOUNT_FIELDS:
                fields[name][ResourceKind(row["kind"])] = row[name]
        return {
            account_key: BudgetAccount(**{n: Resources.of(v) for n, v in fields.items()})
            for account_key, fields in grouped.items()
        }

    def put_account(
        self,
        organization_id: str,
        product_id: str | None,
        key: AccountKey,
        account: BudgetAccount,
    ) -> None:
        for kind in ResourceKind:
            values = [getattr(account, name).get(kind) for name in ACCOUNT_FIELDS]
            self.connection.execute(
                "INSERT INTO budget_accounts (organization_id, level, scope_id, kind, product_id, "
                "capacity, cleanup_reserve, reserved, consumed, overrun) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (organization_id, level, scope_id, kind) DO UPDATE SET "
                "capacity = EXCLUDED.capacity, cleanup_reserve = EXCLUDED.cleanup_reserve, "
                "reserved = EXCLUDED.reserved, consumed = EXCLUDED.consumed, "
                "overrun = EXCLUDED.overrun",
                (
                    UUID(organization_id),
                    key.level.value,
                    UUID(key.scope_id),
                    kind.value,
                    None if product_id is None else UUID(product_id),
                    *values,
                ),
            )

    def reservation(
        self, scope: MissionScope, reservation_id: str, lock: bool
    ) -> ReservationRecord | None:
        row = self.connection.execute(
            RESERVATION_FOR_UPDATE if lock else RESERVATION,
            (*_scope(scope), UUID(reservation_id)),
        ).fetchone()
        return None if row is None else _reservation(row)

    def active_reservation(
        self, scope: MissionScope, assignment_id: str
    ) -> ReservationRecord | None:
        row = self.connection.execute(
            "SELECT * FROM reservations WHERE organization_id = %s AND product_id = %s "
            "AND assignment_id = %s AND status = 'active' FOR UPDATE",
            (*_scope(scope), UUID(assignment_id)),
        ).fetchone()
        return None if row is None else _reservation(row)

    def put_reservation(self, record: ReservationRecord, new: bool) -> None:
        document = Jsonb(encode_reservation(record.reservation))
        scope = (UUID(record.organization_id), UUID(record.product_id))
        if new:
            self.connection.execute(
                "INSERT INTO reservations (organization_id, product_id, reservation_id, "
                "mission_id, assignment_id, document, expires_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (
                    *scope,
                    UUID(record.reservation_id),
                    UUID(record.mission_id),
                    None if record.assignment_id is None else UUID(record.assignment_id),
                    document,
                    record.reservation.expires_at,
                ),
            )
            return
        self.connection.execute(
            "UPDATE reservations SET document = %s, expires_at = %s WHERE organization_id = %s "
            "AND product_id = %s AND reservation_id = %s",
            (document, record.reservation.expires_at, *scope, UUID(record.reservation_id)),
        )

    def record_usage(
        self, scope: MissionScope, usage_event_id: str, reservation_id: str, amount: Resources
    ) -> bool:
        cursor = self.connection.execute(
            "INSERT INTO usage_events (organization_id, product_id, usage_event_id, "
            "reservation_id, amount) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (*_scope(scope), usage_event_id, UUID(reservation_id), Jsonb(encode_resources(amount))),
        )
        return cursor.rowcount == 1

    # -- assignments --------------------------------------------------------------------------

    def add_assignment(self, scope: MissionScope, assignment: Assignment) -> bool:
        cursor = self.connection.execute(
            "INSERT INTO work_assignments (organization_id, product_id, assignment_id, "
            "mission_id, plan_revision, task_id, document, enqueued_at, lease_expires_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT "
            "(organization_id, product_id, mission_id, plan_revision, task_id) DO NOTHING",
            (
                *_scope(scope),
                UUID(assignment.assignment_id),
                UUID(assignment.mission_id),
                assignment.plan_revision,
                assignment.task_id,
                Jsonb(encode_assignment(assignment)),
                assignment.enqueued_at,
                assignment.lease_expires_at,
            ),
        )
        return cursor.rowcount == 1

    def assignment(self, scope: MissionScope, assignment_id: str, lock: bool) -> Assignment | None:
        row = self.connection.execute(
            ASSIGNMENT_FOR_UPDATE if lock else ASSIGNMENT,
            (*_scope(scope), UUID(assignment_id)),
        ).fetchone()
        return None if row is None else decode_assignment(row["document"])

    def held_claim(self, scope: MissionScope, assignment_id: str, worker_id: str) -> bool:
        row = self.connection.execute(
            "SELECT EXISTS (SELECT 1 FROM assignment_claims WHERE organization_id = %s "
            "AND product_id = %s AND assignment_id = %s AND worker_id = %s) AS held",
            (*_scope(scope), UUID(assignment_id), worker_id),
        ).fetchone()
        return bool(row and row["held"])

    def save_assignment(
        self, scope: MissionScope, assignment: Assignment, previous: Assignment
    ) -> bool:
        if assignment.generation > previous.generation:
            assert assignment.worker_id is not None
            self.connection.execute(
                "INSERT INTO assignment_claims (organization_id, product_id, assignment_id, "
                "generation, kind, worker_id) VALUES (%s,%s,%s,%s,%s,%s)",
                (
                    *_scope(scope),
                    UUID(assignment.assignment_id),
                    assignment.generation,
                    assignment.kind.value,
                    assignment.worker_id,
                ),
            )
        cursor = self.connection.execute(
            "UPDATE work_assignments SET document = %s, lease_expires_at = %s "
            "WHERE organization_id = %s AND product_id = %s AND assignment_id = %s "
            "AND document = %s",
            (
                Jsonb(encode_assignment(assignment)),
                assignment.lease_expires_at,
                *_scope(scope),
                UUID(assignment.assignment_id),
                Jsonb(encode_assignment(previous)),
            ),
        )
        return cursor.rowcount == 1

    def mission_assignments(self, ref: MissionRef) -> list[Assignment]:
        rows = self.connection.execute(
            "SELECT document FROM work_assignments WHERE organization_id = %s "
            "AND product_id = %s AND mission_id = %s ORDER BY plan_revision, task_id",
            key(ref),
        ).fetchall()
        return [decode_assignment(row["document"]) for row in rows]

    def candidates(
        self, scope: MissionScope, group: CandidateGroup, after: Cursor | None, limit: int
    ) -> list[Scoped[Assignment]]:
        enqueued, assignment = (None, None) if after is None else after
        rows = self.connection.execute(
            "SELECT a.organization_id, a.product_id, a.document FROM work_assignments a "
            "JOIN missions m USING (organization_id, product_id, mission_id) "
            "WHERE a.organization_id = %s AND a.product_id = %s AND a.status = 'eligible' "
            "AND a.document->>'kind' = %s AND a.document->>'priority' = %s "
            "AND m.state IN ('queued', 'running') "
            "AND (%s::timestamptz IS NULL OR (a.enqueued_at, a.assignment_id) > (%s, %s)) "
            "ORDER BY a.enqueued_at, a.assignment_id LIMIT %s",
            (
                *_scope(scope),
                group.kind.value,
                group.priority.value,
                enqueued,
                enqueued,
                None if assignment is None else UUID(assignment),
                limit,
            ),
        ).fetchall()
        return [_scoped(row) for row in rows]

    def scan_cursors(
        self, organization_id: str, worker_id: str
    ) -> dict[tuple[str, CandidateGroup], Cursor]:
        rows = self.connection.execute(
            "SELECT product_id, kind, priority, after_enqueued_at, after_assignment_id "
            "FROM scheduler_cursors WHERE organization_id = %s AND worker_id = %s "
            "AND after_enqueued_at IS NOT NULL",
            (UUID(organization_id), worker_id),
        ).fetchall()
        return {
            (
                str(row["product_id"]),
                CandidateGroup(WorkKind(row["kind"]), PriorityClass(row["priority"])),
            ): (row["after_enqueued_at"], str(row["after_assignment_id"]))
            for row in rows
        }

    def put_scan_cursor(
        self,
        organization_id: str,
        worker_id: str,
        product_id: str,
        group: CandidateGroup,
        cursor: Cursor | None,
    ) -> None:
        enqueued, assignment = (None, None) if cursor is None else cursor
        self.connection.execute(
            "INSERT INTO scheduler_cursors (organization_id, worker_id, product_id, kind, "
            "priority, after_enqueued_at, after_assignment_id) VALUES (%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (organization_id, worker_id, product_id, kind, priority) DO UPDATE "
            "SET after_enqueued_at = EXCLUDED.after_enqueued_at, "
            "after_assignment_id = EXCLUDED.after_assignment_id",
            (
                UUID(organization_id),
                worker_id,
                UUID(product_id),
                group.kind.value,
                group.priority.value,
                enqueued,
                None if assignment is None else UUID(assignment),
            ),
        )

    def recent_served(self, organization_id: str, limit: int) -> list[Served]:
        rows = self.connection.execute(
            "SELECT product_id, kind FROM assignment_claims WHERE organization_id = %s "
            "ORDER BY position DESC LIMIT %s",
            (UUID(organization_id), limit),
        ).fetchall()
        return [Served(str(row["product_id"]), WorkKind(row["kind"])) for row in reversed(rows)]

    def pending_deliveries(self, limit: int) -> list[Scoped[Assignment]]:
        rows = self.connection.execute(
            "SELECT organization_id, product_id, document FROM work_assignments "
            "WHERE status = 'claimed' AND delivery IN ('pending', 'unknown') "
            "ORDER BY lease_expires_at LIMIT %s",
            (limit,),
        ).fetchall()
        return [_scoped(row) for row in rows]

    def expired_leases(self, now: datetime, limit: int) -> list[Scoped[Assignment]]:
        rows = self.connection.execute(
            "SELECT organization_id, product_id, document FROM work_assignments "
            "WHERE status = 'claimed' AND lease_expires_at <= %s ORDER BY lease_expires_at "
            "LIMIT %s",
            (now, limit),
        ).fetchall()
        return [_scoped(row) for row in rows]

    def expired_reservations(self, now: datetime, limit: int) -> list[ReservationRecord]:
        rows = self.connection.execute(
            # Holds of claimed work belong to the lease sweep, and holds of uncertain work
            # wait for #46; skipping them here keeps them from hiding releasable holds.
            "SELECT r.* FROM reservations r LEFT JOIN work_assignments a "
            "ON a.organization_id = r.organization_id AND a.product_id = r.product_id "
            "AND a.assignment_id = r.assignment_id "
            "WHERE r.status = 'active' AND r.expires_at <= %s "
            "AND (a.assignment_id IS NULL OR a.status NOT IN ('claimed', 'uncertain')) "
            "ORDER BY r.expires_at, r.organization_id, r.product_id, r.reservation_id "
            "LIMIT %s FOR UPDATE OF r SKIP LOCKED",
            (now, limit),
        ).fetchall()
        return [_reservation(row) for row in rows]

    def log(
        self, scope: MissionScope, mission_id: str | None, event_type: str, detail: Json
    ) -> None:
        self.connection.execute(
            "INSERT INTO admission_log (organization_id, product_id, mission_id, event_type, "
            "detail) VALUES (%s,%s,%s,%s,%s)",
            (
                *_scope(scope),
                None if mission_id is None else UUID(mission_id),
                event_type,
                Jsonb(detail),
            ),
        )


class PostgresAdmissionStore:
    """One store for mission and admission use cases, so both share a transaction."""

    def __init__(self, database_url: str) -> None:
        self.connections = PostgresStore(database_url)

    @contextmanager
    def transaction(self, read_only: bool = False) -> Generator[AdmissionTransaction]:
        with self.connections.connection() as conn:
            if read_only:
                # A dry run cannot write, even through a defect in the use case.
                conn.execute("SET TRANSACTION READ ONLY")
            yield PostgresAdmissionTransaction(conn)
