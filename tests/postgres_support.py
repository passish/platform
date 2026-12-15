"""Disposable PostgreSQL databases on an explicitly configured loopback test server."""

import os
import secrets
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import uuid4

import psycopg
import pytest
from passish_api.adapters.postgres import PostgresStore
from passish_api.migrate import upgrade
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from sqlalchemy.engine import URL


@dataclass(repr=False)
class Database:
    admin_url: str
    migration_url: str
    runtime_url: str
    runtime_role: str


def migration_url(admin: str, name: str, role: str, password: str) -> str:
    # Migration API expects a URL; preserve explicit credentials without logging them.
    parsed = conninfo_to_dict(admin)
    return URL.create(
        "postgresql",
        username=role,
        password=password,
        host=str(parsed["host"]),
        port=int(str(parsed.get("port", 5432))),
        database=name,
    ).render_as_string(hide_password=False)


@contextmanager
def provision_database(admin: str | None = None, migrate: bool = True) -> Generator[Database]:
    """Create a random database with separate owner and runtime roles; drop only those."""

    admin = admin or os.environ.get("PASSISH_TEST_ADMIN_URL")
    if admin is None:
        pytest.skip("Set PASSISH_TEST_ADMIN_URL for disposable PostgreSQL integration tests")
    config = conninfo_to_dict(admin)
    assert config.get("host") in ("127.0.0.1", "localhost"), "Test server must be explicit loopback"
    suffix = uuid4().hex
    name, migration_role, runtime_role = (f"passish_test_{suffix}", f"m_{suffix}", f"r_{suffix}")
    password = secrets.token_urlsafe(32)
    with psycopg.connect(admin, autocommit=True) as conn:
        for role in (migration_role, runtime_role):
            conn.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE"
                ).format(sql.Identifier(role), sql.Literal(password))
            )
        conn.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(name), sql.Identifier(migration_role)
            )
        )
    database = Database(
        make_conninfo(admin, dbname=name),
        migration_url(admin, name, migration_role, password),
        make_conninfo(admin, dbname=name, user=runtime_role, password=password),
        runtime_role,
    )
    try:
        assert not PostgresStore(database.runtime_url).ready()
        if migrate:
            upgrade(database.migration_url, runtime_role)
        yield database
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            for role in (runtime_role, migration_role):
                conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
