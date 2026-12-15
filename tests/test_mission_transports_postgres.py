"""REST and MCP mission commands, views and policy controls over PostgreSQL (#47).

Each test provisions fresh random databases on an explicitly configured loopback
server (see ``tests.postgres_support``) and drives the real FastAPI application
through both transports. Every call made on one transport is repeated on the other
with the same request identity, and the bodies must be identical: reads return the
same view, a write repeated with the same request key replays, and failures carry
the same structured error. The synthetic shop fences; the booking target can only
look up. Nothing contacts a real target, a model or the Dapr runtime.
"""

import json
import re
import secrets
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier, Event
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from passish_api.adapters.identity import Settings
from passish_api.adapters.inprocess_workflow import Journal
from passish_api.adapters.mission_http import ROUTES
from passish_api.adapters.mission_views_postgres import PostgresMissionApiStore
from passish_api.adapters.mission_wire import MissionOperation
from passish_api.application.admission import wire
from passish_api.application.admission_contract import encode_terms, encode_work
from passish_api.application.mission_api import MissionApi
from passish_api.application.mission_contract import MissionResult
from passish_api.application.recovery import RecoveryService, RecoverySettings
from passish_api.application.registration_contract import ContractError
from passish_api.application.registry import Principal
from passish_api.domain.admission import PolicyMode
from passish_api.domain.assignment import AssignmentStatus
from passish_api.domain.mission import Command, MissionRejected, MissionState
from passish_api.domain.registry import ErrorCode
from passish_api.main import create_app

from tests.test_mission_postgres import approval, plan
from tests.test_recovery_postgres import (
    RecoverableTarget,
    Recovery,
    lose_response,
    start,
)
from tests.test_recovery_postgres import database as database  # noqa: F401 - fixture
from tests.test_recovery_postgres import target_url as target_url  # noqa: F401 - fixture
from tests.test_runtime_postgres import World

S = MissionState
OP = MissionOperation
MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2025-11-25",
}
ROUTE = {operation: (method, path, status) for method, path, operation, status in ROUTES}
WORKER_ONLY = (
    "begin_planning",
    "submit_plan",
    "start",
    "interrupt",
    "begin_evaluation",
    "complete",
    "fail",
    "finish_cancellation",
    "record_cleanup",
    "coalesce",
    "block",
    "replan",
    "request_approval",
)


class Api:
    """The application under test, its principals and both transports."""

    def __init__(self, rt: Recovery, client: TestClient, tokens: dict[str, str]) -> None:
        self.rt = rt
        self.world: World = rt.world
        self.client = client
        self.tokens = tokens

    # -- transports ------------------------------------------------------------------

    def rest(
        self, operation: MissionOperation, args: dict[str, Any], who: str = "owner", rid: str = ""
    ) -> tuple[int, Any]:
        method, template, _ = ROUTE[operation]
        names = re.findall(r"\{([^}]+)\}", template)
        path = "/api/v1" + template.format(**{name: args[name] for name in names})
        rest = {k: v for k, v in args.items() if k not in names}
        headers = {"Authorization": "Bearer " + self.tokens[who], "X-Request-ID": rid or "rid"}
        if method == "GET":
            response = self.client.get(path, params=rest, headers=headers)
        else:
            response = self.client.request(method, path, json=rest, headers=headers)
        return response.status_code, response.json()

    def mcp(
        self, operation: str, args: dict[str, Any], who: str = "owner", rid: str = ""
    ) -> tuple[bool, Any]:
        headers = {
            **MCP_HEADERS,
            "Authorization": "Bearer " + self.tokens[who],
            "X-Request-ID": rid or "rid",
        }
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": str(operation), "arguments": args},
        }
        result = self.client.post("/mcp", json=body, headers=headers).json()["result"]
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
        return result["isError"], result["structuredContent"]

    def both(
        self,
        operation: MissionOperation,
        args: dict[str, Any],
        who: str = "owner",
        first: str = "rest",
    ) -> tuple[int, Any]:
        """Call both transports with one request identity; bodies must be identical."""

        rid = "rid-" + uuid4().hex[:12]
        if first == "rest":
            status, body = self.rest(operation, args, who, rid)
            failed, content = self.mcp(operation, args, who, rid)
        else:
            failed, content = self.mcp(operation, args, who, rid)
            status, body = self.rest(operation, args, who, rid)
        assert content == body, (operation, body, content)
        assert failed == (status >= 400)
        return status, body

    # -- scope helpers ---------------------------------------------------------------

    def scope(self, product: UUID) -> dict[str, Any]:
        return {"organization_id": str(self.world.org_of(product)), "product_id": str(product)}

    def mission_args(self, product: UUID, mission_id: str, **extra: Any) -> dict[str, Any]:
        return {**self.scope(product), "mission_id": mission_id, **extra}

    def mission(self, product: UUID, mission_id: str) -> dict[str, Any]:
        status, body = self.both(OP.GET, self.mission_args(product, mission_id))
        assert status == 200
        return body

    def revision(self, product: UUID, mission_id: str) -> int:
        revision = self.mission(product, mission_id)["mission"]["state"]["revision"]
        assert isinstance(revision, int)
        return revision

    def count(self, table: str) -> int:
        return self.world.count(table)


