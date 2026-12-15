"""Product-restricted readers over real PostgreSQL, REST and MCP (#69, ADR 0028).

A ``product_reader`` in the shop and booking organization holds a grant for booking
only. Every registry, mission, policy and operations call is made on both
transports with one request identity and must return identical bodies. The tests
cover zero grants, a grant, revocation, a demoted owner's replay, sibling scope
and the unchanged organization-wide reader. All identities and data are
synthetic; each test provisions its own disposable database.
"""

import json
import re
import secrets
from collections.abc import Generator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from passish_api import migrate
from passish_api.access import AccessError, run
from passish_api.adapters.identity import Settings
from passish_api.adapters.mission_http import ROUTES
from passish_api.adapters.mission_views_postgres import PostgresMissionApiStore
from passish_api.adapters.mission_wire import MissionOperation
from passish_api.adapters.postgres import accesses
from passish_api.application.admission import wire
from passish_api.application.admission_contract import encode_terms, encode_work
from passish_api.application.mission_api import MissionApi
from passish_api.application.registry import Principal
from passish_api.domain.registry import Access, Role
from passish_api.main import create_app
from passish_api.migrate import upgrade
from psycopg.rows import dict_row
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from tests.postgres_support import Database, provision_database
from tests.test_runtime_postgres import World, start
from tests.test_runtime_postgres import database as database  # noqa: F401 - fixture

OP = MissionOperation
ROUTE = {operation: (method, path) for method, path, operation, _ in ROUTES}
MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2025-11-25",
}
READS = (OP.GET, OP.LIST, OP.QUEUE, OP.HISTORY, OP.ACTIVITY, OP.LIST_POLICIES, OP.GET_POLICY)
WRITES = (
    OP.PREVIEW,
    OP.CREATE,
    OP.PAUSE,
    OP.RESUME,
    OP.CANCEL,
    OP.APPROVE,
    OP.DENY,
    OP.RECONCILE,
    OP.PUT_POLICY,
    OP.SET_POLICY_STATUS,
)


