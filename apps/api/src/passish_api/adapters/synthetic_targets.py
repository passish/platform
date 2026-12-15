"""Deterministic synthetic shop and booking targets for the local runtime (#70).

The targets keep their own records in a dedicated PostgreSQL database that the local
operator owns, separate from Passish mission state. Every record is scoped by
organization and product and keyed by the attempt's ``operation_key`` exactly as
admission derived it, so retries share a key and a new plan revision does not.

* ``submissions`` records every submission that reached the target, so a blind
  resubmission is visible even where the target refuses its effect.
* ``effects`` records committed business effects (an order, a booking, seeded data).
  A fencing target (the shop) accepts one effect per key and refuses generations it
  fenced during reconciliation. A lookup-only target (booking) accepts what arrives.
* ``release_events`` is the trusted local event source for policy occurrences, with
  per-consumer offsets in ``event_offsets``.
* ``faults`` arms one controlled fault for a product and task. It is consumed in the
  same transaction as the effect it follows, so it fires exactly once.
* ``environments`` lists the synthetic resources provisioned for an environment
  lease; the inventory reads it independently of the lease record.

Nothing here contacts a real system, a network service or a model. It is a local
development and acceptance target, not a production adapter.
"""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import datetime
from enum import StrEnum
from typing import Any, LiteralString

import psycopg
from psycopg.rows import dict_row

from passish_api.application.environment import (
    Probe,
    ProvisioningFailed,
    ResourceIdentity,
    WriteTicket,
)
from passish_api.application.local_runtime import ReleaseEvent
from passish_api.application.recovery import Operation, TargetFinding
from passish_api.application.runtime import Attempt, TargetUncertain
from passish_api.domain.mission import MissionScope, Reconciliation

SCHEMA: tuple[LiteralString, ...] = (
    """CREATE TABLE IF NOT EXISTS targets (
        organization_id uuid NOT NULL, product_id uuid NOT NULL,
        name text NOT NULL CHECK (name ~ '^[a-z][a-z0-9-]{0,62}$'),
        fencing boolean NOT NULL,
        target_revision text NOT NULL CHECK (char_length(target_revision) BETWEEN 1 AND 100),
        PRIMARY KEY (organization_id, product_id))""",
    """CREATE TABLE IF NOT EXISTS submissions (
        position bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        organization_id uuid NOT NULL, product_id uuid NOT NULL,
        operation_key text NOT NULL, task_id text NOT NULL, generation integer NOT NULL,
        submitted_at timestamptz NOT NULL DEFAULT clock_timestamp())""",
    """CREATE TABLE IF NOT EXISTS effects (
        position bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        organization_id uuid NOT NULL, product_id uuid NOT NULL,
        operation_key text NOT NULL, task_id text NOT NULL, generation integer NOT NULL,
        fenced boolean NOT NULL,
        committed_at timestamptz NOT NULL DEFAULT clock_timestamp())""",
    """CREATE UNIQUE INDEX IF NOT EXISTS effects_fenced_once
        ON effects (organization_id, product_id, operation_key) WHERE fenced""",
    """CREATE TABLE IF NOT EXISTS fences (
        organization_id uuid NOT NULL, product_id uuid NOT NULL, operation_key text NOT NULL,
        through integer NOT NULL, PRIMARY KEY (organization_id, product_id, operation_key))""",
    """CREATE TABLE IF NOT EXISTS release_events (
        position bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        organization_id uuid NOT NULL, product_id uuid NOT NULL,
        target_revision text NOT NULL,
        observed_at timestamptz NOT NULL DEFAULT clock_timestamp())""",
    """CREATE TABLE IF NOT EXISTS event_offsets (
        consumer text PRIMARY KEY CHECK (consumer ~ '^[a-z][a-z0-9-]{0,62}$'),
        position bigint NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS faults (
        fault_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        organization_id uuid NOT NULL, product_id uuid NOT NULL,
        task_id text NOT NULL, mode text NOT NULL CHECK (mode IN ('lose-response',
        'exit-after-commit')),
        armed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        consumed_at timestamptz, operation_key text)""",
    """CREATE TABLE IF NOT EXISTS environments (
        organization_id uuid NOT NULL, product_id uuid NOT NULL, environment_id uuid NOT NULL,
        lease_id uuid NOT NULL, generation integer NOT NULL,
        provisioned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY (organization_id, product_id, lease_id, generation))""",
)
WORKER_LOCK = "passish-local-runtime-worker"
DATASET_REVISION = "synthetic-v1"