@contextmanager
def make_client(
    rt: Recovery, recovery: bool = True
) -> Generator[tuple[TestClient, dict[str, str]]]:
    world = rt.world
    url = world.database.runtime_url
    principals = {
        "owner": world.owner,
        "second": world.second_owner,
        "reader": world.reader,
        "other": world.other,
        "outsider": Principal("outsider-" + uuid4().hex),
    }
    tokens = {name: secrets.token_urlsafe(32) for name in principals}
    identities = {tokens[name]: principal for name, principal in principals.items()}
    views = PostgresMissionApiStore(url)
    admission = wire(views, world.settings, world.clock)
    service = None
    if recovery:
        service = RecoveryService(admission, views, rt.target, RecoverySettings())
    api = MissionApi(admission, views, service)
    with TestClient(create_app(Settings(url, identities), missions=api)) as client:
        yield client, tokens


@pytest.fixture
def world(database) -> World:  # noqa: F811 - rebinds the imported fixture
    return World(database)


@pytest.fixture
def rt(world: World, target_url: str) -> Recovery:  # noqa: F811
    return Recovery(world, RecoverableTarget(target_url, {world.shop, world.shop2}), Journal())


@pytest.fixture
def api(rt: Recovery) -> Generator[Api]:
    with make_client(rt) as (client, tokens):
        yield Api(rt, client, tokens)


@pytest.fixture
def closed(rt: Recovery) -> Generator[Api]:
    """The same database with no recovery target configured."""

    with make_client(rt, recovery=False) as (client, tokens):
        yield Api(rt, client, tokens)


def products(world: World) -> dict[str, UUID]:
    return {"shop": world.shop, "booking": world.booking}


def admit_args(api: Api, product: UUID, key: str, fresh: bool = False) -> dict[str, Any]:
    work = encode_work(api.world.work(product))
    return {**api.scope(product), "request_key": key, "work": work, "fresh": fresh}


def error(body: Any) -> dict[str, Any]:
    return body["error"]


# -- explicit requests ------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["shop", "booking"])
def test_preview_create_approve_inspect_and_cancel_have_identical_outcomes(api: Api, name: str):
    world = api.world
    product = products(world)[name]
    tables = ("missions", "reservations", "work_assignments", "admission_decisions")
    before = {table: api.count(table) for table in tables}

    status, preview = api.both(OP.PREVIEW, admit_args(api, product, "k1"))
    assert status == 200
    assert preview["outcome"] == "created" and preview["blocked"] == []
    assert preview["coalesce_with"] is None
    # A preview neither admits, reserves nor dispatches.
    assert {table: api.count(table) for table in tables} == before

    status, created = api.both(OP.CREATE, admit_args(api, product, "k1"))
    assert status == 201 and created["outcome"] == "created"
    assert created["work_fingerprint"] == preview["work_fingerprint"]
    mission_id = created["mission"]["mission_id"]
    assert api.count("missions") == before["missions"] + 1  # The MCP call replayed.

    status, conflict = api.both(OP.CREATE, admit_args(api, product, "k1", fresh=True))
    assert status == 409 and error(conflict)["code"] == "request_conflict"
    assert error(conflict)["details"]["reason"] == "request_conflict"

    # Planning belongs to the planner, not to these transports.
    admitted = world.service.missions.get(world.owner, world.org, product, UUID(mission_id))
    current = world.service.missions.command(
        world.owner, world.org, product, UUID(mission_id), "p1", Command.BEGIN_PLANNING, 1, {}
    )
    current = world.run(current, Command.SUBMIT_PLAN, {"plan": plan()})
    assert current.mission.state is S.AWAITING_APPROVAL and admitted.revision == 1
    revision = current.mission.revision

    decision = {**approval(), "request_key": "a1", "expected_revision": revision}
    args = api.mission_args(product, mission_id, **decision)
    for who, code in (("reader", "forbidden"), ("outsider", "not_found"), ("other", "not_found")):
        status, denied = api.both(OP.APPROVE, args, who)
        assert error(denied)["code"] == code
    stale = api.mission_args(product, mission_id, **{**decision, "expected_revision": 1})
    status, body = api.both(OP.APPROVE, stale)
    assert status == 409 and error(body)["code"] == "stale_revision"
    status, approved = api.both(OP.APPROVE, args, first="mcp")
    assert status == 200 and approved["event_id"] is not None
    assert approved["mission"]["state"]["state"] == "queued"
    approver = approved["mission"]["state"]["approval"]["approver_id"]
    assert approver == world.owner.principal_id

    view = api.mission(product, mission_id)
    assert view["admission"]["work"] == encode_work(world.work(product))
    tasks = {task["task_id"]: task for task in view["tasks"]}
    assert tasks["seed"]["after"] == [] and tasks["order"]["after"] == ["seed"]
    assert tasks["order"]["actions"] == ["submit_order"]
    assert view["budget"]["capacity"] == {"browser_slots": 3, "worker_slots": 3}
    assert view["holds"] == [] and view["recovery"] == {"unknown_effect": False, "rounds": []}
    assert api.both(OP.GET, api.mission_args(product, mission_id), "reader")[1] == view

    api.rt.relay.consume_outbox()  # Enqueue the ready seed task.
    status, queue = api.both(OP.QUEUE, api.scope(product), "reader")
    assert status == 200
    assert [i["assignment"]["task_id"] for i in queue["items"]] == ["seed"]
    assert queue["items"][0]["mission_state"] == "queued"

    status, listed = api.both(OP.LIST, {**api.scope(product), "state": ["queued"]}, "reader")
    assert [item["mission_id"] for item in listed["items"]] == [mission_id]
    status, none = api.both(OP.LIST, {**api.scope(product), "state": ["completed"]}, "reader")
    assert none == {"items": [], "next_cursor": None}

    cancel = api.mission_args(
        product,
        mission_id,
        request_key="c1",
        expected_revision=approved["mission"]["state"]["revision"],
        detail="operator stop",
    )
    status, cancelled = api.both(OP.CANCEL, cancel)
    assert cancelled["mission"]["state"]["state"] == "cancelling"
    assert cancelled["mission"]["state"]["reason"] == {
        "code": "operator_request",
        "detail": "operator stop",
    }
    status, history = api.both(OP.HISTORY, api.mission_args(product, mission_id), "reader")
    assert [e["command"] for e in history["items"]] == [
        "create",
        "begin_planning",
        "submit_plan",
        "approve",
        "cancel",
    ]
    assert history["items"][-1]["correlation_id"] == "c1"
    assert history["next_after_revision"] is None

    # The same mission is invisible from a sibling product and another organization.
    sibling = world.booking if product == world.shop else world.shop
    status, hidden = api.both(OP.GET, api.mission_args(sibling, mission_id))
    assert status == 404 and error(hidden)["code"] == "not_found"
    status, hidden = api.both(OP.GET, api.mission_args(world.shop2, mission_id), "other")
    assert status == 404


