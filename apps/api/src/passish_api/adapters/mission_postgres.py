"""PostgreSQL adapter for BC06 missions. Every query carries organization and product.

The application unit of work owns commit and rollback. Mission state is one versioned
document per scoped mission; plan revisions, history, outbox, request replay and inbox
rows are insert-only for the runtime role. A deferred constraint trigger refuses to
commit any mission revision without its history and outbox records.
"""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from passish_api.adapters.postgres import PostgresStore, access
from passish_api.application.mission import (
    InboxKey,
    MissionTransaction,
    PrincipalRequest,
    RequestKey,
    StoredRequest,
)
from passish_api.application.mission_contract import (
    MissionEventRecord,
    decode_event,
    decode_mission,
    decode_result,
    encode_event,
    encode_plan,
    encode_result,
    encode_state,
)
from passish_api.domain.mission import Mission, MissionPlan, MissionRef
from passish_api.domain.registry import Access, Role


def key(ref: MissionRef) -> tuple[UUID, UUID, UUID]:
    return UUID(ref.scope.organization_id), UUID(ref.scope.product_id), UUID(ref.mission_id)


class PostgresMissionTransaction:
    def __init__(self, connection: psycopg.Connection[dict[str, Any]]) -> None:
        self.connection = connection

    def membership(self, principal_id: str, organization_id: UUID) -> Role | None:
        row = self.connection.execute(
            "SELECT role FROM memberships WHERE organization_id = %s AND principal_id = %s",
            (organization_id, principal_id),
        ).fetchone()
        return Role(row["role"]) if row is not None else None

    def access(self, principal_id: str, organization_id: UUID) -> Access | None:
        return access(self.connection, principal_id, organization_id)

    def product_exists(self, organization_id: UUID, product_id: UUID) -> bool:
        return (
            self.connection.execute(
                "SELECT 1 FROM products WHERE organization_id = %s AND id = %s",
                (organization_id, product_id),
            ).fetchone()
            is not None
        )

    def serialize(self, key: str) -> None:
        # Hash collisions only serialize unrelated keys; primary keys still decide.
        self.connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 70150002))", (key,)
        )

    def find_request(self, key: RequestKey) -> StoredRequest | None:
        row = self.connection.execute(
            "SELECT fingerprint, response FROM mission_requests WHERE organization_id = %s "
            "AND product_id = %s AND principal_id = %s AND command = %s AND request_key = %s",
            (key.organization_id, key.product_id, key.principal_id, key.command, key.request_key),
        ).fetchone()
        if row is None:
            return None
        return StoredRequest(row["fingerprint"], decode_result(row["response"]))

    def record_request(self, key: RequestKey, stored: StoredRequest) -> None:
        self.connection.execute(
            "INSERT INTO mission_requests (organization_id, product_id, principal_id, command, "
            "request_key, fingerprint, mission_id, response) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                key.organization_id,
                key.product_id,
                key.principal_id,
                key.command,
                key.request_key,
                stored.fingerprint,
                UUID(stored.result.mission.ref.mission_id),
                Jsonb(encode_result(stored.result)),
            ),
        )

    def principal_request(self, key: RequestKey) -> PrincipalRequest | None:
        row = self.connection.execute(
            "SELECT fingerprint, response FROM principal_requests WHERE organization_id = %s "
            "AND product_id = %s AND principal_id = %s AND command = %s AND request_key = %s",
            (key.organization_id, key.product_id, key.principal_id, key.command, key.request_key),
        ).fetchone()
        return None if row is None else PrincipalRequest(row["fingerprint"], row["response"])

    def reserve_principal_request(self, key: RequestKey, request: PrincipalRequest) -> None:
        self.connection.execute(
            "INSERT INTO principal_requests (organization_id, product_id, principal_id, "
            "command, request_key, fingerprint, response) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (
                key.organization_id,
                key.product_id,
                key.principal_id,
                key.command,
                key.request_key,
                request.fingerprint,
                None if request.response is None else Jsonb(request.response),
            ),
        )

    def consumed(self, key: InboxKey) -> bool:
        return (
            self.connection.execute(
                "SELECT 1 FROM mission_inbox WHERE organization_id = %s AND product_id = %s "
                "AND source = %s AND event_id = %s",
                (key.organization_id, key.product_id, key.source, key.event_id),
            ).fetchone()
            is not None
        )

    def record_consumed(self, key: InboxKey, mission_id: str) -> None:
        self.connection.execute(
            "INSERT INTO mission_inbox (organization_id, product_id, source, event_id, mission_id) "
            "VALUES (%s,%s,%s,%s,%s)",
            (key.organization_id, key.product_id, key.source, key.event_id, UUID(mission_id)),
        )

    def load(self, ref: MissionRef) -> Mission | None:
        # One statement, one READ COMMITTED snapshot: state and plans cannot interleave
        # with another writer's commit.
        row = self.connection.execute(
            "SELECT m.document, COALESCE(jsonb_agg(p.document ORDER BY p.plan_revision) "
            "FILTER (WHERE p.plan_revision IS NOT NULL), '[]'::jsonb) AS plans "
            "FROM missions m LEFT JOIN mission_plans p ON p.organization_id = m.organization_id "
            "AND p.product_id = m.product_id AND p.mission_id = m.mission_id "
            "WHERE m.organization_id = %s AND m.product_id = %s AND m.mission_id = %s "
            "GROUP BY m.organization_id, m.product_id, m.mission_id",
            key(ref),
        ).fetchone()
        if row is None:
            return None
        return decode_mission(ref, row["document"], row["plans"])

    def _append_plans(self, ref: MissionRef, plans: tuple[MissionPlan, ...]) -> None:
        for plan in plans:
            self.connection.execute(
                "INSERT INTO mission_plans (organization_id, product_id, mission_id, "
                "plan_revision, document) VALUES (%s,%s,%s,%s,%s)",
                (*key(ref), plan.revision, Jsonb(encode_plan(plan))),
            )

    def _record(self, event: MissionEventRecord) -> None:
        envelope = encode_event(event)
        self.connection.execute(
            "INSERT INTO mission_history (event_id, organization_id, product_id, mission_id, "
            "revision, event_type, schema_version, envelope) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                event.event_id,
                *key(event.ref),
                event.revision,
                event.event_type,
                envelope["schema_version"],
                Jsonb(envelope),
            ),
        )
        self.connection.execute(
            "INSERT INTO mission_outbox (organization_id, product_id, mission_id, revision) "
            "VALUES (%s,%s,%s,%s)",
            (*key(event.ref), event.revision),
        )

    def add(self, mission: Mission, event: MissionEventRecord) -> None:
        self.connection.execute(
            "INSERT INTO missions (organization_id, product_id, mission_id, document) "
            "VALUES (%s,%s,%s,%s)",
            (*key(mission.ref), Jsonb(encode_state(mission))),
        )
        self._append_plans(mission.ref, mission.plans)
        self._record(event)

    def save(self, mission: Mission, previous: Mission, event: MissionEventRecord) -> bool:
        cursor = self.connection.execute(
            "UPDATE missions SET document = %s WHERE organization_id = %s AND product_id = %s "
            "AND mission_id = %s AND revision = %s",
            (Jsonb(encode_state(mission)), *key(mission.ref), previous.revision),
        )
        if cursor.rowcount != 1:
            return False
        self._append_plans(mission.ref, mission.plans[len(previous.plans) :])
        self._record(event)
        return True

    def history(self, ref: MissionRef, after_revision: int, limit: int) -> list[MissionEventRecord]:
        rows = self.connection.execute(
            "SELECT envelope FROM mission_history WHERE organization_id = %s AND product_id = %s "
            "AND mission_id = %s AND revision > %s "
            "ORDER BY revision LIMIT %s",
            (*key(ref), after_revision, limit),
        ).fetchall()
        return [decode_event(row["envelope"]) for row in rows]


class PostgresMissionStore:
    def __init__(self, database_url: str) -> None:
        self.connections = PostgresStore(database_url)

    @contextmanager
    def transaction(self) -> Generator[MissionTransaction]:
        with self.connections.connection() as conn:
            yield PostgresMissionTransaction(conn)
