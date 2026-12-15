"""Mission transport contract without a database: vocabulary, mapping and fail-closed (#47)."""

import secrets
from collections.abc import Generator
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from passish_api.adapters.identity import Settings
from passish_api.adapters.mission_http import ROUTES
from passish_api.adapters.mission_wire import (
    DESTRUCTIVE,
    INPUTS,
    READ_ONLY,
    STATUS,
    ErrorKind,
    MissionOperation,
    WireError,
    translate,
    validate,
)
from passish_api.application.mission import InvalidArgument
from passish_api.application.mission_api import MissionApi, PrincipalCommand
from passish_api.application.registration_contract import ContractError
from passish_api.application.registry import Principal
from passish_api.domain.admission import AdmissionRejected, AdmissionRejection
from passish_api.domain.assignment import (
    AssignmentRejected,
    AssignmentRejection,
    AssignmentStatus,
)
from passish_api.domain.mission import Command, MissionRejected, RejectionCode
from passish_api.domain.registry import Access, ErrorCode, Role
from passish_api.main import create_app

SCOPE = {
    "organization_id": "00000000-0000-4000-8000-000000000001",
    "product_id": "00000000-0000-4000-8000-000000000002",
}


def test_every_operation_has_one_route_input_and_annotation():
    assert set(INPUTS) == set(MissionOperation)
    routed = [operation for _, _, operation, _ in ROUTES]
    assert sorted(routed) == sorted(MissionOperation)
    assert READ_ONLY.isdisjoint(DESTRUCTIVE)
    assert {route[0] for route in ROUTES} <= {"GET", "POST", "PUT"}
    assert all(
        method == "GET" for method, _, op, _ in ROUTES if op in READ_ONLY - {"preview_mission"}
    )


def test_principal_commands_exclude_worker_and_runtime_commands():
    assert {c.value for c in PrincipalCommand} == {"pause", "resume", "cancel", "approve", "deny"}
    assert Command.RECONCILE.value not in {c.value for c in PrincipalCommand}
    assert all(
        not op.value.startswith(("claim", "complete", "heartbeat")) for op in MissionOperation
    )


@pytest.mark.parametrize(
    "error,kind,details",
    [
        (ContractError(ErrorCode.NOT_FOUND), ErrorKind.NOT_FOUND, {}),
        (ContractError(ErrorCode.FORBIDDEN), ErrorKind.FORBIDDEN, {}),
        (
            ContractError(ErrorCode.UNAVAILABLE, {"retryable": True}),
            ErrorKind.UNAVAILABLE,
            {"retryable": True},
        ),
        (
            InvalidArgument("/arguments/work/limits", "required"),
            ErrorKind.INVALID_INPUT,
            {"fields": [{"path": "/work/limits", "reason": "required", "detail": "required"}]},
        ),
        (
            InvalidArgument("/terms/expires_at", "must be an RFC 3339 time"),
            ErrorKind.INVALID_INPUT,
            {
                "fields": [
                    {
                        "path": "/terms/expires_at",
                        "reason": "invalid_format",
                        "detail": "must be an RFC 3339 time",
                    }
                ]
            },
        ),
        (
            MissionRejected(RejectionCode.STALE_REVISION, "x"),
            ErrorKind.STALE_REVISION,
            {"reason": "stale_revision", "detail": "x"},
        ),
        (
            MissionRejected(RejectionCode.REQUEST_CONFLICT, "x"),
            ErrorKind.REQUEST_CONFLICT,
            {"reason": "request_conflict", "detail": "x"},
        ),
        (
            MissionRejected(RejectionCode.UNRESOLVED_EFFECT, "x"),
            ErrorKind.REJECTED,
            {"reason": "unresolved_effect", "detail": "x"},
        ),
        (
            AdmissionRejected(AdmissionRejection.BUDGET_UNCONFIGURED, "x"),
            ErrorKind.REJECTED,
            {"reason": "budget_unconfigured", "detail": "x"},
        ),
        (
            AdmissionRejected(AdmissionRejection.STALE_REVISION, "policy changed"),
            ErrorKind.STALE_REVISION,
            {"reason": "stale_revision", "detail": "policy changed"},
        ),
        (
            AssignmentRejected(AssignmentRejection.STALE_GENERATION, "x"),
            ErrorKind.REJECTED,
            {"reason": "stale_generation", "detail": "x"},
        ),
    ],
)
def test_failures_map_to_stable_codes_reasons_and_paths(error, kind, details):
    wire = translate(error)
    assert wire is not None and wire.kind is kind and wire.details == details
    assert STATUS[kind] in (401, 403, 404, 409, 422, 503)


def test_unexpected_errors_are_not_translated():
    assert translate(RuntimeError("boom")) is None