def test_parity_check_is_sensitive_negative_control(api: Api):
    """Bodies differ when the request identity differs, so equality is not vacuous."""

    args = admit_args(api, api.world.shop, "")
    status, body = api.rest(OP.CREATE, args, rid="first")
    failed, content = api.mcp(OP.CREATE, args, rid="second")
    assert status == 422 and failed and content != body
    assert error(body)["request_id"] == "first" and error(content)["request_id"] == "second"
    assert error(body)["details"] == error(content)["details"]


def test_roles_isolation_and_revocation_before_replay(api: Api):
    world = api.world
    shop, booking = world.shop, world.booking
    # Equal request keys in two products are independent requests.
    _, in_shop = api.both(OP.CREATE, admit_args(api, shop, "same"))
    _, in_booking = api.both(OP.CREATE, admit_args(api, booking, "same"))
    assert in_shop["mission"]["mission_id"] != in_booking["mission"]["mission_id"]
    mission_id = in_shop["mission"]["mission_id"]

    # Readers read; only owners change; non-members learn nothing.
    assert api.both(OP.GET, api.mission_args(shop, mission_id), "reader")[0] == 200
    for operation, args in (
        (OP.CREATE, admit_args(api, shop, "reader-key")),
        (OP.PREVIEW, admit_args(api, shop, "reader-key")),
        (OP.CANCEL, api.mission_args(shop, mission_id, request_key="r", expected_revision=1)),
        (OP.RECONCILE, api.mission_args(shop, mission_id, request_key="r", expected_revision=1)),
    ):
        status, body = api.both(operation, args, "reader")
        assert status == 403 and error(body)["code"] == "forbidden", operation
        for who in ("outsider", "other"):
            status, body = api.both(operation, args, who)
            assert status == 404 and error(body)["code"] == "not_found", (operation, who)
    for operation in (OP.LIST, OP.QUEUE, OP.STATUS, OP.LIST_POLICIES):
        status, body = api.both(operation, api.scope(shop), "outsider")
        assert status == 404, operation
        assert api.both(operation, api.scope(shop), "reader")[0] == 200, operation
    status, body = api.both(OP.GET, api.mission_args(shop, mission_id), "other")
    assert status == 404

    # Keyset paging returns each mission once, oldest first, with an opaque cursor.
    _, later = api.both(OP.CREATE, admit_args(api, shop, "page-2", fresh=True))
    seen, cursor = [], None
    while True:
        page = {**api.scope(shop), "limit": 1} | ({"cursor": cursor} if cursor else {})
        status, listed = api.both(OP.LIST, page, "reader")
        seen += [item["mission_id"] for item in listed["items"]]
        cursor = listed["next_cursor"]
        if cursor is None:
            break
        assert "+" not in cursor
    assert sorted(seen) == sorted([mission_id, later["mission"]["mission_id"]])
    assert len(seen) == 2
    status, body = api.both(OP.LIST, {**api.scope(shop), "cursor": "not-a-cursor"})
    assert status == 422 and error(body)["details"]["fields"][0]["path"] == "/cursor"

    # A second owner's recorded request stops replaying once the membership is revoked.
    second = admit_args(api, shop, "revocable", fresh=True)
    status, first = api.both(OP.CREATE, second, "second")
    assert status == 201
    with psycopg.connect(world.database.admin_url) as conn:
        conn.execute(
            "DELETE FROM memberships WHERE organization_id = %s AND principal_id = %s",
            (world.org, world.second_owner.principal_id),
        )
    missions = api.count("missions")
    status, body = api.both(OP.CREATE, second, "second")
    assert status == 404 and error(body)["code"] == "not_found"
    assert "mission" not in json.dumps(body["error"]["details"])
    status, body = api.both(
        OP.GET, api.mission_args(shop, first["mission"]["mission_id"]), "second"
    )
    assert status == 404
    assert api.count("missions") == missions

    # Authentication comes before anything else on both transports.
    assert (
        api.client.get(f"/api/v1/organizations/{world.org}/products/{shop}/missions").status_code
        == 401
    )
    assert api.client.post("/mcp", json={}).status_code == 401


