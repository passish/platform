"""Real PostgreSQL acceptance: only explicitly configured loopback test servers."""

import json
import os
import secrets
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Barrier
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from passish_api.adapters.identity import Settings
from passish_api.adapters.postgres import PostgresStore, PostgresTransaction
from passish_api.application.registration_contract import (
    ContractError,
    Registration,
    RenamedPayload,
)
from passish_api.application.registry import Principal, RegistryService
from passish_api.domain.registry import EntityKind, ErrorCode
from passish_api.main import create_app
from passish_api.migrate import upgrade
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo


@dataclass(repr=False)
class Database:
    admin_url: str
    migration_url: str
    runtime_url: str
    runtime_role: str


@pytest.fixture(scope="module")
def database():
    admin = os.environ.get("PASSISH_TEST_ADMIN_URL")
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
                ).format(
                    sql.Identifier(role),
                    sql.Literal(password),
                )
            )
        conn.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(name),
                sql.Identifier(migration_role),
            )
        )
    migration_url = make_conninfo(admin, dbname=name, user=migration_role, password=password)
    runtime_url = make_conninfo(admin, dbname=name, user=runtime_role, password=password)
    # Migration API expects a URL; preserve explicit credentials without logging them.
    from sqlalchemy.engine import URL

    parsed = conninfo_to_dict(migration_url)
    migration_url = URL.create(
        "postgresql",
        username=migration_role,
        password=password,
        host=str(parsed["host"]),
        port=int(str(parsed["port"])),
        database=name,
    ).render_as_string(hide_password=False)
    try:
        assert not PostgresStore(runtime_url).ready()
        upgrade(migration_url, runtime_role)
        yield Database(make_conninfo(admin, dbname=name), migration_url, runtime_url, runtime_role)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            for role in (runtime_role, migration_role):
                conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def setup_product(database: Database):
    service = RegistryService(PostgresStore(database.runtime_url))
    principal = Principal("synthetic-" + uuid4().hex, True)
    organization = service.create_organization(
        principal,
        Registration("org-" + uuid4().hex, "Synthetic Organization"),
        "test-create-org",
    )
    product = service.register(
        principal,
        EntityKind.PRODUCT,
        organization.entity_id,
        None,
        Registration("shop", "Synthetic Shop"),
        "test-register",
    )
    return service, principal, organization, product


def test_migration_grants_constraints_and_schema_readiness(database: Database):
    store = PostgresStore(database.runtime_url)
    assert store.ready()

    def run_migration(_: int) -> tuple[int, str]:
        result = subprocess.run(
            [sys.executable, "-m", "passish_api.migrate", "--runtime-role", database.runtime_role],
            env={**os.environ, "PASSISH_DATABASE_URL": database.migration_url},
            capture_output=True,
            timeout=30,
        )
        safe_diagnostic = " ".join(
            line
            for line in result.stderr.decode(errors="replace").splitlines()
            if line.startswith("Migration failed (")
        )
        return result.returncode, safe_diagnostic

    with ThreadPoolExecutor(max_workers=4) as pool:
        for _ in range(3):
            results = list(pool.map(run_migration, range(4)))
            assert [result[0] for result in results] == [0, 0, 0, 0], results
    upgrade(database.migration_url, database.runtime_role)  # Repeat explicit upgrade is safe.
    with psycopg.connect(database.runtime_url, autocommit=True) as conn:
        for statement in [
            "CREATE TABLE forbidden (id int)",
            "UPDATE registry_history SET revision=2",
            "DELETE FROM registry_history",
            "UPDATE alembic_version SET version_num='bad'",
        ]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "INSERT INTO organizations (id,key,display_name) VALUES (%s,'INVALID','Name')",
                (uuid4(),),
            )
    with psycopg.connect(database.admin_url) as conn:
        conn.execute("UPDATE alembic_version SET version_num='unknown_revision'")
    assert not store.ready()
    with psycopg.connect(database.admin_url) as conn:
        conn.execute("UPDATE alembic_version SET version_num='0001_registry'")
    assert store.ready()
    with pytest.raises(ValueError, match="runtime role"):
        upgrade(database.migration_url, str(conninfo_to_dict(database.migration_url)["user"]))
    migration_role = str(conninfo_to_dict(database.migration_url)["user"])
    with psycopg.connect(database.admin_url) as conn:
        conn.execute(
            sql.SQL("GRANT {} TO {}").format(
                sql.Identifier(migration_role),
                sql.Identifier(database.runtime_role),
            )
        )
    try:
        with pytest.raises(ValueError, match="runtime role"):
            upgrade(database.migration_url, database.runtime_role)
    finally:
        with psycopg.connect(database.admin_url) as conn:
            conn.execute(
                sql.SQL("REVOKE {} FROM {}").format(
                    sql.Identifier(migration_role),
                    sql.Identifier(database.runtime_role),
                )
            )