class Harness:
    """One application over one database, with an owner, readers and an outsider."""

    def __init__(
        self, world: World, client: TestClient, tokens: dict[str, str], api: MissionApi
    ) -> None:
        self.world = world
        self.api = api
        self.client = client
        self.tokens = tokens
        self.missions: dict[UUID, str] = {}

    # -- access seeding through the operator tool, never an endpoint ----------------

    def access(self, command: str, who: str, product: UUID | None = None) -> dict[str, Any]:
        principal = self.principal(who)
        with psycopg.Connection[dict[str, Any]].connect(
            self.world.database.migration_url, row_factory=dict_row
        ) as conn:
            return run(conn, command, self.world.org, principal, product)

    def principal(self, who: str) -> str:
        return {
            "restricted": "booking-reader",
            "reader": self.world.reader.principal_id,
            "second": self.world.second_owner.principal_id,
        }[who]

    # -- transports -----------------------------------------------------------------

    def call(self, method: str, path: str, args: dict[str, Any], who: str, rid: str) -> Any:
        headers = {"Authorization": "Bearer " + self.tokens[who], "X-Request-ID": rid}
        if method == "GET":
            response = self.client.get("/api/v1" + path, params=args, headers=headers)
        else:
            response = self.client.request(method, "/api/v1" + path, json=args, headers=headers)
        return response.status_code, response.json()

    def tool(self, name: str, args: dict[str, Any], who: str, rid: str) -> tuple[bool, Any]:
        headers = {**MCP_HEADERS, "Authorization": "Bearer " + self.tokens[who]}
        headers["X-Request-ID"] = rid
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        }
        result = self.client.post("/mcp", json=body, headers=headers).json()["result"]
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
        return result["isError"], result["structuredContent"]

    def both_paths(
        self, method: str, template: str, tool: str, args: dict[str, Any], who: str
    ) -> tuple[int, Any]:
        rid = "rid-" + uuid4().hex[:12]
        names = re.findall(r"\{([^}]+)\}", template)
        path = template.format(**{name: args[name] for name in names})
        rest = {k: v for k, v in args.items() if k not in names}
        status, body = self.call(method, path, rest, who, rid)
        failed, content = self.tool(tool, args, who, rid)
        assert content == body, (tool, body, content)
        assert failed == (status >= 400)
        return status, body

    def mission(self, operation: MissionOperation, args: dict[str, Any], who: str) -> Any:
        method, template = ROUTE[operation]
        return self.both_paths(method, template, str(operation), args, who)

    def registry(self, method: str, template: str, tool: str, args: dict[str, Any], who: str):
        return self.both_paths(method, template, tool, args, who)

    # -- arguments ------------------------------------------------------------------

    def scope(self, product: UUID) -> dict[str, Any]:
        return {"organization_id": str(self.world.org), "product_id": str(product)}

    def args(self, operation: MissionOperation, product: UUID) -> dict[str, Any]:
        """Valid arguments for each operation, so only authority can refuse them."""

        base = self.scope(product)
        mission = {**base, "mission_id": self.missions[product]}
        work = encode_work(self.world.work(product))
        terms = encode_terms(self.world.terms(product))
        return {
            OP.GET: mission,
            OP.LIST: {**base, "limit": 1},
            OP.QUEUE: base,
            OP.HISTORY: mission,
            OP.ACTIVITY: mission,
            OP.LIST_POLICIES: base,
            OP.GET_POLICY: {**base, "policy_id": "release-check"},
            OP.STATUS: base,
            OP.PREVIEW: {**base, "request_key": "r", "work": work, "fresh": False},
            OP.CREATE: {**base, "request_key": "r", "work": work, "fresh": True},
            OP.PAUSE: {**mission, "request_key": "r", "expected_revision": 1},
            OP.RESUME: {**mission, "request_key": "r", "expected_revision": 1},
            OP.CANCEL: {**mission, "request_key": "r", "expected_revision": 1, "detail": "x"},
            OP.APPROVE: {
                **mission,
                "request_key": "r",
                "expected_revision": 1,
                "plan_revision": 1,
                "permitted_actions": ["submit_order"],
                "expires_at": "2026-12-15T09:30:00Z",
            },
            OP.DENY: {**mission, "request_key": "r", "expected_revision": 1, "detail": "x"},
            OP.RECONCILE: {**mission, "request_key": "r", "expected_revision": 1},
            OP.PUT_POLICY: {
                **base,
                "policy_id": "release-check",
                "terms": terms,
                "request_key": "r",
                "expected_version": 1,
            },
            OP.SET_POLICY_STATUS: {
                **base,
                "policy_id": "release-check",
                "status": "enabled",
                "request_key": "r",
                "expected_version": 1,
            },
        }[operation]

    def session(self, who: str) -> dict[str, Any]:
        status, body = self.registry("GET", "/session", "get_session", {}, who)
        assert status == 200
        return body


@pytest.fixture
def harness(database: Database) -> Generator[Harness]:  # noqa: F811
    world = World(database)
    principals = {
        "owner": world.owner,
        "reader": world.reader,
        "second": world.second_owner,
        "restricted": Principal("booking-reader"),
        "other": world.other,
    }
    tokens = {name: secrets.token_urlsafe(32) for name in principals}
    identities = {tokens[name]: principal for name, principal in principals.items()}
    url = database.runtime_url
    views = PostgresMissionApiStore(url)
    api = MissionApi(wire(views, world.settings, world.clock), views, recovery=None)
    with TestClient(create_app(Settings(url, identities), missions=api)) as client:
        h = Harness(world, client, tokens, api)
        for product in (world.shop, world.booking):
            queued = start(world, product, "seed-" + uuid4().hex[:6])
            h.missions[product] = queued.mission.ref.mission_id
            status, _ = h.mission(
                OP.PUT_POLICY,
                {
                    **h.scope(product),
                    "policy_id": "release-check",
                    "terms": encode_terms(world.terms(product)),
                    "request_key": "seed",
                },
                "owner",
            )
            assert status == 200
        yield h


