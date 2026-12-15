"""PostgreSQL adapter for runtime engine pins, dispatch mappings and outbox consumption.

Extends the admission transaction, so one store serves mission, admission and runtime
use cases. Every scoped query carries organization and product. The relay's reads
across organizations (open dispatches, stop requests, outbox) run as a system process,
like the #44 delivery and expiry sweeps.
"""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from passish_api.adapters.admission_postgres import PostgresAdmissionTransaction
from passish_api.adapters.postgres import PostgresStore
from passish_api.application.runtime import (
    Attempt,
    DispatchMapping,
    DispatchState,
    EngineStatus,
    OutboxEntry,
    decode_attempt,
    encode_attempt,
)
from passish_api.domain.mission import MissionScope

DISPATCH = (
    "SELECT d.attempt, d.state, d.stop_sent, d.engine_status, d.callback "
    "FROM runtime_dispatches d WHERE d.organization_id = %s "
    "AND d.product_id = %s AND d.assignment_id = %s AND d.generation = %s"
)


def _scope(scope: MissionScope) -> tuple[UUID, UUID]:
    return UUID(scope.organization_id), UUID(scope.product_id)


def _mapping(row: dict[str, Any]) -> DispatchMapping:
    status = row["engine_status"]
    return DispatchMapping(
        decode_attempt(row["attempt"]),
        DispatchState(row["state"]),
        row["stop_sent"],
        None if status is None else EngineStatus(status),
        row["callback"],
    )