class FaultMode(StrEnum):
    LOSE_RESPONSE = "lose-response"
    EXIT_AFTER_COMMIT = "exit-after-commit"


class InterruptAfterCommit(Exception):  # noqa: N818 - a controlled fault, not an error.
    """Armed ``exit-after-commit`` fault: the effect committed, the process must stop now."""


class WorkerLockHeld(Exception):
    """Another local worker holds the runtime lock."""


def task_of(operation_key: str) -> str:
    """The task segment of ``{mission_id}:{plan_revision}:{task_id}``."""

    return operation_key.rsplit(":", 1)[-1]


class SyntheticTargets:
    """All synthetic target roles over one dedicated target database.

    Implements ``EffectTarget`` and ``RecoveryTarget`` (BC12), ``EffectLedger`` and
    ``ReleaseEvents`` (local runtime) and ``Provisioner`` and ``Inventory`` (BC11).
    """

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    @contextmanager
    def _connect(self) -> Generator[psycopg.Connection[dict[str, Any]]]:
        with psycopg.Connection[dict[str, Any]].connect(
            self.database_url, row_factory=dict_row, connect_timeout=5
        ) as connection:
            connection.execute("SET statement_timeout = '5s'")
            connection.execute("SET lock_timeout = '5s'")
            yield connection

    # -- setup --------------------------------------------------------------------------------

    def install(self) -> None:
        with self._connect() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(hashtext('passish-target-schema'))")
            for statement in SCHEMA:
                connection.execute(statement)

    def register(self, scope: MissionScope, name: str, fencing: bool, target_revision: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO targets (organization_id, product_id, name, fencing, "
                "target_revision) VALUES (%s,%s,%s,%s,%s)",
                (scope.organization_id, scope.product_id, name, fencing, target_revision),
            )

    def _target(
        self, connection: psycopg.Connection[dict[str, Any]], scope: MissionScope
    ) -> dict[str, Any]:
        row = connection.execute(
            "SELECT fencing, target_revision FROM targets "
            "WHERE organization_id = %s AND product_id = %s",
            (scope.organization_id, scope.product_id),
        ).fetchone()
        if row is None:
            raise TargetUncertain("no synthetic target for this product")
        return row

    @staticmethod
    def _serialize(
        connection: psycopg.Connection[dict[str, Any]], scope: MissionScope, key: str
    ) -> None:
        material = f"{scope.organization_id}|{scope.product_id}|{key}"
        connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (material,))

    @contextmanager
    def worker_lock(self) -> Generator[None]:
        """Hold the single-worker lock for the life of the block, on its own session."""

        with psycopg.connect(self.database_url, autocommit=True, connect_timeout=5) as connection:
            row = connection.execute(
                "SELECT pg_try_advisory_lock(hashtext(%s))", (WORKER_LOCK,)
            ).fetchone()
            if row is None or row[0] is not True:
                raise WorkerLockHeld("another local worker is running")
            try:
                yield
            finally:
                connection.execute("SELECT pg_advisory_unlock(hashtext(%s))", (WORKER_LOCK,))

    # -- EffectTarget (BC12 executor) --------------------------------------------------------

    def lookup(self, attempt: Attempt) -> bool:
        try:
            with self._connect() as connection:
                return self._present(connection, attempt.scope, attempt.operation_key)
        except psycopg.Error as error:
            raise TargetUncertain(type(error).__name__) from None

    @staticmethod
    def _present(
        connection: psycopg.Connection[dict[str, Any]], scope: MissionScope, key: str
    ) -> bool:
        row = connection.execute(
            "SELECT 1 FROM effects WHERE organization_id = %s AND product_id = %s "
            "AND operation_key = %s LIMIT 1",
            (scope.organization_id, scope.product_id, key),
        ).fetchone()
        return row is not None

    def submit(self, attempt: Attempt) -> None:
        scope, key = attempt.scope, attempt.operation_key
        values = (scope.organization_id, scope.product_id, key, task_of(key), attempt.generation)
        fault: str | None = None
        try:
            with self._connect() as connection:
                fencing = bool(self._target(connection, scope)["fencing"])
                connection.execute(
                    "INSERT INTO submissions (organization_id, product_id, operation_key, "
                    "task_id, generation) VALUES (%s,%s,%s,%s,%s)",
                    values,
                )
                connection.commit()
                self._serialize(connection, scope, key)
                if fencing:
                    fence = connection.execute(
                        "SELECT through FROM fences WHERE organization_id = %s "
                        "AND product_id = %s AND operation_key = %s",
                        values[:3],
                    ).fetchone()
                    if fence is not None and fence["through"] >= attempt.generation:
                        raise TargetUncertain("fenced generation refused")
                try:
                    connection.execute(
                        "INSERT INTO effects (organization_id, product_id, operation_key, "
                        "task_id, generation, fenced) VALUES (%s,%s,%s,%s,%s,%s)",
                        (*values, fencing),
                    )
                except psycopg.errors.UniqueViolation:
                    raise TargetUncertain("refused duplicate effect") from None
                row = connection.execute(
                    "UPDATE faults SET consumed_at = clock_timestamp(), operation_key = %s "
                    "WHERE fault_id = (SELECT fault_id FROM faults WHERE organization_id = %s "
                    "AND product_id = %s AND task_id = %s AND consumed_at IS NULL "
                    "ORDER BY fault_id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING mode",
                    (key, scope.organization_id, scope.product_id, task_of(key)),
                ).fetchone()
                fault = None if row is None else str(row["mode"])
                connection.commit()
        except psycopg.Error as error:
            raise TargetUncertain(type(error).__name__) from None
        if fault == FaultMode.LOSE_RESPONSE:
            raise TargetUncertain("response lost after commit")
        if fault == FaultMode.EXIT_AFTER_COMMIT:
            raise InterruptAfterCommit(key)

    # -- RecoveryTarget (BC12 reconciliation) ------------------------------------------------

    def reconcile(self, operation: Operation) -> TargetFinding:
        """Fence first where supported, then look up; never creates an effect."""

        scope, key = operation.scope, operation.operation_key
        try:
            with self._connect() as connection:
                fencing = bool(self._target(connection, scope)["fencing"])
                self._serialize(connection, scope, key)
                if fencing:
                    connection.execute(
                        "INSERT INTO fences VALUES (%s,%s,%s,%s) ON CONFLICT (organization_id, "
                        "product_id, operation_key) DO UPDATE "
                        "SET through = GREATEST(fences.through, EXCLUDED.through)",
                        (scope.organization_id, scope.product_id, key, operation.generation),
                    )
                present = self._present(connection, scope, key)
                connection.commit()
        except psycopg.Error as error:
            raise TargetUncertain(type(error).__name__) from None
        result = Reconciliation.PRESENT if present else Reconciliation.ABSENT
        return TargetFinding(result, operation.generation if fencing else None, "lookup")

    # -- EffectLedger (evaluation) -----------------------------------------------------------

    def effects(self, scope: MissionScope, operation_keys: Sequence[str]) -> dict[str, int]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT operation_key, count(*) AS n FROM effects WHERE organization_id = %s "
                "AND product_id = %s AND operation_key = ANY(%s) GROUP BY operation_key",
                (scope.organization_id, scope.product_id, list(operation_keys)),
            ).fetchall()
        counts = {key: 0 for key in operation_keys}
        counts.update({row["operation_key"]: int(row["n"]) for row in rows})
        return counts

    # -- ReleaseEvents (trusted local event source) ------------------------------------------

    def emit(self, scope: MissionScope, target_revision: str) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "INSERT INTO release_events (organization_id, product_id, target_revision) "
                "VALUES (%s,%s,%s) RETURNING position",
                (scope.organization_id, scope.product_id, target_revision),
            ).fetchone()
        assert row is not None
        return int(row["position"])

    def pending(self, consumer: str, limit: int) -> list[ReleaseEvent]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT position, organization_id, product_id, target_revision, observed_at "
                "FROM release_events WHERE position > COALESCE((SELECT position FROM "
                "event_offsets WHERE consumer = %s), 0) ORDER BY position LIMIT %s",
                (consumer, limit),
            ).fetchall()
        return [
            ReleaseEvent(
                int(row["position"]),
                MissionScope(str(row["organization_id"]), str(row["product_id"])),
                str(row["target_revision"]),
                row["observed_at"],
            )
            for row in rows
        ]

    def commit(self, consumer: str, position: int) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO event_offsets (consumer, position) VALUES (%s,%s) "
                "ON CONFLICT (consumer) DO UPDATE "
                "SET position = GREATEST(event_offsets.position, EXCLUDED.position)",
                (consumer, position),
            )

    # -- fault control -----------------------------------------------------------------------

    def arm(self, scope: MissionScope, task_id: str, mode: FaultMode) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "INSERT INTO faults (organization_id, product_id, task_id, mode) "
                "VALUES (%s,%s,%s,%s) RETURNING fault_id",
                (scope.organization_id, scope.product_id, task_id, FaultMode(mode).value),
            ).fetchone()
        assert row is not None
        return int(row["fault_id"])

    # -- Provisioner and Inventory (BC11) ----------------------------------------------------

    def provision(self, identity: ResourceIdentity, ticket: WriteTicket) -> None:
        try:
            with self._connect() as connection:
                self._target(connection, identity.scope)
                connection.execute(
                    "INSERT INTO environments (organization_id, product_id, environment_id, "
                    "lease_id, generation) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    _identity(identity),
                )
        except TargetUncertain as error:
            raise ProvisioningFailed(str(error)) from None

    def probe(self, identity: ResourceIdentity) -> Probe:
        with self._connect() as connection:
            target = self._target(connection, identity.scope)
            row = connection.execute(
                "SELECT 1 FROM environments WHERE organization_id = %s AND product_id = %s "
                "AND environment_id = %s AND lease_id = %s AND generation = %s",
                _identity(identity),
            ).fetchone()
        if row is None:
            return Probe(False, {}, "not provisioned")
        return Probe(
            True,
            {
                "target_revision": str(target["target_revision"]),
                "dataset_revision": DATASET_REVISION,
            },
        )

    def reset(self, identity: ResourceIdentity, ticket: WriteTicket) -> None:
        # Synthetic data has no state beyond the provisioned record: provisioning again
        # restores the seeded starting point.
        self.provision(identity, ticket)

    def destroy(self, identity: ResourceIdentity) -> None:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM environments WHERE organization_id = %s AND product_id = %s "
                "AND environment_id = %s AND lease_id = %s AND generation = %s",
                _identity(identity),
            )

    def owned(self, identity: ResourceIdentity) -> frozenset[str]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT lease_id, generation FROM environments WHERE organization_id = %s "
                "AND product_id = %s AND environment_id = %s AND lease_id = %s",
                _identity(identity)[:4],
            ).fetchall()
        return frozenset(f"synthetic-environment:{r['lease_id']}:{r['generation']}" for r in rows)

    # -- independent ledger ------------------------------------------------------------------

    def ledger(self, scope: MissionScope) -> dict[str, Any]:
        """Submissions and effects per operation key, read only from target records."""

        with self._connect() as connection:
            submissions = connection.execute(
                "SELECT operation_key, task_id, generation, submitted_at FROM submissions "
                "WHERE organization_id = %s AND product_id = %s ORDER BY position",
                (scope.organization_id, scope.product_id),
            ).fetchall()
            effects = connection.execute(
                "SELECT operation_key, task_id, generation, committed_at FROM effects "
                "WHERE organization_id = %s AND product_id = %s ORDER BY position",
                (scope.organization_id, scope.product_id),
            ).fetchall()
            faults = connection.execute(
                "SELECT task_id, mode, armed_at, consumed_at, operation_key FROM faults "
                "WHERE organization_id = %s AND product_id = %s ORDER BY fault_id",
                (scope.organization_id, scope.product_id),
            ).fetchall()
        return {
            "submissions": [_row(r) for r in submissions],
            "effects": [_row(r) for r in effects],
            "faults": [_row(r) for r in faults],
        }


def _identity(identity: ResourceIdentity) -> tuple[str, str, str, str, int]:
    return (
        identity.scope.organization_id,
        identity.scope.product_id,
        identity.environment_id,
        identity.lease_id,
        identity.generation,
    )


def _row(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v.isoformat() if isinstance(v, datetime) else v for k, v in row.items()}


__all__ = [
    "FaultMode",
    "InterruptAfterCommit",
    "SyntheticTargets",
    "WorkerLockHeld",
    "task_of",
]