def code(body: Any) -> str:
    value = body["error"]["code"]
    assert isinstance(value, str)
    return value


def leaks(body: Any, *values: object) -> bool:
    text = json.dumps(body)
    return any(str(value) in text for value in values)


def test_zero_grants_reads_nothing_and_owns_nothing(harness: Harness):
    world = harness.world
    shown = harness.access("restrict", "restricted")
    assert shown == {
        "organization_id": str(world.org),
        "principal_id": "booking-reader",
        "role": "product_reader",
        "product_ids": [],
    }
    session = harness.session("restricted")
    assert session == {
        "capabilities": [],
        "organizations": [
            {
                "organization_id": str(world.org),
                "capabilities": ["registry:read"],
                "access": "products",
                "product_ids": [],
            }
        ],
    }
    _, orgs = harness.registry("GET", "/organizations", "list_organizations", {}, "restricted")
    assert [o["organization_id"] for o in orgs["items"]] == [str(world.org)]
    args = {"organization_id": str(world.org)}
    status, listed = harness.registry(
        "GET", "/organizations/{organization_id}/products", "list_products", args, "restricted"
    )
    assert status == 200 and listed == {"items": [], "next_cursor": None}
    for product in (world.shop, world.booking):
        for operation in (*READS, OP.STATUS, *WRITES):
            status, body = harness.mission(
                operation, harness.args(operation, product), "restricted"
            )
            assert status == 404 and code(body) == "not_found", operation
            assert not leaks(body, harness.missions[product], product)


def test_booking_grant_reads_booking_only_across_registry_and_missions(harness: Harness):
    world = harness.world
    shop, booking = world.shop, world.booking
    harness.access("restrict", "restricted")
    assert harness.access("grant", "restricted", booking)["product_ids"] == [str(booking)]
    assert harness.access("grant", "restricted", booking)["product_ids"] == [str(booking)]
    grant = harness.session("restricted")["organizations"][0]
    assert grant["access"] == "products" and grant["product_ids"] == [str(booking)]
    assert grant["capabilities"] == ["registry:read"]

    # Registry discovery, paging and children.
    org = {"organization_id": str(world.org)}
    base = "/organizations/{organization_id}/products"
    for limit in (1, 100):
        status, page = harness.registry(
            "GET", base, "list_products", {**org, "limit": limit}, "restricted"
        )
        assert [p["product_id"] for p in page["items"]] == [str(booking)]
        assert page["next_cursor"] is None and not leaks(page, shop)
    product = base + "/{product_id}"
    for template, tool in (
        (product, "get_product"),
        (product + "/systems", "list_systems"),
        (product + "/environments", "list_environments"),
        (product + "/history", "list_registry_history"),
    ):
        status, body = harness.registry("GET", template, tool, harness.scope(booking), "restricted")
        assert status == 200, tool
        assert not leaks(body, shop)
        status, body = harness.registry("GET", template, tool, harness.scope(shop), "restricted")
        assert status == 404 and code(body) == "not_found", tool
    # Registry writes: forbidden where readable, hidden where not.
    for target, expected in ((booking, "forbidden"), (shop, "not_found")):
        rename = {**harness.scope(target), "display_name": "Renamed", "expected_revision": 1}
        status, body = harness.registry("PATCH", product, "rename_product", rename, "restricted")
        assert code(body) == expected
        system = {**harness.scope(target), "key": "api", "display_name": "API"}
        status, body = harness.registry(
            "POST", product + "/systems", "register_system", system, "restricted"
        )
        assert code(body) == expected
    status, body = harness.registry(
        "POST", base, "register_product", {**org, "key": "new", "display_name": "New"}, "restricted"
    )
    assert code(body) == "forbidden"

    # Missions, policies and operations.
    for operation in READS:
        status, body = harness.mission(operation, harness.args(operation, booking), "restricted")
        assert status == 200, operation
        assert not leaks(body, shop, harness.missions[shop]), operation
        status, body = harness.mission(operation, harness.args(operation, shop), "restricted")
        assert status == 404 and code(body) == "not_found", operation
        assert not leaks(body, harness.missions[shop])
    for operation in WRITES:
        status, body = harness.mission(operation, harness.args(operation, booking), "restricted")
        assert status == 403 and code(body) == "forbidden", operation
        status, body = harness.mission(operation, harness.args(operation, shop), "restricted")
        assert status == 404 and code(body) == "not_found", operation

    # A cursor minted for booking cannot page into the sibling.
    _, listed = harness.mission(OP.LIST, harness.args(OP.LIST, booking), "restricted")
    assert [m["mission_id"] for m in listed["items"]] == [harness.missions[booking]]
    assert listed["next_cursor"] is not None  # A full page of one yields a cursor.
    args = {**harness.args(OP.LIST, shop), "cursor": listed["next_cursor"]}
    status, _ = harness.mission(OP.LIST, args, "restricted")
    assert status == 404


