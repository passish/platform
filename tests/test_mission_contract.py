"""BC06 v1 mission documents, envelopes and command arguments (#43). No storage."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from passish_api.application.mission_contract import (
    EVENT_FIELDS,
    STATE_FIELDS,
    ActorKind,
    ContractViolation,
    MissionEventRecord,
    MissionResult,
    bind_command,
    decode_draft,
    decode_event,
    decode_mission,
    decode_result,
    decode_snapshot,
    encode_event,
    encode_plan,
    encode_result,
    encode_snapshot,
    encode_state,
    fingerprint,
)
from passish_api.domain.mission import (
    Approval,
    Change,
    CleanupOutcome,
    CleanupStatus,
    Command,
    EdgeKind,
    EvidenceStatus,
    ExplicitOrigin,
    Mission,
    MissionLimits,
    MissionPlan,
    MissionRef,
    MissionScope,
    MissionState,
    PlanEdge,
    PlanTask,
    PolicyOrigin,
    Reason,
    ReasonCode,
    Reconciliation,
)

T0 = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
SHOP = MissionScope(str(uuid4()), str(uuid4()))
REF = MissionRef(SHOP, str(uuid4()))
LIMITS = MissionLimits(3, 4, 9, 3, 3, 1, timedelta(hours=1, microseconds=7), 2)
EXPLICIT = ExplicitOrigin("principal-a", "request-1", "a" * 64)
POLICY = PolicyOrigin("policy-availability", 2, "release-7", "owner-b")
OPERATOR = Reason(ReasonCode.OPERATOR_REQUEST, "synthetic")


def plan(revision: int = 1) -> MissionPlan:
    return MissionPlan(
        revision,
        None if revision == 1 else revision - 1,
        "checkout regression",
        (
            PlanTask("seed", 1),
            PlanTask("order", 2, frozenset({"submit_order", "refund_order"})),
            PlanTask("refund", 1),
        ),
        (PlanEdge("seed", "order"), PlanEdge("order", "refund", EdgeKind.CONDITIONAL, "failed")),
        frozenset({"seed"}) if revision > 1 else frozenset(),
    )


def approval(revision: int = 1, minutes: int = 30) -> Approval:
    return Approval(
        "approver",
        REF,
        revision,
        frozenset({"submit_order", "refund_order"}),
        T0 + timedelta(minutes=minutes),
    )


def journey() -> list[Mission]:
    """Every state and optional field the aggregate can reach in two short journeys."""

    previous = Mission.create(REF, EXPLICIT, "Checkout regression", "work-1", LIMITS, T0)
    seen = [previous]

    def step(call: Callable[[Mission], Change]) -> Mission:
        nonlocal previous
        previous = call(previous).mission
        seen.append(previous)
        return previous

    step(lambda m: m.begin_planning(m.revision))
    step(lambda m: m.block(m.revision, Reason(ReasonCode.MISSING_INPUT)))
    step(lambda m: m.resume(m.revision, T0))
    step(lambda m: m.submit_plan(m.revision, plan(), ()))
    step(lambda m: m.approve(m.revision, approval(), T0))
    step(lambda m: m.coalesce(m.revision, POLICY, "work-1"))
    step(lambda m: m.start(m.revision, T0))
    step(lambda m: m.interrupt(m.revision, "lost"))
    step(lambda m: m.reconcile(m.revision, Reconciliation.INCONCLUSIVE, T0))
    later = T0 + timedelta(minutes=40)  # The first approval has expired.
    step(lambda m: m.reconcile(m.revision, Reconciliation.PRESENT, later))
    step(lambda m: m.approve(m.revision, approval(minutes=90), later))
    step(lambda m: m.start(m.revision, later))
    step(lambda m: m.pause(m.revision))
    step(lambda m: m.replan(m.revision, OPERATOR))
    step(lambda m: m.submit_plan(m.revision, plan(2), {"submit_order", "refund_order"}))
    step(lambda m: m.start(m.revision, T0))
    step(lambda m: m.begin_evaluation(m.revision))
    step(lambda m: m.record_cleanup(m.revision, CleanupOutcome(CleanupStatus.PENDING)))
    orphan = CleanupOutcome(CleanupStatus.UNRESOLVED, None, "ops", T0 + timedelta(days=1))
    step(lambda m: m.record_cleanup(m.revision, orphan))
    step(lambda m: m.complete(m.revision, EvidenceStatus.COMPLETE))
    released = CleanupOutcome(CleanupStatus.RELEASED, "receipt-1")
    step(lambda m: m.record_cleanup(m.revision, released))
    repeat = Mission.create(
        MissionRef(SHOP, str(uuid4())), POLICY, "Repeat", "work-2", LIMITS, T0, previous.ref
    )
    previous = repeat
    seen.append(repeat)
    step(lambda m: m.cancel(m.revision, OPERATOR))
    step(lambda m: m.finish_cancellation(m.revision, EvidenceStatus.INCOMPLETE))
    return seen


def plans_of(mission: Mission) -> list[Any]:
    return [encode_plan(p) for p in mission.plans]


def through_json(value: Any) -> Any:
    return json.loads(json.dumps(value))


def test_every_reachable_mission_round_trips_through_v1_documents():
    missions = journey()
    states = {mission.state for mission in missions}
    assert {MissionState.BLOCKED, MissionState.COMPLETED, MissionState.CANCELLED} <= states
    assert any(m.approval for m in missions) and any(m.repeats for m in missions)
    assert any(m.blocked_from for m in missions) and any(m.unknown_effect for m in missions)
    assert any(m.cleanup.retry_by for m in missions) and any(len(m.origins) == 2 for m in missions)
    for mission in missions:
        state = through_json(encode_state(mission))
        assert tuple(state) == STATE_FIELDS
        decoded = decode_mission(mission.ref, state, through_json(plans_of(mission)))
        assert decoded == mission
        assert encode_state(decoded) == state
        assert decode_snapshot(through_json(encode_snapshot(mission))) == mission
        for event_id in (None, uuid4()):
            result = MissionResult(mission, event_id)
            assert decode_result(through_json(encode_result(result))) == result


def test_every_event_round_trips_with_the_documented_envelope():
    for command in ["create", *Command]:
        event = MissionEventRecord(
            uuid4(),
            REF,
            3,
            command,
            None if command == "create" else MissionState.RUNNING,
            MissionState.PAUSED,
            OPERATOR if command != "create" else None,
            ActorKind.SOURCE if command == "interrupt" else ActorKind.PRINCIPAL,
            "actor",
            "correlation",
            T0,
        )
        envelope = through_json(encode_event(event))
        assert tuple(envelope) == EVENT_FIELDS
        assert envelope["event_type"] == f"mission.{command}"
        assert envelope["occurred_at"] == "2026-12-15T09:00:00Z"
        assert decode_event(envelope) == event


def mutate(document: dict[str, Any], path: str, value: Any) -> dict[str, Any]:
    copy = json.loads(json.dumps(document))
    *parents, last = path.strip("/").split("/")
    target = copy
    for part in parents:
        target = target[int(part)] if isinstance(target, list) else target[part]
    if value is KeyError:
        del target[last]
    else:
        target[last] = value
    return copy


@pytest.mark.parametrize(
    ("path", "value", "pointer"),
    [
        ("/surprise", 1, "/surprise"),
        ("/revision", KeyError, "/revision"),
        ("/revision", True, "/revision"),
        ("/revision", "2", "/revision"),
        ("/schema_version", 2, "/schema_version"),
        ("/state", "archived", "/state"),
        ("/created_at", "2026-12-15T09:00:00", "/created_at"),
        ("/plan_count", 3, "/plan_count"),
        ("/authorized_plan", 1, "/authorized_plan"),
        ("/approval/plan_revision", 1, "/approval"),
        ("/blocked_from", "planning", "/blocked_from"),
        ("/approval_renewals", 3, "/approval_renewals"),
        ("/origins", [], "/origins"),
        ("/limits/max_elapsed_us", 0, "/limits/max_elapsed_us"),
        ("/cleanup/status", "released", "/cleanup"),
        ("/reason/code", "unknown", "/reason/code"),
        ("/unknown_effect", 0, "/unknown_effect"),
        ("/repeats", None, None),
        ("/unknown_effect", True, "/unknown_effect"),
        ("/evidence", "complete", "/evidence"),
        ("/approval/permitted_actions", ["submit_order"], "/approval"),
        ("/recoveries", 3, "/recoveries"),
    ],
)
def test_strict_reconstruction_rejects_inconsistent_state(path, value, pointer):
    mission = journey()[-9]  # Second plan, approved by the preauthorized grant.
    assert mission.plan is not None and mission.plan.revision == 2
    state = encode_state(mission)
    state["reason"] = {"code": "operator_request", "detail": ""}
    state["authorized_plan"], state["approval"] = (
        2,
        {
            "approver_id": "approver",
            "plan_revision": 2,
            "permitted_actions": ["refund_order", "submit_order"],
            "expires_at": "2026-12-15T10:00:00Z",
        },
    )
    plans = plans_of(mission)
    decode_mission(mission.ref, state, plans)  # The baseline is valid.
    if pointer is None:
        decode_mission(mission.ref, mutate(state, path, value), plans)
        return
    with pytest.raises(ContractViolation) as error:
        decode_mission(mission.ref, mutate(state, path, value), plans)
    assert error.value.path == pointer


def test_plan_history_must_be_complete_contiguous_and_acyclic():
    mission = journey()[-9]
    state, plans = encode_state(mission), plans_of(mission)
    for broken, pointer in [
        (plans[1:], "/plan_count"),
        ([plans[1], plans[0]], "/plans"),
        ([plans[0], mutate(plans[1], "/edges/0/after", "seed")], "/plans/1"),
        ([plans[0], mutate(plans[1], "/tasks/0/actions", ["x", "x"])], "/plans/1/tasks/0/actions"),
    ]:
        with pytest.raises(ContractViolation) as error:
            decode_mission(mission.ref, state, broken)
        assert error.value.path == pointer
    created = journey()[0]
    with pytest.raises(ContractViolation, match="plan"):
        decode_mission(created.ref, encode_state(created), [encode_plan(plan())])
    repeat = journey()[-3]
    assert repeat.repeats is not None
    with pytest.raises(ContractViolation, match="itself"):
        decode_mission(repeat.ref, {**encode_state(repeat), "repeats": repeat.ref.mission_id}, [])


def test_events_reject_unknown_commands_and_inconsistent_envelopes():
    event = MissionEventRecord(
        uuid4(),
        REF,
        1,
        "create",
        None,
        MissionState.CREATED,
        None,
        ActorKind.PRINCIPAL,
        "a",
        "c",
        T0,
    )
    envelope = encode_event(event)
    for path, value, pointer in [
        ("/command", "delete", "/command"),
        ("/event_type", "mission.start", "/event_type"),
        ("/from_state", "running", "/from_state"),
        ("/actor_kind", "robot", "/actor_kind"),
        ("/event_id", "not-a-uuid", "/event_id"),
        ("/schema_version", 2, "/schema_version"),
        ("/extra", True, "/extra"),
    ]:
        with pytest.raises(ContractViolation) as error:
            decode_event(mutate(envelope, path, value))
        assert error.value.path == pointer


SAMPLE_ARGUMENTS: dict[Command, dict[str, Any]] = {
    Command.BEGIN_PLANNING: {},
    Command.SUBMIT_PLAN: {"plan": encode_plan(plan())},
    Command.APPROVE: {
        "plan_revision": 1,
        "permitted_actions": ["submit_order", "refund_order"],
        "expires_at": "2026-12-15T11:30:00+02:00",
    },
    Command.DENY: {"detail": "not now"},
    Command.REPLAN: {"reason": {"code": "operator_request", "detail": ""}},
    Command.START: {},
    Command.PAUSE: {},
    Command.BLOCK: {"reason": {"code": "missing_input", "detail": ""}},
    Command.RESUME: {},
    Command.INTERRUPT: {"detail": "lost"},
    Command.RECONCILE: {"result": "present"},
    Command.BEGIN_EVALUATION: {},
    Command.COMPLETE: {"evidence": "complete"},
    Command.FAIL: {"reason": {"code": "evaluation_failed", "detail": ""}, "evidence": "incomplete"},
    Command.CANCEL: {"reason": {"code": "operator_request", "detail": ""}},
    Command.FINISH_CANCELLATION: {"evidence": "complete"},
    Command.RECORD_CLEANUP: {
        "outcome": {
            "status": "pending",
            "confirmation_ref": None,
            "owner_id": None,
            "retry_by": None,
        }
    },
    Command.COALESCE: {
        "origin": {
            "kind": "explicit",
            "principal_id": "caller",
            "request_key": "k",
            "payload_fingerprint": "f",
        },
        "work_fingerprint": "work-1",
    },
    Command.REQUEST_APPROVAL: {},
}


@pytest.mark.parametrize("command", list(Command))
def test_every_command_binds_strict_canonical_arguments(command: Command):
    canonical, apply = bind_command(command, SAMPLE_ARGUMENTS[command], REF, "caller", frozenset())
    assert callable(apply)
    again, _ = bind_command(command, through_json(canonical), REF, "caller", frozenset())
    assert again == canonical  # Canonical arguments are a fixed point.
    with pytest.raises(ContractViolation) as error:
        bind_command(command, {**SAMPLE_ARGUMENTS[command], "extra": 1}, REF, "caller", frozenset())
    assert error.value.path == "/arguments/extra"


def test_canonical_arguments_share_fingerprints_and_bind_the_caller():
    approve = SAMPLE_ARGUMENTS[Command.APPROVE]
    swapped = {
        **approve,
        "permitted_actions": ["refund_order", "submit_order"],
        "expires_at": "2026-12-15T09:30:00Z",
    }
    first, _ = bind_command(Command.APPROVE, approve, REF, "caller", frozenset())
    second, _ = bind_command(Command.APPROVE, swapped, REF, "caller", frozenset())
    assert fingerprint(first) == fingerprint(second)
    assert "approver_id" not in first
    with pytest.raises(ContractViolation, match="unknown field"):
        bind_command(Command.APPROVE, {**approve, "approver_id": "someone"}, REF, "c", frozenset())
    with pytest.raises(ContractViolation, match="caller"):
        bind_command(Command.COALESCE, SAMPLE_ARGUMENTS[Command.COALESCE], REF, "x", frozenset())
    with pytest.raises(ContractViolation, match="UTC offset"):
        bind_command(
            Command.APPROVE, {**approve, "expires_at": "2026-12-15T09:30"}, REF, "c", frozenset()
        )
    draft = {"objective": "o", "work_fingerprint": "w", "limits": {}, "repeats": None}
    with pytest.raises(ContractViolation, match="/arguments/limits/max_plan_revisions"):
        decode_draft(draft)
    assert fingerprint({"b": 1, "a": "é"}) == fingerprint({"a": "é", "b": 1})


def by_state(state: MissionState) -> Mission:
    return next(m for m in journey() if m.state is state)


@pytest.mark.parametrize(
    ("impossible", "pointer"),
    [
        (lambda: replace(by_state(MissionState.COMPLETED), unknown_effect=True), "/unknown_effect"),
        (
            lambda: replace(by_state(MissionState.COMPLETED), evidence=EvidenceStatus.INCOMPLETE),
            "/evidence",
        ),
        (
            lambda: replace(by_state(MissionState.CANCELLED), evidence=EvidenceStatus.PENDING),
            "/evidence",
        ),
        (
            lambda: replace(by_state(MissionState.RECOVERING), unknown_effect=False),
            "/unknown_effect",
        ),
        (
            lambda: replace(by_state(MissionState.RUNNING), approval=None, authorized_plan=None),
            "/authorized_plan",
        ),
        (
            lambda: replace(
                by_state(MissionState.RUNNING),
                approval=replace(approval(), permitted_actions=frozenset({"submit_order"})),
            ),
            "/approval",
        ),
        (
            lambda: replace(
                by_state(MissionState.AWAITING_APPROVAL),
                authorized_plan=1,
                approval=approval(),
            ),
            "/authorized_plan",
        ),
        (
            lambda: replace(by_state(MissionState.BLOCKED), blocked_from=MissionState.QUEUED),
            "/blocked_from",
        ),
        (lambda: replace(by_state(MissionState.RUNNING), recoveries=9), "/recoveries"),
    ],
)
def test_impossible_aggregates_do_not_survive_a_round_trip(impossible, pointer):
    mission = impossible()
    with pytest.raises(ContractViolation) as error:
        decode_mission(mission.ref, through_json(encode_state(mission)), plans_of(mission))
    assert error.value.path == pointer
    with pytest.raises(ContractViolation):
        decode_snapshot(through_json(encode_snapshot(mission)))


def test_expired_approvals_still_rehydrate_for_historical_reads():
    running = by_state(MissionState.RUNNING)
    assert running.approval is not None
    long_expired = replace(
        running, approval=replace(running.approval, expires_at=T0 - timedelta(days=30))
    )
    state = through_json(encode_state(long_expired))
    assert decode_mission(long_expired.ref, state, plans_of(long_expired)) == long_expired
