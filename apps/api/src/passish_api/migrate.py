"""Explicit schema upgrade and runtime grants for a dedicated registry database."""

import argparse
import os
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError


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
    config.set_main_option(
        "sqlalchemy.url", url.render_as_string(hide_password=False).replace("%", "%%")
    )
    command.upgrade(config, "head")
    with psycopg.connect(database_url) as conn:
        role_id = sql.Identifier(runtime_role)
        conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        conn.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(role_id))
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role_id))
        conn.execute(
            sql.SQL(
                "GRANT SELECT, INSERT, UPDATE ON organizations, products, "
                "systems, environments TO {}"
            ).format(role_id)
        )
        conn.execute(
            sql.SQL("GRANT SELECT, INSERT ON memberships, registry_history TO {}").format(role_id)
        )
        conn.execute(sql.SQL("GRANT SELECT ON alembic_version TO {}").format(role_id))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-role", default=os.environ.get("PASSISH_RUNTIME_ROLE", "passish"))
    args = parser.parse_args()
    database_url = os.environ.get("PASSISH_DATABASE_URL")
    if database_url is None:
        parser.error("PASSISH_DATABASE_URL must contain the migration-role connection URL")
    try:
        upgrade(database_url, args.runtime_role)
    except (ValueError, psycopg.Error, SQLAlchemyError):
        parser.exit(
            1, "Migration failed; verify role separation, connectivity and schema compatibility\n"
        )


if __name__ == "__main__":
    main()