def test_stable_validation_errors_with_field_paths(api: Api):
    shop = api.world.shop
    args = admit_args(api, shop, "v1")
    args["work"] = {**args["work"], "objective": 7}
    status, body = api.both(OP.CREATE, args)
    assert status == 422
    assert error(body)["details"]["fields"] == [
        {"path": "/work/objective", "reason": "invalid_format", "detail": "must be a string"}
    ]
    args = {**admit_args(api, shop, "v2"), "tenant": "elsewhere"}
    status, body = api.both(OP.CREATE, args)
    assert error(body)["details"]["fields"] == [{"path": "/tenant", "reason": "unknown_field"}]
    args = api.mission_args(shop, str(uuid4()), request_key="x", expected_revision=0)
    status, body = api.both(OP.PAUSE, args)
    assert error(body)["details"]["fields"] == [
        {"path": "/expected_revision", "reason": "out_of_range"}
    ]
    status, body = api.both(OP.LIST, {**api.scope(shop), "state": ["sleeping"]})
    assert status == 422 and error(body)["details"]["fields"][0]["path"] == "/state/0"


# -- running work, pause and reconciliation ---------------------------------------------------


@pytest.mark.parametrize("name", ["shop", "booking"])
def test_pause_and_resume_a_running_mission(api: Api, name: str):
    rt, world = api.rt, api.world
    product = products(world)[name]
    queued = start(world, product, "pause-" + name)
    mission_id = queued.mission.ref.mission_id
    rt.relay.consume_outbox()
    assert rt.claim_all(rt.worker_for(product)) != []  # Claiming starts the mission.
    revision = api.revision(product, mission_id)
    pause = api.mission_args(product, mission_id, request_key="pause", expected_revision=revision)
    status, paused = api.both(OP.PAUSE, pause)
    assert status == 200 and paused["mission"]["state"]["state"] == "paused"
    resume = api.mission_args(
        product, mission_id, request_key="resume", expected_revision=revision + 1
    )
    status, resumed = api.both(OP.RESUME, resume, first="mcp")
    assert resumed["mission"]["state"]["state"] == "queued"
    status, again = api.both(OP.PAUSE, {**pause, "request_key": "pause-again"})
    assert status == 409 and error(again)["code"] == "stale_revision"
    sibling = world.booking if product == world.shop else world.shop
    for who in ("owner", "reader"):
        _, queue = api.both(OP.QUEUE, api.scope(sibling), who)
        assert all(i["assignment"]["mission_id"] != mission_id for i in queue["items"])
    _, queue = api.both(OP.QUEUE, api.scope(product), "reader")
    assert {i["assignment"]["mission_id"] for i in queue["items"]} == {mission_id}


@pytest.mark.parametrize("name", ["shop", "booking"])
def test_reconcile_uses_target_evidence_and_replays(api: Api, closed: Api, name: str):
    rt, world = api.rt, api.world
    product = products(world)[name]
    lease = rt.to_order(product, "order-" + name)
    lose_response(rt, lease)  # Committed at the target; the response was lost.
    mission_id = lease.mission_id
    view = api.mission(product, mission_id)
    assert view["mission"]["state"]["state"] == "recovering"
    revision = view["mission"]["state"]["revision"]
    args = api.mission_args(product, mission_id, request_key="r1", expected_revision=revision)

    # No caller can assert an outcome or a fence.
    for field, value in (("result", "absent"), ("fenced_through", 9), ("proof", "no_intent")):
        status, body = api.both(OP.RECONCILE, {**args, field: value})
        assert status == 422
        assert error(body)["details"]["fields"] == [
            {"path": f"/{field}", "reason": "unknown_field"}
        ]
    # Without a configured target, reconciliation fails closed.
    status, body = closed.both(OP.RECONCILE, args)
    assert status == 503 and error(body)["details"]["reason"] == "recovery_target_unconfigured"
    status, body = api.both(OP.RECONCILE, {**args, "expected_revision": revision - 1})
    assert status == 409 and error(body)["code"] == "stale_revision"
    status, body = api.both(OP.RECONCILE, args, "reader")
    assert status == 403
    assert rt.target.reconcile_calls == 0 and api.count("recovery_rounds") == 0

    status, settled = api.both(OP.RECONCILE, args)  # The MCP call replays.
    assert status == 200 and settled["event_id"] is None
    assert rt.target.reconcile_calls == 1 and api.count("recovery_rounds") == 1
    assert settled["mission"]["state"]["unknown_effect"] is False
    assert settled["mission"]["state"]["state"] != "recovering"
    assert world.assignment(lease).status is AssignmentStatus.COMPLETED
    assert rt.target.count("submissions", lease.operation_key) == 1
    assert rt.target.count("effects", lease.operation_key) == 1

    current = settled["mission"]["state"]["revision"]
    status, nothing = api.both(
        OP.RECONCILE, {**args, "request_key": "r2", "expected_revision": current}
    )
    assert status == 409 and error(nothing)["details"]["reason"] == "illegal_transition"
    status, conflict = api.both(OP.RECONCILE, {**args, "expected_revision": current})
    assert status == 409 and error(conflict)["code"] == "request_conflict"
    assert rt.target.reconcile_calls == 1

    view = api.mission(product, mission_id)
    (round_,) = view["recovery"]["rounds"]
    assert round_["result"] == "present" and round_["decision"] == "completed"
    assert round_["assignment_id"] == lease.assignment_id and round_["generation"] == 1
    status, activity = api.both(OP.ACTIVITY, api.mission_args(product, mission_id), "reader")
    assert "recovery.round" in {entry["event_type"] for entry in activity["items"]}

    # Rounds, holds and assignments belong to their own mission only.
    _, other = api.both(OP.CREATE, admit_args(api, product, "unrelated", fresh=True))
    unrelated = api.mission(product, other["mission"]["mission_id"])
    assert unrelated["recovery"]["rounds"] == [] and unrelated["assignments"] == []
    assert unrelated["holds"] == []

    # Revoking the owner's membership stops the recorded outcome from replaying.
    with psycopg.connect(world.database.admin_url) as conn:
        conn.execute(
            "UPDATE memberships SET role = 'reader' WHERE organization_id = %s "
            "AND principal_id = %s",
            (world.org, world.owner.principal_id),
        )
    status, body = api.both(OP.RECONCILE, args)
    assert status == 403 and error(body)["code"] == "forbidden"


