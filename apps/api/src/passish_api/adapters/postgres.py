"""PostgreSQL registry adapter. Repositories never commit; the UoW does."""

import json
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from passish_api.application.registration_contract import (
    ContractError,
    RegisteredPayload,
    Registration,
    RegistryHistory,
    RenamedPayload,
)
from passish_api.application.registry import RegistryRecord, RegistryTransaction
from passish_api.domain.registry import Access, EntityKind, ErrorCode, Role

SCHEMA_REVISION = "0009_dispatch_submission"
TABLES = {
    EntityKind.ORGANIZATION: "organizations",
    EntityKind.PRODUCT: "products",
    EntityKind.SYSTEM: "systems",
    EntityKind.ENVIRONMENT: "environments",
}


def record(kind: EntityKind, row: dict[str, Any]) -> RegistryRecord:
    identity = row["id"]
    return RegistryRecord(
        identity,
        identity if kind == EntityKind.ORGANIZATION else row["organization_id"],
        identity if kind == EntityKind.PRODUCT else row.get("product_id"),
        kind,
        row["key"],
        row["display_name"],
        row["revision"],
    )


ACCESS = (
    "SELECT m.organization_id, m.role, COALESCE(array_agg(g.product_id ORDER BY g.product_id) "
    "FILTER (WHERE g.product_id IS NOT NULL), '{}') AS products "
    "FROM memberships m LEFT JOIN membership_products g "
    "ON g.organization_id = m.organization_id AND g.principal_id = m.principal_id "
    "AND g.role = m.role WHERE m.principal_id = %s "
    "AND (%s::uuid IS NULL OR m.organization_id = %s) "
    "GROUP BY m.organization_id, m.role ORDER BY m.organization_id"
)


def accesses(
    connection: psycopg.Connection[dict[str, Any]],
    principal_id: str,
    organization_id: UUID | None = None,
) -> list[tuple[UUID, Access]]:
    """Each membership with its product grants, read in one statement."""

    rows = connection.execute(ACCESS, (principal_id, organization_id, organization_id)).fetchall()
    return [(r["organization_id"], Access(Role(r["role"]), frozenset(r["products"]))) for r in rows]


def access(
    connection: psycopg.Connection[dict[str, Any]], principal_id: str, organization_id: UUID
) -> Access | None:
    found = accesses(connection, principal_id, organization_id)
    return found[0][1] if found else None


def predicate(
    kind: EntityKind,
    organization_id: UUID,
    product_id: UUID | None,
) -> tuple[sql.Composable, list[object]]:
    if kind == EntityKind.ORGANIZATION:
        return sql.SQL("id = %s"), [organization_id]
    clause = sql.SQL("organization_id = %s")
    values: list[object] = [organization_id]
    if kind in (EntityKind.SYSTEM, EntityKind.ENVIRONMENT):
        clause += sql.SQL(" AND product_id = %s")
        values.append(product_id)
    return clause, values