def test_operations_view_withholds_organization_aggregates(harness: Harness):
    world = harness.world
    harness.access("restrict", "restricted")
    harness.access("grant", "restricted", world.booking)
    status, restricted = harness.mission(
        OP.STATUS, harness.args(OP.STATUS, world.booking), "restricted"
    )
    assert status == 200
    assert restricted["budget"]["organization"] is None
    assert restricted["budget"]["product"]["capacity"] == {"browser_slots": 4, "worker_slots": 4}
    assert restricted["unavailable"] == [
        "worker_liveness_untracked",
        "organization_budget_restricted",
    ]
    assert {w["worker_id"] for w in restricted["workers"]} == {
        world.workers["both"],
        world.workers["booking"],
    }
    assert not leaks(restricted, world.shop)
    # The application view, which any adapter encodes, lists the shared worker with
    # booking only.
    view = harness.api.status(Principal("booking-reader"), world.org, world.booking)
    assert {w.worker_id: w.products for w in view.workers} == {
        world.workers["both"]: frozenset({str(world.booking)}),
        world.workers["booking"]: frozenset({str(world.booking)}),
    }
    # The organization reader keeps the aggregate and the full worker scope.
    _, full = harness.mission(OP.STATUS, harness.args(OP.STATUS, world.booking), "reader")
    assert full["budget"]["organization"]["capacity"] == {"browser_slots": 6, "worker_slots": 6}
    assert full["unavailable"] == ["worker_liveness_untracked"]
    view = harness.api.status(world.reader, world.org, world.booking)
    both = next(w for w in view.workers if w.worker_id == world.workers["both"])
    assert both.products == {str(world.shop), str(world.booking)}
    assert {k: v for k, v in full.items() if k not in ("budget", "workers", "unavailable")} == {
        k: v for k, v in restricted.items() if k not in ("budget", "workers", "unavailable")
    }


def test_revoking_the_last_grant_narrows_to_nothing(harness: Harness):
    world = harness.world
    harness.access("restrict", "restricted")
    harness.access("grant", "restricted", world.booking)
    status, _ = harness.mission(OP.GET, harness.args(OP.GET, world.booking), "restricted")
    assert status == 200
    assert harness.access("revoke", "restricted", world.booking)["product_ids"] == []
    assert harness.access("revoke", "restricted", world.booking)["product_ids"] == []
    assert harness.session("restricted")["organizations"][0]["product_ids"] == []
    for operation in (*READS, OP.STATUS):
        args = harness.args(operation, world.booking)
        status, body = harness.mission(operation, args, "restricted")
        assert status == 404 and code(body) == "not_found", operation
    # Removing the membership leaves no organization grant at all.
    assert harness.access("remove", "restricted")["role"] is None
    assert harness.session("restricted") == {"capabilities": [], "organizations": []}