def test_failed_grants_roll_back_schema_and_acl_changes(database: Database, monkeypatch):
    from passish_api import migrate

    original_upgrade = migrate.command.upgrade

    def schema_probe(config, revision):
        original_upgrade(config, revision)
        config.attributes["connection"].exec_driver_sql(
            "CREATE TABLE migration_atomic_probe (id int)"
        )

    def failed_grants(connection, role):
        connection.exec_driver_sql(
            sql.SQL("REVOKE SELECT ON products FROM {}")
            .format(
                sql.Identifier(role),
            )
            .as_string()
        )
        raise RuntimeError("synthetic grant failure")

    with monkeypatch.context() as patch:
        patch.setattr(migrate.command, "upgrade", schema_probe)
        patch.setattr(migrate, "grant_runtime_privileges", failed_grants)
        with pytest.raises(RuntimeError, match="synthetic grant failure"):
            upgrade(database.migration_url, database.runtime_role)
    with psycopg.connect(database.runtime_url) as conn:
        conn.execute("SELECT id FROM products LIMIT 1")
        assert conn.execute("SELECT to_regclass('migration_atomic_probe')").fetchone() == (None,)
    assert PostgresStore(database.runtime_url).ready()


def test_unique_and_revision_races(database: Database, monkeypatch):
    service, owner, org, product = setup_product(database)
    insert = PostgresTransaction.insert
    barrier = Barrier(2)

    def competing_insert(self, *args):
        barrier.wait(timeout=5)
        return insert(self, *args)

    def register():
        try:
            result = service.register(
                owner,
                EntityKind.PRODUCT,
                org.entity_id,
                None,
                Registration("booking", "Booking"),
                "race-insert",
            )
            return result.entity_id
        except ContractError as error:
            return error.code

    with monkeypatch.context() as patch:
        patch.setattr(PostgresTransaction, "insert", competing_insert)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: register(), range(2)))
    assert sum(isinstance(outcome, UUID) for outcome in outcomes) == 1
    assert outcomes.count(ErrorCode.DUPLICATE_KEY) == 1

    rename = PostgresTransaction.rename
    barrier = Barrier(2)

    def competing_rename(self, *args):
        barrier.wait(timeout=5)
        return rename(self, *args)

    def update():
        try:
            return service.rename(
                owner,
                EntityKind.PRODUCT,
                org.entity_id,
                None,
                product.entity_id,
                "Updated",
                1,
                "race-update",
            ).revision
        except ContractError as error:
            return error.code

    with monkeypatch.context() as patch:
        patch.setattr(PostgresTransaction, "rename", competing_rename)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: update(), range(2)))
    assert sorted(map(str, outcomes)) == ["2", "stale_revision"]
    assert len(service.history(owner, org.entity_id, product.entity_id).items) == 2
    with psycopg.connect(database.runtime_url) as conn:
        assert conn.execute(
            "SELECT count(*) FROM registry_history WHERE request_id='race-insert' "
            "AND organization_id=%s",
            (org.entity_id,),
        ).fetchone() == (1,)