def test_reconcile_refuses_without_uncertain_work(api: Api):
    world = api.world
    _, created = api.both(OP.CREATE, admit_args(api, world.shop, "idle"))
    mission_id = created["mission"]["mission_id"]
    args = api.mission_args(world.shop, mission_id, request_key="r", expected_revision=1)
    status, body = api.both(OP.RECONCILE, args)
    assert status == 409 and error(body)["details"]["reason"] == "illegal_transition"
    assert api.rt.target.reconcile_calls == 0


# -- policies ------------------------------------------------------------------------------


def policy_events(api: Api) -> int:
    with psycopg.connect(api.world.database.admin_url) as conn:
        row = conn.execute(
            "SELECT count(*) FROM admission_log WHERE event_type LIKE 'policy.%'"
        ).fetchone()
    assert row is not None and isinstance(row[0], int)
    return row[0]


def control(api: Api, policy: dict[str, Any], status: str, version: int, key: str) -> Any:
    args = {**policy, "status": status, "expected_version": version, "request_key": key}
    return api.both(OP.SET_POLICY_STATUS, args)


def test_policy_pause_is_distinct_from_mission_cancellation(api: Api):
    world = api.world
    shop = world.shop
    terms = encode_terms(world.terms(shop, mode=PolicyMode.PREAUTHORIZED))
    policy = {**api.scope(shop), "policy_id": "release-check"}
    create = {**policy, "terms": terms, "request_key": "create"}
    status, body = api.both(OP.PUT_POLICY, create, "reader")
    assert status == 403
    status, created = api.both(OP.PUT_POLICY, create)  # The MCP call replays.
    assert status == 200 and created["status"] == "disabled"
    assert (created["revision"], created["version"]) == (1, 1)
    status, body = api.both(OP.PUT_POLICY, {**create, "request_key": "create-again"})
    assert status == 409 and error(body)["code"] == "stale_revision"
    assert api.both(OP.GET_POLICY, policy, "reader")[1] == created

    status, enabled = control(api, policy, "enabled", 1, "enable")
    assert enabled["status"] == "enabled" and enabled["version"] == 2
    admitted = world.occur(shop)
    mission_id = admitted.mission.ref.mission_id
    before = api.mission(shop, mission_id)["mission"]

    status, paused = control(api, policy, "suspended", 2, "pause")
    assert paused["status"] == "suspended" and paused["version"] == 3
    assert paused["revision"] == 1  # Admitted work keeps the grant revision it was bound to.
    assert api.mission(shop, mission_id)["mission"] == before  # Pausing a policy is not a cancel.
    status, listed = api.both(OP.LIST_POLICIES, api.scope(shop), "reader")
    assert [p["status"] for p in listed["items"]] == ["suspended"]

    status, revoked = control(api, policy, "revoked", 3, "revoke")
    assert revoked["status"] == "revoked" and revoked["version"] == 4
    after = api.mission(shop, mission_id)["mission"]["state"]
    assert after["state"] == "cancelling" and after["reason"]["code"] == "policy_revoked"
    status, body = control(api, policy, "enabled", 4, "re-enable")
    assert status == 409 and error(body)["details"]["reason"] == "policy_state"


