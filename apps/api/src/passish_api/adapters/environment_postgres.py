"""PostgreSQL adapter for BC11 environment leases and their history (#49).

Every scoped query carries organization and product. Lease updates compare-and-swap
on the previous document. The schema keeps generations advancing by one per
environment, allows one unreleased lease per environment and makes released leases
final. The due-lease sweep reads across organizations as a system process.
"""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from passish_api.adapters.postgres import PostgresStore
from passish_api.application.admission import Scoped
from passish_api.application.environment import decode_lease, encode_lease
from passish_api.application.mission_contract import Json
from passish_api.domain.environment import EnvironmentLease, LeaseState
from passish_api.domain.mission import MissionScope

CURRENT = (
    "SELECT document FROM environment_leases WHERE organization_id = %s "
    "AND product_id = %s AND environment_id = %s ORDER BY generation DESC LIMIT 1"
)
CURRENT_FOR_UPDATE = CURRENT + " FOR UPDATE"
LEASE = (
    "SELECT document FROM environment_leases WHERE organization_id = %s "
    "AND product_id = %s AND lease_id = %s"
)
LEASE_FOR_UPDATE = LEASE + " FOR UPDATE"


def _scope(scope: MissionScope) -> tuple[UUID, UUID]:
    return UUID(scope.organization_id), UUID(scope.product_id)


def _retry_at(lease: EnvironmentLease) -> datetime | None:
    return None if lease.orphan is None else lease.orphan.retry_at


class PostgresEnvironmentTransaction:
    def __init__(self, connection: psycopg.Connection[Any]) -> None:
        self.connection = connection

    def environment_exists(self, scope: MissionScope, environment_id: str) -> bool:
        row = self.connection.execute(
            "SELECT 1 FROM environments WHERE organization_id = %s AND product_id = %s AND id = %s",
            (*_scope(scope), UUID(environment_id)),
        ).fetchone()
        return row is not None

    def current_lease(
        self, scope: MissionScope, environment_id: str, lock: bool
    ) -> EnvironmentLease | None:
        row = self.connection.execute(
            CURRENT_FOR_UPDATE if lock else CURRENT,
            (*_scope(scope), UUID(environment_id)),
        ).fetchone()
        return None if row is None else decode_lease(row["document"])

    def lease(self, scope: MissionScope, lease_id: str, lock: bool) -> EnvironmentLease | None:
        row = self.connection.execute(
            LEASE_FOR_UPDATE if lock else LEASE,
            (*_scope(scope), UUID(lease_id)),
        ).fetchone()
        return None if row is None else decode_lease(row["document"])

    def mission_leases(
        self, scope: MissionScope, environment_id: str, mission_id: str
    ) -> list[EnvironmentLease]:
        rows = self.connection.execute(
            "SELECT document FROM environment_leases WHERE organization_id = %s "
            "AND product_id = %s AND environment_id = %s AND mission_id = %s "
            "ORDER BY generation DESC",
            (*_scope(scope), UUID(environment_id), UUID(mission_id)),
        ).fetchall()
        return [decode_lease(row["document"]) for row in rows]

    def put_lease(
        self, scope: MissionScope, lease: EnvironmentLease, previous: EnvironmentLease | None
    ) -> bool:
        document = Jsonb(encode_lease(lease))
        if previous is None:
            try:
                with self.connection.transaction():
                    self.connection.execute(
                        "INSERT INTO environment_leases (organization_id, product_id, lease_id, "
                        "environment_id, mission_id, generation, state, expires_at, retry_at, "
                        "document) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (
                            *_scope(scope),
                            UUID(lease.lease_id),
                            UUID(lease.environment_id),
                            UUID(lease.mission_id),
                            lease.generation,
                            lease.state.value,
                            lease.expires_at,
                            _retry_at(lease),
                            document,
                        ),
                    )
            except psycopg.errors.UniqueViolation:
                return False
            return True
        if (lease.lease_id, lease.generation) != (previous.lease_id, previous.generation):
            raise ValueError("a lease keeps its identity and generation")
        updated = self.connection.execute(
            "UPDATE environment_leases SET state = %s, expires_at = %s, retry_at = %s, "
            "document = %s WHERE organization_id = %s AND product_id = %s AND lease_id = %s "
            "AND document = %s",
            (
                lease.state.value,
                lease.expires_at,
                _retry_at(lease),
                document,
                *_scope(scope),
                UUID(lease.lease_id),
                Jsonb(encode_lease(previous)),
            ),
        )
        return updated.rowcount == 1

    def due(self, now: datetime, limit: int) -> list[Scoped[EnvironmentLease]]:
        rows = self.connection.execute(
            "(SELECT organization_id, product_id, document FROM environment_leases "
            " WHERE state IN ('provisioning', 'ready') AND expires_at <= %s "
            " ORDER BY expires_at LIMIT %s) "
            "UNION ALL (SELECT organization_id, product_id, document FROM environment_leases "
            " WHERE state = 'releasing' ORDER BY expires_at LIMIT %s) "
            "UNION ALL (SELECT organization_id, product_id, document FROM environment_leases "
            " WHERE state = 'orphaned' AND retry_at <= %s ORDER BY retry_at LIMIT %s)",
            (now, limit, limit, now, limit),
        ).fetchall()
        items = [
            Scoped(
                MissionScope(str(row["organization_id"]), str(row["product_id"])),
                decode_lease(row["document"]),
            )
            for row in rows
        ]
        return items[:limit]

    def orphans(self, scope: MissionScope) -> list[EnvironmentLease]:
        rows = self.connection.execute(
            "SELECT document FROM environment_leases WHERE organization_id = %s "
            "AND product_id = %s AND state = %s ORDER BY retry_at, lease_id",
            (*_scope(scope), LeaseState.ORPHANED.value),
        ).fetchall()
        return [decode_lease(row["document"]) for row in rows]

    def log(
        self, scope: MissionScope, lease: EnvironmentLease, event_type: str, detail: Json
    ) -> None:
        self.connection.execute(
            "INSERT INTO environment_log (organization_id, product_id, environment_id, lease_id, "
            "generation, event_type, detail) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (
                *_scope(scope),
                UUID(lease.environment_id),
                UUID(lease.lease_id),
                lease.generation,
                event_type,
                Jsonb(detail),
            ),
        )


class PostgresEnvironmentStore:
    def __init__(self, database_url: str) -> None:
        self.connections = PostgresStore(database_url)

    @contextmanager
    def transaction(self) -> Generator[PostgresEnvironmentTransaction]:
        with self.connections.connection() as conn:
            yield PostgresEnvironmentTransaction(conn)