def test_future_revision_interleaving_cannot_record_a_stale_previous_name(
    database: Database, monkeypatch
):
    service, owner, org, product = setup_product(database)
    get = PostgresTransaction.get
    intervened = False

    def interleaved_get(self, *args):
        nonlocal intervened
        previous = get(self, *args)
        if not intervened:
            intervened = True
            service.rename(
                owner,
                EntityKind.PRODUCT,
                org.entity_id,
                None,
                product.entity_id,
                "Middle",
                1,
                "intervening-rename",
            )
        return previous

    with monkeypatch.context() as patch:
        patch.setattr(PostgresTransaction, "get", interleaved_get)
        with pytest.raises(ContractError, match="stale_revision"):
            service.rename(
                owner,
                EntityKind.PRODUCT,
                org.entity_id,
                None,
                product.entity_id,
                "Final",
                2,
                "outer-rename",
            )
    current = service.get_product(owner, org.entity_id, product.entity_id)
    assert current.revision == 2 and current.display_name == "Middle"
    events = service.history(owner, org.entity_id, product.entity_id).items
    assert len(events) == 2
    service.rename(
        owner,
        EntityKind.PRODUCT,
        org.entity_id,
        None,
        product.entity_id,
        "Final",
        2,
        "explicit-retry",
    )
    latest = service.history(owner, org.entity_id, product.entity_id).items[-1]
    assert latest.revision == 3
    assert isinstance(latest.payload, RenamedPayload)
    assert latest.payload.old_display_name == "Middle"


def test_history_and_owner_failure_roll_back(database: Database, monkeypatch):
    service, owner, org, product = setup_product(database)
    before = service.history(owner, org.entity_id, product.entity_id)

    def fail(*args):
        raise RuntimeError("synthetic history fault")

    with monkeypatch.context() as patch:
        patch.setattr(PostgresTransaction, "append_history", fail)
        with pytest.raises(RuntimeError, match="history fault"):
            service.rename(
                owner,
                EntityKind.PRODUCT,
                org.entity_id,
                None,
                product.entity_id,
                "Must Roll Back",
                1,
                "rollback",
            )
        with pytest.raises(RuntimeError, match="history fault"):
            service.register(
                owner,
                EntityKind.SYSTEM,
                org.entity_id,
                product.entity_id,
                Registration("rollback", "Rollback"),
                "rollback",
            )
        with pytest.raises(RuntimeError, match="history fault"):
            service.create_organization(
                owner, Registration("rollback-" + uuid4().hex, "Rollback"), "rollback-org"
            )
    assert service.get_product(owner, org.entity_id, product.entity_id) == product
    assert service.history(owner, org.entity_id, product.entity_id) == before
    assert (
        service.list_records(owner, EntityKind.SYSTEM, org.entity_id, product.entity_id).items == []
    )
    with psycopg.connect(database.runtime_url) as conn:
        assert conn.execute(
            "SELECT count(*) FROM organizations WHERE key LIKE 'rollback-%'"
        ).fetchone() == (0,)
        assert conn.execute(
            "SELECT count(*) FROM memberships WHERE principal_id=%s", (owner.principal_id,)
        ).fetchone() == (1,)


def test_history_normalizes_non_utc_session(database: Database):
    service, owner, org, product = setup_product(database)
    with psycopg.connect(database.admin_url) as conn:
        name = conn.execute("SELECT current_database()").fetchone()
        assert name is not None
        conn.execute(
            sql.SQL("ALTER DATABASE {} SET timezone TO 'Europe/Athens'").format(
                sql.Identifier(name[0])
            )
        )
    try:
        with psycopg.connect(database.runtime_url) as conn:
            assert conn.execute("SHOW timezone").fetchone() == ("Europe/Athens",)
        history = service.history(owner, org.entity_id, product.entity_id)
        assert history.items
        for item in history.items:
            assert item.occurred_at.endswith("Z")
            assert item.recorded_at.endswith("Z")
    finally:
        with psycopg.connect(database.admin_url) as conn:
            conn.execute(
                sql.SQL("ALTER DATABASE {} RESET timezone").format(sql.Identifier(name[0]))
            )


def test_composite_scope_constraints_reject_foreign_parent(database: Database):
    _, _, first_org, _ = setup_product(database)
    _, _, _, foreign_product = setup_product(database)
    with psycopg.connect(database.runtime_url, autocommit=True) as conn:
        for table in ("systems", "environments"):
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                conn.execute(
                    sql.SQL(
                        "INSERT INTO {} (id,organization_id,product_id,key,display_name) "
                        "VALUES (%s,%s,%s,'synthetic','Synthetic')"
                    ).format(sql.Identifier(table)),
                    (uuid4(), first_org.entity_id, foreign_product.entity_id),
                )