def test_policy_controls_are_versioned_against_aba(api: Api):
    world = api.world
    shop = world.shop
    terms = encode_terms(world.terms(shop, mode=PolicyMode.PREAUTHORIZED))
    policy = {**api.scope(shop), "policy_id": "aba"}
    status, _ = api.both(OP.PUT_POLICY, {**policy, "terms": terms, "request_key": "c"})
    assert status == 200
    assert control(api, policy, "enabled", 1, "e1")[1]["version"] == 2
    admitted = world.occur(shop, "aba", "aba-1")
    mission_id = admitted.mission.ref.mission_id
    before = api.mission(shop, mission_id)["mission"]
    assert control(api, policy, "suspended", 2, "s1")[1]["version"] == 3
    events = policy_events(api)

    # A delayed duplicate enable read version 1: it cannot resume stewardship.
    status, body = control(api, policy, "enabled", 1, "e1-delayed")
    assert status == 409 and error(body)["code"] == "stale_revision"
    # A delayed revoke read version 2: it cannot override the later pause either.
    status, body = control(api, policy, "revoked", 2, "r-delayed")
    assert status == 409 and error(body)["code"] == "stale_revision"
    # Re-sending the first enable replays its recorded response and changes nothing.
    status, replayed = control(api, policy, "enabled", 1, "e1")
    assert status == 200 and (replayed["status"], replayed["version"]) == ("enabled", 2)
    # The same key with changed input is a conflict, never a second write.
    status, body = control(api, policy, "enabled", 3, "e1")
    assert status == 409 and error(body)["code"] == "request_conflict"
    status, current = api.both(OP.GET_POLICY, policy, "reader")
    assert (current["status"], current["version"]) == ("suspended", 3)
    assert policy_events(api) == events
    assert api.mission(shop, mission_id)["mission"] == before  # Pausing never cancels.

    # Terms writes are versioned too, and an equal-terms revision still advances.
    revise = {**policy, "terms": terms, "expected_version": 3, "request_key": "t1"}
    status, revised = api.both(OP.PUT_POLICY, revise)
    assert (revised["revision"], revised["version"]) == (2, 4)
    status, body = api.both(OP.PUT_POLICY, {**revise, "request_key": "t1-delayed"})
    assert status == 409 and error(body)["code"] == "stale_revision"
    status, body = api.both(OP.PUT_POLICY, {**revise, "terms": {**terms, "cooldown_s": 7}})
    assert status == 409 and error(body)["code"] == "request_conflict"
    # Re-enabling at the current version works; its grant is the new revision only.
    status, resumed = control(api, policy, "enabled", 4, "e2")
    assert (resumed["status"], resumed["version"], resumed["revision"]) == ("enabled", 5, 2)
    assert api.mission(shop, mission_id)["mission"] == before

    # A repeated control at the current version is a recorded no-op: no new version.
    events = policy_events(api)
    status, same = control(api, policy, "enabled", 5, "e3")
    assert status == 200 and same["version"] == 5 and policy_events(api) == events

    # Missing keys and versions are input errors with stable paths on both transports.
    status, body = api.both(OP.SET_POLICY_STATUS, {**policy, "status": "enabled"})
    assert status == 422
    paths = {f["path"] for f in error(body)["details"]["fields"]}
    assert paths == {"/request_key", "/expected_version"}


def test_policy_request_keys_are_scoped_and_rechecked(api: Api):
    world = api.world
    shop, booking = world.shop, world.booking
    created = {}
    for product in (shop, booking):
        args = {
            **api.scope(product),
            "policy_id": "scoped",
            "terms": encode_terms(world.terms(product)),
            "request_key": "same",
        }
        status, created[product] = api.both(OP.PUT_POLICY, args, "second")
        assert status == 200  # Equal keys in two products are independent requests.
    # The database refuses a control change that does not advance the version.
    with pytest.raises(psycopg.errors.CheckViolation):
        with psycopg.connect(world.database.admin_url) as conn:
            conn.execute(
                "UPDATE mission_policies SET document = jsonb_set(document, '{status}', "
                "'\"enabled\"') WHERE product_id = %s AND policy_id = 'scoped'",
                (shop,),
            )
    with pytest.raises(psycopg.errors.CheckViolation):
        with psycopg.connect(world.database.admin_url) as conn:
            conn.execute(
                "UPDATE mission_policies SET document = jsonb_set(document, '{version}', '3') "
                "WHERE product_id = %s AND policy_id = 'scoped'",
                (shop,),
            )
    # A recorded policy write stops replaying once the membership is revoked.
    with psycopg.connect(world.database.admin_url) as conn:
        conn.execute(
            "DELETE FROM memberships WHERE organization_id = %s AND principal_id = %s",
            (world.org, world.second_owner.principal_id),
        )
    args = {
        **api.scope(shop),
        "policy_id": "scoped",
        "terms": encode_terms(world.terms(shop)),
        "request_key": "same",
    }
    status, body = api.both(OP.PUT_POLICY, args, "second")
    assert status == 404 and "scoped" not in json.dumps(body)


# -- product status and worker boundaries ------------------------------------------------------