def test_demoted_owner_replays_nothing_outside_the_grant(harness: Harness):
    world = harness.world
    args = {
        **harness.scope(world.shop),
        "policy_id": "demotion",
        "terms": encode_terms(world.terms(world.shop)),
        "request_key": "same",
    }
    status, created = harness.mission(OP.PUT_POLICY, args, "second")
    assert status == 200
    booking = {
        **args,
        **harness.scope(world.booking),
        "terms": encode_terms(world.terms(world.booking)),
    }
    assert harness.mission(OP.PUT_POLICY, booking, "second")[0] == 200
    with psycopg.connect(world.database.admin_url) as conn:
        conn.execute(
            "UPDATE memberships SET role = 'product_reader' WHERE organization_id = %s "
            "AND principal_id = %s",
            (world.org, world.second_owner.principal_id),
        )
    harness.access("grant", "second", world.booking)
    status, body = harness.mission(OP.PUT_POLICY, args, "second")
    assert status == 404 and not leaks(body, "demotion", created["owner_id"])
    status, body = harness.mission(OP.PUT_POLICY, booking, "second")
    assert status == 403 and code(body) == "forbidden"


def test_organization_reader_and_owner_semantics_are_unchanged(harness: Harness):
    world = harness.world
    harness.access("restrict", "restricted")  # A restricted peer does not narrow others.
    for who, capabilities in (
        ("reader", ["registry:read"]),
        ("owner", ["registry:read", "registry:write"]),
    ):
        grant = harness.session(who)["organizations"][0]
        assert grant == {
            "organization_id": str(world.org),
            "capabilities": capabilities,
            "access": "organization",
            "product_ids": None,
        }
        org = {"organization_id": str(world.org)}
        _, products = harness.registry(
            "GET", "/organizations/{organization_id}/products", "list_products", org, who
        )
        assert {p["product_id"] for p in products["items"]} == {
            str(world.shop),
            str(world.booking),
        }
        for product in (world.shop, world.booking):
            for operation in READS:
                status, _ = harness.mission(operation, harness.args(operation, product), who)
                assert status == 200, (who, operation)
    status, body = harness.mission(OP.PAUSE, harness.args(OP.PAUSE, world.shop), "reader")
    assert code(body) == "forbidden"


def test_operator_tool_refuses_widening_and_foreign_products(harness: Harness):
    world = harness.world
    with pytest.raises(AccessError, match="restrict first"):
        harness.access("grant", "restricted", world.booking)
    with pytest.raises(AccessError, match="covers the organization"):
        harness.access("restrict", "reader")
    with pytest.raises(AccessError, match="covers the organization"):
        harness.access("grant", "reader", world.booking)
    harness.access("restrict", "restricted")
    with pytest.raises(AccessError, match="not found"):
        harness.access("grant", "restricted", world.shop2)
    assert harness.access("show", "restricted")["product_ids"] == []
    assert harness.access("show", "reader")["role"] == "reader"