def test_real_postgres_rest_mcp_parity_and_isolation(database: Database):
    owner_token, reader_token, outsider_token = (secrets.token_urlsafe(32) for _ in range(3))
    principal_id = "parity-" + uuid4().hex
    identities = {
        owner_token: Principal(principal_id, True),
        reader_token: Principal("reader-" + uuid4().hex),
        outsider_token: Principal("outsider-" + uuid4().hex, True),
    }
    settings = Settings(database.runtime_url, identities)
    with TestClient(create_app(settings)) as client:
        headers = {"Authorization": "Bearer " + owner_token, "X-Request-ID": "synthetic-parity"}

        def rest(method, path, body=None, token=owner_token):
            return client.request(
                method,
                "/api/v1" + path,
                json=body,
                headers={**headers, "Authorization": "Bearer " + token},
            )

        def mcp(name, args=None, token=owner_token):
            response = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args or {}},
                },
                headers={
                    **headers,
                    "Authorization": "Bearer " + token,
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": "2025-11-25",
                },
            )
            assert response.status_code == 200, response.text
            data = response.json()["result"]
            assert json.loads(data["content"][0]["text"]) == data["structuredContent"]
            return data

        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/readyz").json() == {"status": "ready"}
        org_response = rest(
            "POST", "/organizations", {"key": "parity-" + uuid4().hex, "display_name": "Synthetic"}
        )
        assert org_response.status_code == 201
        org = org_response.json()["organization_id"]
        with psycopg.connect(database.admin_url) as conn:
            conn.execute(
                "INSERT INTO memberships (organization_id,principal_id,role) "
                "VALUES (%s,%s,'reader')",
                (UUID(org), identities[reader_token].principal_id),
            )
        session = rest("GET", "/session").json()
        assert session == mcp("get_session")["structuredContent"]
        pointer = rest("GET", "/session?a%2Fb~c=x")
        assert pointer.json()["error"]["details"] == {
            "fields": [{"path": "/a~1b~0c", "reason": "unknown_field"}],
        }
        for limit in [1000, 10**100, -1, 0]:
            invalid_limit = rest("GET", f"/organizations?limit={limit}")
            assert invalid_limit.status_code == 422
            assert (
                invalid_limit.json()
                == mcp("list_organizations", {"limit": limit})["structuredContent"]
            )
        assert session["organizations"] == [
            {"organization_id": org, "capabilities": ["registry:read", "registry:write"]}
        ]
        root = f"/organizations/{org}/products"
        products = []
        for key in ["shop", "booking"]:
            response = rest("POST", root, {"key": key, "display_name": key.title()})
            assert response.status_code == 201
            product = response.json()
            products.append(product)
            identity = {"organization_id": org, "product_id": product["product_id"]}
            path = root + "/" + product["product_id"]
            assert rest("GET", path).json() == mcp("get_product", identity)["structuredContent"]
            for child, singular in [("systems", "system"), ("environments", "environment")]:
                args = {**identity, "key": "primary", "display_name": "Synthetic Primary"}
                created = mcp("register_" + singular, args)
                assert not created["isError"]
                item = created["structuredContent"]
                assert (
                    rest("GET", path + "/" + child).json()
                    == mcp("list_" + child, identity)["structuredContent"]
                )
                rename_args = {
                    **identity,
                    singular + "_id": item[singular + "_id"],
                    "display_name": "Updated",
                    "expected_revision": 1,
                }
                renamed = mcp("rename_" + singular, rename_args)
                assert renamed["structuredContent"]["revision"] == 2
                stale = rest(
                    "PATCH",
                    path + "/" + child + "/" + item[singular + "_id"],
                    {"display_name": "Stale", "expected_revision": 1},
                )
                assert stale.status_code == 409
                assert stale.json() == mcp("rename_" + singular, rename_args)["structuredContent"]
            assert (
                rest("GET", path + "/history").json()
                == mcp("list_registry_history", identity)["structuredContent"]
            )
            duplicate = rest("POST", root, {"key": key, "display_name": "Changed Payload"})
            assert duplicate.status_code == 409
            assert (
                duplicate.json()
                == mcp(
                    "register_product",
                    {"organization_id": org, "key": key, "display_name": "Changed Payload"},
                )["structuredContent"]
            )
            for token in [reader_token, outsider_token]:
                denied = rest(
                    "PATCH", path, {"display_name": "Denied", "expected_revision": 1}, token
                )
                assert denied.status_code == (403 if token == reader_token else 404)
                assert (
                    denied.json()
                    == mcp(
                        "rename_product",
                        {**identity, "display_name": "Denied", "expected_revision": 1},
                        token,
                    )["structuredContent"]
                )
            for suffix, tool in [
                ("", "get_product"),
                ("/systems", "list_systems"),
                ("/environments", "list_environments"),
                ("/history", "list_registry_history"),
            ]:
                denied = rest("GET", path + suffix, token=outsider_token)
                assert denied.status_code == 404
                assert denied.json() == mcp(tool, identity, outsider_token)["structuredContent"]
        assert products[0]["product_id"] != products[1]["product_id"]
        assert (
            rest("GET", root).json()
            == mcp("list_products", {"organization_id": org})["structuredContent"]
        )
        assert (
            rest("GET", "/organizations").json() == mcp("list_organizations")["structuredContent"]
        )
        assert rest("GET", "/organizations", token=outsider_token).json()["items"] == []
        assert client.get("/api/v1/session").status_code == 401
        assert client.post("/mcp", json={}).status_code == 401
        page = rest("GET", root + "?limit=1").json()
        assert page["next_cursor"]
        second = rest("GET", root + "?limit=1&cursor=" + page["next_cursor"]).json()
        assert page["items"][0]["product_id"] != second["items"][0]["product_id"]
        wrong_scope = rest(
            "GET", root + "/" + products[0]["product_id"] + "/systems?cursor=" + page["next_cursor"]
        )
        assert wrong_scope.status_code == 422
        for body in [
            {"key": "BAD", "display_name": "x"},
            {"key": "shop", "display_name": " "},
            {"key": "new", "display_name": "x", "organization_id": org},
        ]:
            failed = rest("POST", root, body)
            assert failed.status_code == 422
        for body in [
            {"key": "BAD", "display_name": "x"},
            {"key": "new", "display_name": " "},
            {"key": "new", "display_name": "Synthetic", "role": "owner"},
        ]:
            response = rest("POST", root, body)
            tool = mcp("register_product", {"organization_id": org, **body})
            assert tool["isError"]
            assert response.json() == tool["structuredContent"]
        foreign_root = f"/organizations/{uuid4()}/products"
        absent = rest("GET", foreign_root).json()
        assert rest("GET", root, token=outsider_token).json() == absent
        assert (
            rest(
                "POST", root, {"key": "denied", "display_name": "Denied"}, reader_token
            ).status_code
            == 403
        )
        assert (
            mcp(
                "register_product",
                {"organization_id": org, "key": "denied", "display_name": "Denied"},
                outsider_token,
            )["structuredContent"]
            == absent
        )
        first_identity = {"organization_id": org, "product_id": products[0]["product_id"]}
        child = mcp("list_systems", first_identity)["structuredContent"]["items"][0]
        wrong_parent = root + "/" + products[1]["product_id"] + "/systems/" + child["system_id"]
        assert (
            rest(
                "PATCH", wrong_parent, {"display_name": "Wrong Parent", "expected_revision": 2}
            ).status_code
            == 404
        )
        history_path = root + "/" + products[0]["product_id"] + "/history"
        history_pages = []
        cursor = None
        while True:
            page = rest(
                "GET", history_path + "?limit=1" + ("&cursor=" + cursor if cursor else "")
            ).json()
            history_pages.extend(page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert len(history_pages) == 5
        assert len({event["event_id"] for event in history_pages}) == 5
        assert all(event["occurred_at"].endswith("Z") for event in history_pages)
        first_id = products[0]["product_id"]
    # Recreate application and all DB connections: state is on disk, not app/session state.
    with TestClient(create_app(settings)) as restarted:
        assert (
            restarted.get("/api/v1" + root + "/" + first_id, headers=headers).json() == products[0]
        )
        assert (
            len(
                restarted.get(
                    "/api/v1" + root + "/" + first_id + "/history", headers=headers
                ).json()["items"]
            )
            == 5
        )