def test_product_status_reports_scoped_workers_and_unavailable_liveness(api: Api):
    world = api.world
    status, shop = api.both(OP.STATUS, api.scope(world.shop), "reader")
    assert status == 200
    workers = {w["worker_id"] for w in shop["workers"]}
    assert workers == {world.workers["shop"], world.workers["both"]}
    assert all(w["liveness"] is None for w in shop["workers"])
    assert shop["unavailable"] == ["worker_liveness_untracked"]
    assert shop["budget"]["product"]["capacity"] == {"browser_slots": 4, "worker_slots": 4}
    assert [e["environment_id"] for e in shop["environments"]] == [str(world.env[world.shop])]
    _, booking = api.both(OP.STATUS, api.scope(world.booking), "reader")
    assert world.workers["shop"] not in {w["worker_id"] for w in booking["workers"]}


def test_worker_and_runtime_operations_are_not_exposed(api: Api):
    world = api.world
    headers = {**MCP_HEADERS, "Authorization": "Bearer " + api.tokens["owner"]}
    listed = api.client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=headers
    ).json()["result"]["tools"]
    names = {tool["name"] for tool in listed}
    for command in (*WORKER_ONLY, "claim", "heartbeat", "receive", "record_readiness"):
        assert not any(command in name for name in names - {"list_mission_queue"}), command
    tools = {tool["name"]: tool for tool in listed}
    assert tools["cancel_mission"]["annotations"]["destructiveHint"] is True
    assert tools["get_mission"]["annotations"]["readOnlyHint"] is True
    assert "result" not in tools["reconcile_mission"]["inputSchema"]["properties"]
    _, created = api.both(OP.CREATE, admit_args(api, world.shop, "w"))
    base = f"/api/v1/organizations/{world.org}/products/{world.shop}/missions/"
    base += created["mission"]["mission_id"]
    auth = {"Authorization": "Bearer " + api.tokens["owner"]}
    for command in WORKER_ONLY:
        assert api.client.post(f"{base}/{command}", json={}, headers=auth).status_code in (
            404,
            405,
        )
    failed, body = api.mcp("submit_plan", {})
    assert failed and error(body)["code"] == "invalid_input"


def test_concurrent_reconciles_with_one_key_settle_once_and_agree(api: Api):
    rt, world = api.rt, api.world
    lease = rt.to_order(world.shop, "concurrent")
    lose_response(rt, lease)
    revision = api.revision(world.shop, lease.mission_id)
    args = api.mission_args(
        world.shop, lease.mission_id, request_key="same", expected_revision=revision
    )
    barrier = Barrier(2)

    def call(transport: str) -> Any:
        barrier.wait(5)
        if transport == "rest":
            return api.rest(OP.RECONCILE, args, rid="concurrent")[1]
        return api.mcp(OP.RECONCILE, args, rid="concurrent")[1]

    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(call, ("rest", "mcp"))
    assert first == second and "error" not in first
    decisions = [
        r["decision"] for r in api.mission(world.shop, lease.mission_id)["recovery"]["rounds"]
    ]
    assert decisions.count("completed") == 1 and set(decisions) <= {"completed", "superseded"}
    assert rt.target.count("effects", lease.operation_key) == 1
    assert rt.target.count("submissions", lease.operation_key) == 1