def test_schema_enforces_grant_invariants_and_runtime_cannot_write(harness: Harness):
    world = harness.world
    harness.access("restrict", "restricted")
    harness.access("grant", "restricted", world.booking)
    admin = world.database.admin_url
    reader = world.reader.principal_id
    # Grants attach only to product_reader memberships of the same organization.
    with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(admin) as conn:
        conn.execute(
            "INSERT INTO membership_products VALUES (%s, %s, 'product_reader', %s)",
            (world.org, reader, world.booking),
        )
    with pytest.raises(psycopg.errors.CheckViolation), psycopg.connect(admin) as conn:
        conn.execute(
            "INSERT INTO membership_products VALUES (%s, %s, 'reader', %s)",
            (world.org, reader, world.booking),
        )
    with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(admin) as conn:
        conn.execute(
            "INSERT INTO membership_products VALUES (%s, 'booking-reader', 'product_reader', %s)",
            (world.org, world.shop2),
        )
    # A restricted membership with grants cannot silently become organization-wide.
    with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(admin) as conn:
        conn.execute("UPDATE memberships SET role = 'reader' WHERE principal_id = 'booking-reader'")
    with pytest.raises(psycopg.errors.CheckViolation), psycopg.connect(admin) as conn:
        conn.execute(
            "INSERT INTO memberships VALUES (%s, 'x-' || gen_random_uuid(), 'admin')", (world.org,)
        )
    runtime = world.database.runtime_url
    for statement in (
        "INSERT INTO membership_products VALUES (%s, 'booking-reader', 'product_reader', %s)",
        "DELETE FROM membership_products WHERE organization_id = %s AND product_id = %s",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), psycopg.connect(runtime) as conn:
            conn.execute(statement, (world.org, world.shop))
    with psycopg.connect(runtime) as conn:
        rows = conn.execute("SELECT product_id FROM membership_products").fetchall()
    assert rows == [(world.booking,)]


def test_migration_preserves_existing_roles_and_downgrade_never_widens():
    with provision_database(migrate=False) as fresh:
        config = Config()
        config.set_main_option("script_location", str(Path(migrate.__file__).parent / "migrations"))
        url = make_url(fresh.migration_url).set(drivername="postgresql+psycopg")

        def stage(target: str, down: bool = False) -> None:
            with create_engine(url, poolclass=NullPool).connect() as connection:
                with connection.begin():
                    config.attributes["connection"] = connection
                    (command.downgrade if down else command.upgrade)(config, target)

        stage("0007_environment_leases")  # The previous schema with live memberships.
        organization, product = uuid4(), uuid4()
        with psycopg.connect(fresh.admin_url) as conn:
            conn.execute(
                "INSERT INTO organizations (id, key, display_name) VALUES (%s, %s, 'Synthetic')",
                (organization, "org-" + uuid4().hex[:8]),
            )
            conn.execute(
                "INSERT INTO products (id, organization_id, key, display_name) "
                "VALUES (%s, %s, 'booking', 'Booking')",
                (product, organization),
            )
            conn.execute(
                "INSERT INTO memberships VALUES (%s, 'legacy-owner', 'owner'), "
                "(%s, 'legacy-reader', 'reader')",
                (organization, organization),
            )
        upgrade(fresh.migration_url, fresh.runtime_role)
        with psycopg.Connection[dict[str, Any]].connect(
            fresh.runtime_url, row_factory=dict_row
        ) as conn:
            assert accesses(conn, "legacy-owner") == [(organization, Access(Role.OWNER))]
            assert accesses(conn, "legacy-reader") == [(organization, Access(Role.READER))]
        with psycopg.Connection[dict[str, Any]].connect(
            fresh.migration_url, row_factory=dict_row
        ) as conn:
            run(conn, "restrict", organization, "booking-reader")
            run(conn, "grant", organization, "booking-reader", product)
        # A restricted membership blocks the downgrade instead of becoming a reader.
        with pytest.raises(DBAPIError, match="remove product_reader memberships"):
            stage("0007_environment_leases", down=True)
        with psycopg.Connection[dict[str, Any]].connect(
            fresh.migration_url, row_factory=dict_row
        ) as conn:
            run(conn, "remove", organization, "booking-reader")
        stage("0007_environment_leases", down=True)
        with psycopg.connect(fresh.admin_url) as conn:
            rows = conn.execute(
                "SELECT principal_id, role FROM memberships ORDER BY principal_id"
            ).fetchall()
            assert rows == [("legacy-owner", "owner"), ("legacy-reader", "reader")]
            assert conn.execute("SELECT to_regclass('membership_products')").fetchone() == (None,)
