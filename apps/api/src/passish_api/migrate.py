"""Explicit schema upgrade and runtime grants for a dedicated Passish database."""

import argparse
import os
import re
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from alembic.util.exc import CommandError
from psycopg import sql
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.pool import NullPool


def grant_runtime_privileges(connection: Connection, runtime_role: str) -> None:
    role_id = sql.Identifier(runtime_role)
    statements = [
        sql.SQL("REVOKE CREATE ON SCHEMA public FROM PUBLIC"),
        sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(role_id),
        sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role_id),
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE ON organizations, products, systems, environments TO {}"
        ).format(role_id),
        sql.SQL("GRANT SELECT, INSERT ON memberships, registry_history TO {}").format(role_id),
        # Product grants (#69) are seeded by an operator tool, never by the runtime.
        sql.SQL("GRANT SELECT ON membership_products TO {}").format(role_id),
        # Missions change only through the versioned document; scope keys stay fixed.
        sql.SQL("GRANT SELECT, INSERT, UPDATE (document) ON missions TO {}").format(role_id),
        sql.SQL(
            "GRANT SELECT, INSERT ON mission_plans, mission_history, mission_outbox, "
            "mission_requests, mission_inbox TO {}"
        ).format(role_id),
        # Admission: mutable state changes only through documents and amount columns.
        sql.SQL("GRANT SELECT, INSERT, UPDATE (document) ON mission_policies TO {}").format(
            role_id
        ),
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE (document, lease_expires_at) ON work_assignments TO {}"
        ).format(role_id),
        sql.SQL("GRANT SELECT, INSERT, UPDATE (document, expires_at) ON reservations TO {}").format(
            role_id
        ),
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE (capacity, cleanup_reserve, reserved, consumed, "
            "overrun) ON budget_accounts TO {}"
        ).format(role_id),
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE (target_revision, fingerprint, ready, valid_until, "
            "recorded_at) ON environment_readiness TO {}"
        ).format(role_id),
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE (products, capabilities, enabled) "
            "ON admission_workers TO {}"
        ).format(role_id),
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE (after_enqueued_at, after_assignment_id) "
            "ON scheduler_cursors TO {}"
        ).format(role_id),
        sql.SQL(
            "GRANT SELECT, INSERT ON mission_admissions, admission_decisions, assignment_claims, "
            "usage_events, admission_log TO {}"
        ).format(role_id),
        # Runtime: engine pins and outbox acknowledgements are insert-only; a dispatch
        # mapping changes only its progress columns, never its identity or attempt.
        sql.SQL(
            "GRANT SELECT, INSERT ON runtime_mission_engines, runtime_submission_intents, "
            "mission_outbox_acks TO {}"
        ).format(role_id),
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE (state, stop_sent, engine_status, callback, observed_at, "
            "send_until, send_token) ON runtime_dispatches TO {}"
        ).format(role_id),
        # Recovery: a round is recorded, then finished once; an intent is resolved once.
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE (finished_at, result, fenced_through, proof, decision, "
            "detail) ON recovery_rounds TO {}"
        ).format(role_id),
        sql.SQL(
            "GRANT UPDATE (resolution, resolved_at) ON runtime_submission_intents TO {}"
        ).format(role_id),
        # Environment leases (#49): identity columns are immutable; history is insert-only.
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE (state, expires_at, retry_at, document) "
            "ON environment_leases TO {}"
        ).format(role_id),
        sql.SQL("GRANT SELECT, INSERT ON environment_log TO {}").format(role_id),
        # Principal request keys are reserved once with their fingerprint and response.
        sql.SQL("GRANT SELECT, INSERT ON principal_requests TO {}").format(role_id),
        sql.SQL("GRANT SELECT ON alembic_version TO {}").format(role_id),
    ]
    for statement in statements:
        connection.exec_driver_sql(statement.as_string())


def upgrade(database_url: str, runtime_role: str = "passish") -> None:
    # Validate role separation before DDL; do not silently grant an owner/superuser.
    with psycopg.connect(database_url) as conn:
        role = conn.execute(
            "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = %s",
            (runtime_role,),
        ).fetchone()
        owner = conn.execute(
            "SELECT pg_get_userbyid(datdba), current_user, "
            "(SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname='public') "
            "FROM pg_database "
            "WHERE datname=current_database()"
        ).fetchone()
        if role is None or any(role[1:]) or owner is None or runtime_role in owner:
            raise ValueError(
                "runtime role must exist and be separate from database owner/migration role"
            )
        for privileged_role in owner:
            inherited = conn.execute(
                "SELECT pg_has_role(%s, %s, 'MEMBER')", (runtime_role, privileged_role)
            ).fetchone()
            if inherited is None or inherited[0]:
                raise ValueError("runtime role must not inherit owner/migration privileges")
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    url = make_url(database_url).set(drivername="postgresql+psycopg")
    # One lock/transaction owns both schema changes and catalog ACL updates.
    # Locking only Alembic permits concurrent grants to race in pg_class/pg_namespace.
    with create_engine(url, poolclass=NullPool).connect() as connection, connection.begin():
        connection.exec_driver_sql("SET LOCAL lock_timeout = '10s'")
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(70150001)")
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        grant_runtime_privileges(connection, runtime_role)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-role", default=os.environ.get("PASSISH_RUNTIME_ROLE", "passish"))
    args = parser.parse_args()
    database_url = os.environ.get("PASSISH_DATABASE_URL")
    if database_url is None:
        parser.error("PASSISH_DATABASE_URL must contain the migration-role connection URL")
    try:
        upgrade(database_url, args.runtime_role)
    except (ValueError, CommandError):
        parser.exit(
            1,
            "Migration failed (configuration/revision); "
            "verify role separation and schema compatibility\n",
        )
    except (psycopg.Error, SQLAlchemyError) as error:
        original = error.orig if isinstance(error, DBAPIError) else error
        state = getattr(original, "sqlstate", None)
        diagnostic = (
            f" SQLSTATE {state}"
            if isinstance(state, str) and re.fullmatch(r"[0-9A-Z]{5}", state)
            else ""
        )
        parser.exit(
            1,
            f"Migration failed (database{diagnostic}); "
            "verify connectivity and migration prerequisites\n",
        )


if __name__ == "__main__":
    main()