class Gate:
    """Holds the first recovery round at a barrier, before or after the real round.

    The real ``RecoveryService.reconcile`` still runs; the gate only decides when the
    calling request continues, so interleavings are deterministic, not timing-based.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, when: str, fail: bool = False) -> None:
        self.reached = Event()
        self.release = Event()
        self.calls = 0
        original = RecoveryService.reconcile

        def wrapped(service: RecoveryService, *args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            first = self.calls == 1
            if first and when == "before":
                self.reached.set()
                assert self.release.wait(10)
            result = original(service, *args, **kwargs)
            if first and when == "after":
                if fail:  # Settled at the target and in the database, then interrupted.
                    raise ContractError(ErrorCode.UNAVAILABLE, {"reason": "interrupted"})
                self.reached.set()
                assert self.release.wait(10)
            return result

        monkeypatch.setattr(RecoveryService, "reconcile", wrapped)


def call(api: Api, transport: str, args: dict[str, Any], rid: str) -> tuple[int, Any]:
    if transport == "rest":
        return api.rest(OP.RECONCILE, args, rid=rid)
    failed, body = api.mcp(OP.RECONCILE, args, rid=rid)
    return (409 if failed else 200), body


def pending_reservations(api: Api) -> int:
    with psycopg.connect(api.world.database.admin_url) as conn:
        row = conn.execute(
            "SELECT count(*) FROM principal_requests WHERE command = 'reconcile' "
            "AND response IS NULL"
        ).fetchone()
    assert row is not None and isinstance(row[0], int)
    return row[0]


@pytest.mark.parametrize("first", ["rest", "mcp"])
def test_identical_retry_between_settlement_and_recording_converges(
    api: Api, monkeypatch: pytest.MonkeyPatch, first: str
):
    rt, world = api.rt, api.world
    lease = rt.to_order(world.shop, "gap-" + first)
    lose_response(rt, lease)
    revision = api.revision(world.shop, lease.mission_id)
    args = api.mission_args(
        world.shop, lease.mission_id, request_key="same", expected_revision=revision
    )
    gate = Gate(monkeypatch, "after")
    second = "mcp" if first == "rest" else "rest"
    with ThreadPoolExecutor(1) as pool:
        held = pool.submit(call, api, first, args, "gap")
        assert gate.reached.wait(10)  # Settled, outcome not yet recorded.
        status, retried = call(api, second, args, "gap")
        gate.release.set()
        original_status, original = held.result(10)
    assert (status, original_status) == (200, 200), (retried, original)
    assert retried == original and retried["mission"]["state"]["unknown_effect"] is False
    assert gate.calls == 1 and rt.target.reconcile_calls == 1
    (round_,) = api.mission(world.shop, lease.mission_id)["recovery"]["rounds"]
    assert round_["decision"] == "completed"
    assert rt.target.count("effects", lease.operation_key) == 1
    assert rt.target.count("submissions", lease.operation_key) == 1
    assert api.both(OP.RECONCILE, args)[1] == original  # Both transports replay it.


def test_interruption_after_settlement_is_recovered_by_the_same_key(
    api: Api, monkeypatch: pytest.MonkeyPatch
):
    rt, world = api.rt, api.world
    lease = rt.to_order(world.shop, "interrupted")
    lose_response(rt, lease)
    revision = api.revision(world.shop, lease.mission_id)
    args = api.mission_args(
        world.shop, lease.mission_id, request_key="retry", expected_revision=revision
    )
    Gate(monkeypatch, "after", fail=True)
    status, body = api.rest(OP.RECONCILE, args)
    assert status == 503 and error(body)["code"] == "unavailable"
    # The key stays reserved with its input; the mission has since moved on.
    assert pending_reservations(api) == 1
    assert api.revision(world.shop, lease.mission_id) > revision
    status, body = api.both(OP.RECONCILE, {**args, "expected_revision": revision + 1})
    assert status == 409 and error(body)["code"] == "request_conflict"
    status, recovered = api.both(OP.RECONCILE, args)  # No new round: nothing is uncertain.
    assert status == 200 and recovered["mission"]["state"]["unknown_effect"] is False
    assert rt.target.reconcile_calls == 1 and api.count("recovery_rounds") == 1
    assert world.assignment(lease).status is AssignmentStatus.COMPLETED


def test_different_input_under_a_reserved_key_conflicts_before_any_round(
    api: Api, monkeypatch: pytest.MonkeyPatch
):
    rt, world = api.rt, api.world
    held_lease = rt.to_order(world.shop, "held")
    lose_response(rt, held_lease)
    other_lease = rt.to_order(world.shop, "other")
    lose_response(rt, other_lease)
    held = api.mission_args(
        world.shop,
        held_lease.mission_id,
        request_key="k",
        expected_revision=api.revision(world.shop, held_lease.mission_id),
    )
    other_revision = api.revision(world.shop, other_lease.mission_id)
    other = api.mission_args(
        world.shop, other_lease.mission_id, request_key="k", expected_revision=other_revision
    )
    gate = Gate(monkeypatch, "before")
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(call, api, "mcp", held, "held")
        assert gate.reached.wait(10)  # Reserved; the target has not been contacted.
        status, body = api.both(OP.RECONCILE, other)
        assert status == 409 and error(body)["code"] == "request_conflict"
        assert rt.target.reconcile_calls == 0
        gate.release.set()
        status, settled = running.result(10)
    assert status == 200 and settled["mission"]["mission_id"] == held_lease.mission_id
    untouched = api.mission(world.shop, other_lease.mission_id)
    assert untouched["recovery"]["rounds"] == []
    assert untouched["mission"]["state"]["revision"] == other_revision
    assert world.assignment(other_lease).status is AssignmentStatus.UNCERTAIN
    status, _ = api.both(OP.RECONCILE, {**other, "request_key": "k2"})
    assert status == 200


def test_conflicting_command_keys_and_cancellation_during_uncertainty(api: Api):
    rt, world = api.rt, api.world
    lease = rt.to_order(world.booking, "cancel-uncertain")
    lose_response(rt, lease)
    revision = api.revision(world.booking, lease.mission_id)
    cancel = api.mission_args(
        world.booking, lease.mission_id, request_key="stop", expected_revision=revision, detail=""
    )
    status, cancelled = api.both(OP.CANCEL, cancel)
    state = cancelled["mission"]["state"]
    assert state["state"] == "cancelling" and state["unknown_effect"] is True
    status, body = api.both(OP.CANCEL, {**cancel, "detail": "changed"})
    assert status == 409 and error(body)["code"] == "request_conflict"
    # Cancellation cannot finish while the effect is unsettled (#46).
    with pytest.raises(MissionRejected):
        world.run(
            _result(world, world.booking, lease.mission_id),
            Command.FINISH_CANCELLATION,
            {"evidence": "incomplete"},
        )
    reconcile = {**cancel, "request_key": "settle", "expected_revision": revision + 1}
    reconcile.pop("detail")
    status, settled = api.both(OP.RECONCILE, reconcile)
    state = settled["mission"]["state"]
    assert status == 200 and state["state"] == "cancelling" and state["unknown_effect"] is False
    # Booking cannot fence; the committed booking is found and nothing is resubmitted.
    assert rt.target.count("submissions", lease.operation_key) == 1
    assert rt.target.count("effects", lease.operation_key) == 1


def _result(world: World, product: UUID, mission_id: str) -> MissionResult:
    mission = world.service.missions.get(world.owner, world.org, product, UUID(mission_id))
    return MissionResult(mission, None)
