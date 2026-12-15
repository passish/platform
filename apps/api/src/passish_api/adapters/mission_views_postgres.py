"""Read-only PostgreSQL projections for scoped mission views (#47).

Every query is constrained by the organization and product the application has
already authorized. The store also serves mission, admission, runtime and
recovery use cases, so a transport composes one store over one pool.
"""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from passish_api.adapters.admission_postgres import _reservation, _scope
from passish_api.adapters.mission_postgres import key
from passish_api.adapters.postgres import PostgresStore
from passish_api.adapters.runtime_postgres import PostgresRuntimeTransaction
from passish_api.application.admission import Readiness, ReservationRecord
from passish_api.application.admission_contract import decode_assignment, decode_policy
from passish_api.application.mission_api import ActivityEntry, QueueItem, RoundView
from passish_api.application.mission_contract import decode_mission
from passish_api.domain.admission import Policy
from passish_api.domain.mission import Mission, MissionRef, MissionScope, MissionState

MISSIONS = (
    "SELECT m.mission_id, m.document, COALESCE(jsonb_agg(p.document ORDER BY p.plan_revision) "
    "FILTER (WHERE p.plan_revision IS NOT NULL), '[]'::jsonb) AS plans, "
    "(m.document->>'created_at')::timestamptz AS created_at "
    "FROM missions m LEFT JOIN mission_plans p ON p.organization_id = m.organization_id "
    "AND p.product_id = m.product_id AND p.mission_id = m.mission_id "
    "WHERE m.organization_id = %s AND m.product_id = %s "
    "AND (cardinality(%s::text[]) = 0 OR m.state = ANY(%s::text[])) "
    "AND (%s::timestamptz IS NULL OR ((m.document->>'created_at')::timestamptz, m.mission_id) "
    "> (%s::timestamptz, %s::uuid)) "
    "GROUP BY m.organization_id, m.product_id, m.mission_id "
    "ORDER BY created_at, m.mission_id LIMIT %s"
)


class PostgresMissionViewTransaction(PostgresRuntimeTransaction):
    def missions(
        self,
        scope: MissionScope,
        states: frozenset[MissionState],
        after: tuple[datetime, str] | None,
        limit: int,
    ) -> list[Mission]:
        wanted = sorted(state.value for state in states)
        at, identity = after if after is not None else (None, None)
        rows = self.connection.execute(
            MISSIONS, (*_scope(scope), wanted, wanted, at, at, identity, limit)
        ).fetchall()
        return [
            decode_mission(MissionRef(scope, str(row["mission_id"])), row["document"], row["plans"])
            for row in rows
        ]

    def open_assignments(
        self, scope: MissionScope, after: tuple[datetime, str] | None, limit: int
    ) -> list[QueueItem]:
        at, identity = after if after is not None else (None, None)
        rows = self.connection.execute(
            "SELECT a.document, m.state FROM work_assignments a JOIN missions m "
            "ON m.organization_id = a.organization_id AND m.product_id = a.product_id "
            "AND m.mission_id = a.mission_id "
            "WHERE a.organization_id = %s AND a.product_id = %s "
            "AND a.status IN ('eligible', 'claimed', 'uncertain') "
            "AND (%s::timestamptz IS NULL OR (a.enqueued_at, a.assignment_id) "
            "> (%s::timestamptz, %s::uuid)) "
            "ORDER BY a.enqueued_at, a.assignment_id LIMIT %s",
            (*_scope(scope), at, at, identity, limit),
        ).fetchall()
        return [
            QueueItem(decode_assignment(row["document"]), MissionState(row["state"]))
            for row in rows
        ]

    def mission_reservations(self, ref: MissionRef) -> list[ReservationRecord]:
        rows = self.connection.execute(
            "SELECT * FROM reservations WHERE organization_id = %s AND product_id = %s "
            "AND mission_id = %s AND status = 'active' ORDER BY reservation_id",
            key(ref),
        ).fetchall()
        return [_reservation(row) for row in rows]

    def recovery_rounds(self, ref: MissionRef) -> list[RoundView]:
        rows = self.connection.execute(
            "SELECT * FROM recovery_rounds WHERE organization_id = %s AND product_id = %s "
            "AND mission_id = %s ORDER BY started_at, round_id",
            key(ref),
        ).fetchall()
        return [_round(row) for row in rows]

    def activity(self, ref: MissionRef, after: int, limit: int) -> list[ActivityEntry]:
        rows = self.connection.execute(
            "SELECT position, event_type, detail, recorded_at FROM admission_log "
            "WHERE organization_id = %s AND product_id = %s AND mission_id = %s "
            "AND position > %s ORDER BY position LIMIT %s",
            (*key(ref), after, limit),
        ).fetchall()
        return [
            ActivityEntry(row["position"], row["event_type"], row["detail"], row["recorded_at"])
            for row in rows
        ]

    def policies(self, scope: MissionScope) -> list[Policy]:
        rows = self.connection.execute(
            "SELECT document FROM mission_policies WHERE organization_id = %s "
            "AND product_id = %s ORDER BY policy_id",
            _scope(scope),
        ).fetchall()
        return [decode_policy(row["document"]) for row in rows]

    def readiness_all(self, scope: MissionScope) -> list[Readiness]:
        rows = self.connection.execute(
            "SELECT * FROM environment_readiness WHERE organization_id = %s AND product_id = %s "
            "ORDER BY environment_id",
            _scope(scope),
        ).fetchall()
        return [
            Readiness(
                str(row["environment_id"]),
                row["target_revision"],
                row["fingerprint"],
                row["ready"],
                row["valid_until"],
            )
            for row in rows
        ]


def _round(row: dict[str, Any]) -> RoundView:
    return RoundView(
        str(row["round_id"]),
        str(row["assignment_id"]),
        row["generation"],
        row["operation_key"],
        row["reconciler"],
        row["started_at"],
        row["finished_at"],
        row["result"],
        row["fenced_through"],
        row["proof"],
        row["decision"],
        row["detail"],
    )


class PostgresMissionApiStore:
    """One pool for mission, admission, runtime, recovery and view use cases."""

    def __init__(self, database_url: str) -> None:
        self.connections = PostgresStore(database_url)

    def ready(self) -> bool:
        return self.connections.ready()

    @contextmanager
    def transaction(self, read_only: bool = False) -> Generator[PostgresMissionViewTransaction]:
        with self.connections.connection() as conn:
            if read_only:
                conn.execute("SET TRANSACTION READ ONLY")
            yield PostgresMissionViewTransaction(conn)


__all__ = ["PostgresMissionApiStore", "PostgresMissionViewTransaction"]