class PostgresTransaction:
    def __init__(self, connection: psycopg.Connection[dict[str, Any]]) -> None:
        self.connection = connection

    def memberships(self, principal_id: str) -> list[tuple[UUID, Access]]:
        return accesses(self.connection, principal_id)

    def access(self, principal_id: str, organization_id: UUID) -> Access | None:
        return access(self.connection, principal_id, organization_id)

    def add_owner(self, principal_id: str, organization_id: UUID) -> None:
        self.connection.execute(
            "INSERT INTO memberships (organization_id, principal_id, role) "
            "VALUES (%s, %s, 'owner')",
            (organization_id, principal_id),
        )

    def insert(
        self,
        kind: EntityKind,
        organization_id: UUID,
        product_id: UUID | None,
        command: Registration,
    ) -> RegistryRecord:
        identity = organization_id if kind == EntityKind.ORGANIZATION else uuid4()
        columns = ["id", "key", "display_name"]
        values: list[object] = [identity, command.key, command.display_name]
        if kind != EntityKind.ORGANIZATION:
            columns.append("organization_id")
            values.append(organization_id)
        if kind in (EntityKind.SYSTEM, EntityKind.ENVIRONMENT):
            columns.append("product_id")
            values.append(product_id)
        query = sql.SQL(
            "INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING RETURNING *"
        ).format(
            sql.Identifier(TABLES[kind]),
            sql.SQL(", ").join(map(sql.Identifier, columns)),
            sql.SQL(", ").join(sql.Placeholder() for _ in values),
        )
        row = self.connection.execute(query, values).fetchone()
        if row is not None:
            return record(kind, row)
        # A conflicting insert committed before this statement can observe it.
        clause, scope = predicate(kind, organization_id, product_id)
        details: dict[str, object] = {}
        if kind != EntityKind.ORGANIZATION:
            existing = self.connection.execute(
                sql.SQL("SELECT id FROM {} WHERE {} AND key = %s").format(
                    sql.Identifier(TABLES[kind]),
                    clause,
                ),
                [*scope, command.key],
            ).fetchone()
            if existing is not None:
                details["existing_id"] = str(existing["id"])
        # Global organization collisions never disclose another tenant's identity.
        raise ContractError(ErrorCode.DUPLICATE_KEY, details)

    def get(
        self,
        kind: EntityKind,
        organization_id: UUID,
        product_id: UUID | None,
        entity_id: UUID,
    ) -> RegistryRecord:
        clause, values = predicate(kind, organization_id, product_id)
        row = self.connection.execute(
            sql.SQL("SELECT * FROM {} WHERE {} AND id = %s").format(
                sql.Identifier(TABLES[kind]),
                clause,
            ),
            [*values, entity_id],
        ).fetchone()
        if row is None:
            raise ContractError(ErrorCode.NOT_FOUND)
        return record(kind, row)

    def rename(
        self,
        kind: EntityKind,
        organization_id: UUID,
        product_id: UUID | None,
        entity_id: UUID,
        display_name: str,
        expected_revision: int,
    ) -> RegistryRecord:
        clause, values = predicate(kind, organization_id, product_id)
        row = self.connection.execute(
            sql.SQL(
                "UPDATE {} SET display_name = %s, revision = revision + 1 "
                "WHERE {} AND id = %s AND revision = %s RETURNING *"
            ).format(
                sql.Identifier(TABLES[kind]),
                clause,
            ),
            [display_name, *values, entity_id, expected_revision],
        ).fetchone()
        if row is not None:
            return record(kind, row)
        current = self.get(kind, organization_id, product_id, entity_id)
        raise ContractError(ErrorCode.STALE_REVISION, {"current_revision": current.revision})

    def list_records(
        self,
        kind: EntityKind,
        organization_id: UUID | None,
        product_id: UUID | None,
        principal_id: str,
        after: str | None,
        limit: int,
        products: frozenset[UUID] | None = None,
    ) -> list[RegistryRecord]:
        if kind == EntityKind.ORGANIZATION:
            query = sql.SQL(
                "SELECT t.* FROM organizations t JOIN memberships m "
                "ON m.organization_id = t.id WHERE m.principal_id = %s"
            )
            values: list[object] = [principal_id]
        else:
            assert organization_id is not None
            clause, values = predicate(kind, organization_id, product_id)
            query = sql.SQL("SELECT * FROM {} t WHERE {}").format(
                sql.Identifier(TABLES[kind]),
                clause,
            )
            if products is not None:
                # A restricted reader lists only granted products, before paging.
                query += sql.SQL(" AND t.id = ANY(%s::uuid[])")
                values.append(sorted(products))
        if after is not None:
            query += sql.SQL(" AND t.id > %s")
            values.append(UUID(after))
        query += sql.SQL(" ORDER BY t.id LIMIT %s")
        return [
            record(kind, r) for r in self.connection.execute(query, [*values, limit]).fetchall()
        ]

    def append_history(self, event: RegistryHistory) -> None:
        data = json.loads(json.dumps(asdict(event), default=str))
        self.connection.execute(
            "INSERT INTO registry_history (event_id, organization_id, product_id, entity_id, "
            "entity_kind, revision, actor_id, request_id, occurred_at, recorded_at, payload, "
            "schema_version, event_type) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                event.event_id,
                event.organization_id,
                event.product_id,
                event.entity_id,
                event.entity_kind.value,
                event.revision,
                event.actor_id,
                event.request_id,
                event.occurred_at,
                event.recorded_at,
                Jsonb(data["payload"]),
                event.schema_version,
                event.event_type,
            ),
        )

    def list_history(
        self,
        organization_id: UUID,
        product_id: UUID,
        after: str | None,
        limit: int,
    ) -> list[RegistryHistory]:
        query = "SELECT * FROM registry_history WHERE organization_id = %s AND product_id = %s"
        values: list[object] = [organization_id, product_id]
        if after is not None:
            timestamp, identity = after.split("|", 1)
            query += " AND (recorded_at, event_id) > (%s::timestamptz, %s)"
            values.extend([timestamp, UUID(identity)])
        query += " ORDER BY recorded_at, event_id LIMIT %s"
        result = []
        for r in self.connection.execute(query, [*values, limit]).fetchall():
            payload = r["payload"]
            value = (
                RegisteredPayload(payload["key"], payload["display_name"])
                if payload["action"] == "registered"
                else RenamedPayload(payload["old_display_name"], payload["new_display_name"])
            )
            result.append(
                RegistryHistory(
                    r["event_id"],
                    r["organization_id"],
                    r["product_id"],
                    r["entity_id"],
                    EntityKind(r["entity_kind"]),
                    r["revision"],
                    r["actor_id"],
                    r["request_id"],
                    r["occurred_at"].astimezone(UTC).isoformat().replace("+00:00", "Z"),
                    r["recorded_at"].astimezone(UTC).isoformat().replace("+00:00", "Z"),
                    value,
                )
            )
        return result


class PostgresStore:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    @contextmanager
    def connection(self) -> Generator[psycopg.Connection[dict[str, Any]]]:
        """One bounded transaction; commits only when the caller's block succeeds."""

        try:
            with psycopg.Connection[dict[str, Any]].connect(
                self.database_url, connect_timeout=3, row_factory=dict_row
            ) as conn:
                conn.execute("SET LOCAL statement_timeout = '3000ms'")
                conn.execute("SET LOCAL lock_timeout = '2500ms'")
                yield conn
        except psycopg.Error:
            # Includes failed commit: callers must reconcile before retrying.
            raise ContractError(ErrorCode.UNAVAILABLE, {"retryable": True}) from None

    @contextmanager
    def transaction(self) -> Generator[RegistryTransaction]:
        with self.connection() as conn:
            yield PostgresTransaction(conn)

    def ready(self) -> bool:
        try:
            with psycopg.connect(self.database_url, connect_timeout=2) as conn:
                conn.execute("SET LOCAL statement_timeout = '1000ms'")
                rows = conn.execute("SELECT version_num FROM alembic_version").fetchall()
                return rows == [(SCHEMA_REVISION,)]
        except psycopg.Error:
            return False