class PostgresRuntimeTransaction(PostgresAdmissionTransaction):
    def pin_engine(self, scope: MissionScope, mission_id: str, engine: str) -> str:
        self.connection.execute(
            "INSERT INTO runtime_mission_engines (organization_id, product_id, mission_id, "
            "engine) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (*_scope(scope), UUID(mission_id), engine),
        )
        row = self.connection.execute(
            "SELECT engine FROM runtime_mission_engines WHERE organization_id = %s "
            "AND product_id = %s AND mission_id = %s",
            (*_scope(scope), UUID(mission_id)),
        ).fetchone()
        assert row is not None
        return str(row["engine"])

    def add_dispatch(self, mapping: DispatchMapping) -> DispatchMapping:
        attempt = mapping.attempt
        self.connection.execute(
            "INSERT INTO runtime_dispatches (organization_id, product_id, assignment_id, "
            "generation, mission_id, engine, instance_id, attempt) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (organization_id, product_id, assignment_id, generation) DO NOTHING",
            (
                *_scope(attempt.scope),
                UUID(attempt.assignment_id),
                attempt.generation,
                UUID(attempt.mission_id),
                attempt.engine,
                attempt.instance_id,
                Jsonb(encode_attempt(attempt)),
            ),
        )
        stored = self.dispatch(attempt.scope, attempt.assignment_id, attempt.generation)
        assert stored is not None
        return stored

    def dispatch(
        self, scope: MissionScope, assignment_id: str, generation: int
    ) -> DispatchMapping | None:
        row = self.connection.execute(
            DISPATCH, (*_scope(scope), UUID(assignment_id), generation)
        ).fetchone()
        return None if row is None else _mapping(row)

    def save_dispatch(self, mapping: DispatchMapping, previous: DispatchMapping) -> bool:
        attempt = previous.attempt
        status = mapping.engine_status
        cursor = self.connection.execute(
            "UPDATE runtime_dispatches SET state = %s, stop_sent = %s, engine_status = %s, "
            "callback = %s WHERE organization_id = %s AND product_id = %s "
            "AND assignment_id = %s AND generation = %s AND state = %s AND stop_sent = %s",
            (
                mapping.state.value,
                mapping.stop_sent,
                None if status is None else status.value,
                mapping.callback,
                *_scope(attempt.scope),
                UUID(attempt.assignment_id),
                attempt.generation,
                previous.state.value,
                previous.stop_sent,
            ),
        )
        return cursor.rowcount == 1

    def open_dispatches(self, limit: int) -> list[DispatchMapping]:
        # SKIP LOCKED spreads concurrent relays over different mappings.
        rows = self.connection.execute(
            "UPDATE runtime_dispatches d SET observed_at = clock_timestamp() FROM ("
            "SELECT organization_id, product_id, assignment_id, generation "
            "FROM runtime_dispatches WHERE state <> 'settled' "
            "ORDER BY observed_at NULLS FIRST, created_at LIMIT %s FOR UPDATE SKIP LOCKED) s "
            "WHERE d.organization_id = s.organization_id AND d.product_id = s.product_id "
            "AND d.assignment_id = s.assignment_id AND d.generation = s.generation "
            "RETURNING d.attempt, d.state, d.stop_sent, d.engine_status, d.callback",
            (limit,),
        ).fetchall()
        return [_mapping(row) for row in rows]

    def stop_requests(self, limit: int) -> list[DispatchMapping]:
        rows = self.connection.execute(
            "SELECT d.attempt, d.state, d.stop_sent, d.engine_status, d.callback "
            "FROM runtime_dispatches d JOIN work_assignments w "
            "ON w.organization_id = d.organization_id AND w.product_id = d.product_id "
            "AND w.assignment_id = d.assignment_id AND w.generation = d.generation "
            "WHERE d.state = 'started' AND NOT d.stop_sent AND w.status = 'claimed' "
            "AND (w.document->>'stop_requested')::boolean ORDER BY d.created_at LIMIT %s",
            (limit,),
        ).fetchall()
        return [_mapping(row) for row in rows]

    def claim_send(self, mapping: DispatchMapping, now: datetime, until: datetime) -> str | None:
        attempt = mapping.attempt
        token = uuid4()
        cursor = self.connection.execute(
            "UPDATE runtime_dispatches SET send_until = %s, send_token = %s "
            "WHERE organization_id = %s AND product_id = %s AND assignment_id = %s "
            "AND generation = %s AND state = 'intended' "
            "AND (send_until IS NULL OR send_until <= %s)",
            (
                until,
                token,
                *_scope(attempt.scope),
                UUID(attempt.assignment_id),
                attempt.generation,
                now,
            ),
        )
        return str(token) if cursor.rowcount == 1 else None

    def release_send(self, mapping: DispatchMapping, token: str) -> None:
        attempt = mapping.attempt
        self.connection.execute(
            "UPDATE runtime_dispatches SET send_until = NULL WHERE organization_id = %s "
            "AND product_id = %s AND assignment_id = %s AND generation = %s "
            "AND state = 'intended' AND send_token = %s",
            (*_scope(attempt.scope), UUID(attempt.assignment_id), attempt.generation, UUID(token)),
        )

    def intent_exists(self, scope: MissionScope, operation_key: str) -> bool:
        row = self.connection.execute(
            "SELECT 1 FROM runtime_submission_intents WHERE organization_id = %s "
            "AND product_id = %s AND operation_key = %s",
            (*_scope(scope), operation_key),
        ).fetchone()
        return row is not None

    def record_intent(self, attempt: Attempt) -> bool:
        cursor = self.connection.execute(
            "INSERT INTO runtime_submission_intents (organization_id, product_id, "
            "operation_key, assignment_id, generation, instance_id) "
            "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (
                *_scope(attempt.scope),
                attempt.operation_key,
                UUID(attempt.assignment_id),
                attempt.generation,
                attempt.instance_id,
            ),
        )
        return cursor.rowcount == 1

    def outbox_pending(self, consumer: str, limit: int) -> list[OutboxEntry]:
        rows = self.connection.execute(
            "SELECT o.position, o.organization_id, o.product_id, o.mission_id, o.revision "
            "FROM mission_outbox o WHERE NOT EXISTS (SELECT 1 FROM mission_outbox_acks a "
            "WHERE a.consumer = %s AND a.position = o.position) ORDER BY o.position LIMIT %s",
            (consumer, limit),
        ).fetchall()
        return [
            OutboxEntry(
                row["position"],
                MissionScope(str(row["organization_id"]), str(row["product_id"])),
                str(row["mission_id"]),
                row["revision"],
            )
            for row in rows
        ]

    def acknowledge(self, consumer: str, entry: OutboxEntry, outcome: str) -> bool:
        cursor = self.connection.execute(
            "INSERT INTO mission_outbox_acks (consumer, position, outcome) VALUES (%s,%s,%s) "
            "ON CONFLICT DO NOTHING",
            (consumer, entry.position, outcome),
        )
        return cursor.rowcount == 1


class PostgresRuntimeStore:
    """Serves mission, admission and runtime use cases over one connection pool."""

    def __init__(self, database_url: str) -> None:
        self.connections = PostgresStore(database_url)

    @contextmanager
    def transaction(self, read_only: bool = False) -> Generator[PostgresRuntimeTransaction]:
        with self.connections.connection() as conn:
            if read_only:
                conn.execute("SET TRANSACTION READ ONLY")
            yield PostgresRuntimeTransaction(conn)