def test_inputs_are_strict_and_never_accept_a_caller_outcome():
    base = {**SCOPE, "mission_id": "00000000-0000-4000-8000-000000000003"}
    command = {**base, "request_key": "k", "expected_revision": 1}
    assert validate(MissionOperation.RECONCILE, command)
    for field in ("result", "fenced_through", "proof", "decision"):
        with pytest.raises(WireError) as raised:
            validate(MissionOperation.RECONCILE, {**command, field: "absent"})
        assert raised.value.details == {
            "fields": [{"path": f"/{field}", "reason": "unknown_field"}]
        }
    with pytest.raises(WireError) as raised:
        validate(MissionOperation.PAUSE, {**command, "expected_revision": "1"})
    assert raised.value.kind is ErrorKind.INVALID_INPUT
    with pytest.raises(WireError):
        validate(MissionOperation.PAUSE, {**command, "request_key": " "})
    with pytest.raises(WireError):
        validate(
            MissionOperation.SET_POLICY_STATUS,
            {**SCOPE, "policy_id": "p", "status": "disabled", "expected_revision": 1},
        )


def test_without_a_database_mission_routes_fail_closed_on_both_transports():
    token = secrets.token_urlsafe(32)
    settings = Settings(None, {token: Principal("synthetic", True)})
    with TestClient(create_app(settings)) as client:
        headers = {"Authorization": "Bearer " + token, "X-Request-ID": "fail-closed"}
        path = f"/api/v1/organizations/{SCOPE['organization_id']}/products/{SCOPE['product_id']}"
        response = client.get(path + "/missions", headers=headers)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "unavailable"
        call = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "list_missions", "arguments": SCOPE},
            },
            headers={
                **headers,
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2025-11-25",
            },
        ).json()["result"]
        assert call["isError"] and call["structuredContent"] == response.json()
        assert client.get(path + "/missions").status_code == 401
        schema = client.get("/openapi.json").json()
        operations = {
            op["operationId"] for item in schema["paths"].values() for op in item.values()
        }
        assert {o.value for o in MissionOperation} <= operations


class _Store:
    """Minimal fake view store: an owner, one mission with one uncertain assignment."""

    def __init__(self) -> None:
        self.recorded: list[object] = []
        self.reserved: dict[object, object] = {}

    @contextmanager
    def transaction(self, read_only: bool = False) -> Generator["_Store"]:
        yield self

    def membership(self, principal_id: str, organization_id: UUID) -> Role:
        return Role.OWNER

    def access(self, principal_id: str, organization_id: UUID) -> Access:
        return Access(Role.OWNER)

    def product_exists(self, organization_id: UUID, product_id: UUID) -> bool:
        return True

    def serialize(self, key: str) -> None:
        pass

    def find_request(self, key: object) -> None:
        return None

    def record_request(self, key: object, stored: object) -> None:
        self.recorded.append(stored)

    def principal_request(self, key: object) -> object | None:
        return self.reserved.get(key)

    def reserve_principal_request(self, key: object, request: object) -> None:
        assert key not in self.reserved
        self.reserved[key] = request

    def load(self, ref: object) -> SimpleNamespace:
        return SimpleNamespace(revision=4, unknown_effect=True)

    def mission_assignments(self, ref: object) -> list[SimpleNamespace]:
        return [SimpleNamespace(assignment_id="a-1", status=AssignmentStatus.UNCERTAIN)]


class _Recovery:
    def __init__(self, store: _Store, error: ContractError) -> None:
        self.store = store
        self.error = error

    def reconcile(self, *args: object) -> None:
        assert self.store.reserved, "the key is reserved before any round"
        raise self.error


@pytest.mark.parametrize(
    "code,records", [(ErrorCode.STALE_REVISION, True), (ErrorCode.UNAVAILABLE, False)]
)
def test_reconcile_records_a_replay_only_after_rounds_that_ran_or_lost_a_race(code, records):
    store = _Store()
    admission = SimpleNamespace(missions=None)
    api = MissionApi(admission, store, _Recovery(store, ContractError(code)))  # ty: ignore[invalid-argument-type]
    ids = (UUID(SCOPE["organization_id"]), UUID(SCOPE["product_id"]), uuid4())
    if records:
        api.reconcile(Principal("owner"), *ids, "k", 4)
    else:
        with pytest.raises(ContractError):
            api.reconcile(Principal("owner"), *ids, "k", 4)
    assert bool(store.recorded) is records
    assert len(store.reserved) == 1  # Reserved durably either way; a retry continues.
    with pytest.raises(MissionRejected):
        api.reconcile(Principal("owner"), *ids, " ", 4)
