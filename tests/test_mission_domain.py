"""BC06 Mission aggregate: lifecycle, plans, approvals, races and recovery (#42).

Pure domain tests: no storage, clock, network or workflow engine is involved.
"""

import ast
import itertools
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from passish_api.domain import mission as domain
from passish_api.domain.mission import (
    ACTIVE,
    TERMINAL,
    TRANSITIONS,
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
    MissionRejected,
    MissionScope,
    MissionState,
    PlanEdge,
    PlanTask,
    PolicyOrigin,
    Reason,
    ReasonCode,
    Reconciliation,
    RejectionCode,
    RequestMatch,
    match_request,
)

from scripts.check_boundaries import violations

S = MissionState
T0 = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
SHOP = MissionScope("org-synthetic", "shop")
BOOKING = MissionScope("org-synthetic", "booking")
LIMITS = MissionLimits(
    max_plan_revisions=3,
    max_tasks_per_plan=4,
    max_total_tasks=9,
    max_depth=3,
    max_attempts_per_task=3,
    max_recoveries=2,
    max_elapsed=timedelta(hours=1),
)
EXPLICIT = ExplicitOrigin("principal-a", "request-1", "payload-1")
POLICY = PolicyOrigin("policy-availability", 2, "release-7", "owner-b")
REASON = Reason(ReasonCode.OPERATOR_REQUEST)


def checkout_plan(revision: int = 1, reused: frozenset[str] = frozenset()) -> MissionPlan:
    """Seed cart, then order and inventory in parallel, then a conditional refund check."""

    return MissionPlan(
        revision=revision,
        parent_revision=None if revision == 1 else revision - 1,
        reason="checkout regression",
        tasks=(
            PlanTask("seed", 1),
            PlanTask("order", 2, frozenset({"submit_order"})),
            PlanTask("inventory", 1),
            PlanTask("refund", 1, frozenset({"refund_order"})),
        ),
        edges=(
            PlanEdge("seed", "order"),
            PlanEdge("seed", "inventory"),
            PlanEdge("order", "refund", EdgeKind.CONDITIONAL, "order_failed"),
        ),
        reused_tasks=reused,
    )


def single_plan(revision: int = 1, actions: frozenset[str] = frozenset()) -> MissionPlan:
    return MissionPlan(
        revision, None if revision == 1 else revision - 1, "check", (PlanTask("t", 1, actions),)
    )


def new(scope: MissionScope = SHOP, mission_id: str = "mission-1", origin=EXPLICIT) -> Mission:
    return Mission.create(
        MissionRef(scope, mission_id), origin, "verify checkout", "work-1", LIMITS, T0
    )


def step(change: Change) -> Mission:
    assert change.event is not None
    assert change.event.revision == change.mission.revision
    return change.mission


def approval_for(m: Mission, **overrides) -> Approval:
    assert m.plan is not None
    values = {
        "approver_id": "approver-c",
        "mission": m.ref,
        "plan_revision": m.plan.revision,
        "permitted_actions": m.plan.required_actions,
        "expires_at": T0 + timedelta(minutes=30),
    }
    values.update(overrides)
    return Approval(**values)


def reach(state: MissionState, scope: MissionScope = SHOP) -> Mission:
    """Drive a mission to ``state`` only through legal commands."""

    m = new(scope)
    if state is S.CREATED:
        return m
    m = step(m.begin_planning(m.revision))
    if state is S.PLANNING:
        return m
    m = step(m.submit_plan(m.revision, checkout_plan(), frozenset()))
    if state is S.AWAITING_APPROVAL:
        return m
    m = step(m.approve(m.revision, approval_for(m), T0))
    if state is S.QUEUED:
        return m
    m = step(m.start(m.revision, T0))
    paths: dict[MissionState, Callable[[Mission], Change]] = {
        S.RUNNING: lambda x: Change(x, None),
        S.PAUSED: lambda x: x.pause(x.revision),
        S.BLOCKED: lambda x: x.block(x.revision, Reason(ReasonCode.MISSING_INPUT)),
        S.RECOVERING: lambda x: x.interrupt(x.revision),
        S.EVALUATING: lambda x: x.begin_evaluation(x.revision),
        S.CANCELLING: lambda x: x.cancel(x.revision, REASON),
    }
    if state in paths:
        return paths[state](m).mission
    if state is S.COMPLETED:
        m = step(m.begin_evaluation(m.revision))
        return step(m.complete(m.revision, EvidenceStatus.COMPLETE))
    if state is S.FAILED:
        m = step(m.begin_evaluation(m.revision))
        return step(
            m.fail(m.revision, Reason(ReasonCode.EVALUATION_FAILED), EvidenceStatus.COMPLETE)
        )
    m = step(m.cancel(m.revision, REASON))
    return step(m.finish_cancellation(m.revision, EvidenceStatus.INCOMPLETE))


def invoke(m: Mission, command: Command) -> Change:
    """Call ``command`` with plausible valid arguments at the current revision."""

    r = m.revision
    plan_revision = m.plan.revision + 1 if m.plan else 1
    calls: dict[Command, Callable[[], Change]] = {
        Command.BEGIN_PLANNING: lambda: m.begin_planning(r),
        Command.SUBMIT_PLAN: lambda: m.submit_plan(r, single_plan(plan_revision), frozenset()),
        Command.APPROVE: lambda: m.approve(
            r, approval_for(m) if m.plan else approval_for(reach(S.AWAITING_APPROVAL)), T0
        ),
        Command.DENY: lambda: m.deny(r),
        Command.REPLAN: lambda: m.replan(r, Reason(ReasonCode.SCOPE_CHANGED)),
        Command.START: lambda: m.start(r, T0),
        Command.PAUSE: lambda: m.pause(r),
        Command.BLOCK: lambda: m.block(r, Reason(ReasonCode.MISSING_INPUT)),
        Command.RESUME: lambda: m.resume(r, T0),
        Command.INTERRUPT: lambda: m.interrupt(r),
        Command.RECONCILE: lambda: m.reconcile(r, Reconciliation.PRESENT),
        Command.BEGIN_EVALUATION: lambda: m.begin_evaluation(r),
        Command.COMPLETE: lambda: m.complete(r, EvidenceStatus.COMPLETE),
        Command.FAIL: lambda: m.fail(r, REASON, EvidenceStatus.INCOMPLETE),
        Command.FINISH_CANCELLATION: lambda: m.finish_cancellation(r, EvidenceStatus.COMPLETE),
    }
    return calls[command]()


LIFECYCLE = [c for c in Command if c not in {Command.CANCEL, Command.RECORD_CLEANUP}]
LIFECYCLE.remove(Command.COALESCE)


# -- identity, scope and origins ---------------------------------------------------------


@pytest.mark.parametrize("scope,origin", [(SHOP, EXPLICIT), (BOOKING, POLICY)])
def test_both_synthetic_products_complete_with_one_revision_per_change(scope, origin):
    m = new(scope, origin=origin)
    assert (m.state, m.revision, m.origins) == (S.CREATED, 1, (origin,))
    events = []
    for command in [
        lambda x: x.begin_planning(x.revision),
        lambda x: x.submit_plan(x.revision, checkout_plan(), frozenset()),
        lambda x: x.approve(x.revision, approval_for(x), T0),
        lambda x: x.start(x.revision, T0 + timedelta(minutes=5)),
        lambda x: x.begin_evaluation(x.revision),
        lambda x: x.complete(x.revision, EvidenceStatus.COMPLETE),
    ]:
        change = command(m)
        assert change.mission.revision == m.revision + 1
        m = step(change)
        events.append(change.event)
    assert m.state is S.COMPLETED and m.revision == 7
    assert [e.to_state for e in events] == [
        S.PLANNING,
        S.AWAITING_APPROVAL,
        S.QUEUED,
        S.RUNNING,
        S.EVALUATING,
        S.COMPLETED,
    ]
    assert all(e.mission.scope == scope for e in events)
    assert m.evidence is EvidenceStatus.COMPLETE and m.cleanup.status is CleanupStatus.NONE


@pytest.mark.parametrize(
    "other",
    [
        MissionRef(BOOKING, "mission-1"),
        MissionRef(MissionScope("org-other", "shop"), "mission-1"),
    ],
)
def test_equal_mission_ids_in_other_scopes_are_distinct(other):
    shop = reach(S.AWAITING_APPROVAL)
    assert other != shop.ref and other.mission_id == shop.ref.mission_id
    with pytest.raises(MissionRejected) as error:
        shop.approve(shop.revision, approval_for(shop, mission=other), T0)
    assert error.value.code is RejectionCode.SCOPE_MISMATCH


@pytest.mark.parametrize(
    "existing,incoming,expected",
    [
        (EXPLICIT, EXPLICIT, RequestMatch.REPLAY),
        (EXPLICIT, ExplicitOrigin("principal-a", "request-1", "payload-2"), RequestMatch.CONFLICT),
        (EXPLICIT, ExplicitOrigin("principal-z", "request-1", "payload-2"), RequestMatch.UNRELATED),
        (EXPLICIT, ExplicitOrigin("principal-a", "request-2", "payload-1"), RequestMatch.UNRELATED),
        (POLICY, PolicyOrigin("policy-availability", 2, "release-7", "owner-x"), "replay"),
        (POLICY, PolicyOrigin("policy-availability", 3, "release-7", "owner-b"), "unrelated"),
        (POLICY, PolicyOrigin("policy-availability", 2, "release-8", "owner-b"), "unrelated"),
        (EXPLICIT, POLICY, RequestMatch.UNRELATED),
    ],
)
def test_request_matching_by_origin(existing, incoming, expected):
    assert match_request(existing, incoming) == expected


def test_coalesce_preserves_both_origins_and_is_idempotent():
    m = reach(S.QUEUED)
    joined = step(m.coalesce(m.revision, POLICY, "work-1"))
    assert joined.origins == (EXPLICIT, POLICY) and joined.state is S.QUEUED
    again = joined.coalesce(m.revision, POLICY, "work-1")
    assert again.event is None and again.mission is joined


@pytest.mark.parametrize(
    "origin,fingerprint",
    [
        (POLICY, "work-other"),
        (ExplicitOrigin("principal-a", "request-1", "payload-changed"), "work-1"),
    ],
)
def test_coalesce_rejects_inequivalent_work_and_reused_keys(origin, fingerprint):
    m = reach(S.QUEUED)
    with pytest.raises(MissionRejected) as error:
        m.coalesce(m.revision, origin, fingerprint)
    assert error.value.code is RejectionCode.REQUEST_CONFLICT


@pytest.mark.parametrize("state", [S.CANCELLING, S.COMPLETED])
def test_coalesce_refuses_settling_missions(state):
    m = reach(state)
    with pytest.raises(MissionRejected):
        m.coalesce(m.revision, POLICY, "work-1")


def test_repeat_links_within_scope_only():
    done = reach(S.COMPLETED)
    repeat = Mission.create(
        MissionRef(SHOP, "mission-2"), EXPLICIT, "verify checkout", "work-1", LIMITS, T0, done.ref
    )
    assert repeat.repeats == done.ref and repeat.state is S.CREATED
    with pytest.raises(MissionRejected) as error:
        Mission.create(
            MissionRef(BOOKING, "mission-2"), POLICY, "verify", "work-1", LIMITS, T0, done.ref
        )
    assert error.value.code is RejectionCode.SCOPE_MISMATCH


@pytest.mark.parametrize(
    "build",
    [
        lambda: MissionScope("", "shop"),
        lambda: MissionScope("org", " "),
        lambda: MissionRef(SHOP, "x" * 201),
        lambda: ExplicitOrigin("principal", "", "payload"),
        lambda: PolicyOrigin("policy", 0, "occurrence", "owner"),
        lambda: Mission.create(MissionRef(SHOP, "m"), EXPLICIT, "", "work", LIMITS, T0),
        lambda: Mission.create(
            MissionRef(SHOP, "m"), EXPLICIT, "objective", "work", LIMITS, T0.replace(tzinfo=None)
        ),
        lambda: replace(LIMITS, max_depth=0),
        lambda: replace(LIMITS, max_recoveries=-1),
        lambda: replace(LIMITS, max_elapsed=timedelta(0)),
        lambda: Reason(ReasonCode.MISSING_INPUT, "x" * 201),
    ],
)
def test_invalid_values_are_rejected(build):
    with pytest.raises(MissionRejected) as error:
        build()
    assert error.value.code is RejectionCode.INVALID_INPUT


# -- legal and illegal transitions ---------------------------------------------------------


LEGAL = {
    (S.CREATED, Command.BEGIN_PLANNING): S.PLANNING,
    (S.PLANNING, Command.SUBMIT_PLAN): S.QUEUED,
    (S.PLANNING, Command.BLOCK): S.BLOCKED,
    (S.AWAITING_APPROVAL, Command.APPROVE): S.QUEUED,
    (S.AWAITING_APPROVAL, Command.DENY): S.CANCELLING,
    (S.AWAITING_APPROVAL, Command.REPLAN): S.PLANNING,
    (S.QUEUED, Command.START): S.RUNNING,
    (S.RUNNING, Command.PAUSE): S.PAUSED,
    (S.RUNNING, Command.BLOCK): S.BLOCKED,
    (S.RUNNING, Command.INTERRUPT): S.RECOVERING,
    (S.RUNNING, Command.BEGIN_EVALUATION): S.EVALUATING,
    (S.PAUSED, Command.RESUME): S.QUEUED,
    (S.PAUSED, Command.REPLAN): S.PLANNING,
    (S.BLOCKED, Command.RESUME): S.QUEUED,
    (S.BLOCKED, Command.REPLAN): S.PLANNING,
    (S.RECOVERING, Command.RECONCILE): S.QUEUED,
    (S.EVALUATING, Command.COMPLETE): S.COMPLETED,
    (S.EVALUATING, Command.FAIL): S.FAILED,
    (S.EVALUATING, Command.REPLAN): S.PLANNING,
    (S.CANCELLING, Command.FINISH_CANCELLATION): S.CANCELLED,
}


@pytest.mark.parametrize("state,command", list(itertools.product(MissionState, LIFECYCLE)), ids=str)
def test_every_state_command_pair_is_legal_or_rejected_without_change(state, command):
    m = reach(state)
    if (state, command) in LEGAL:
        change = invoke(m, command)
        assert change.mission.state is LEGAL[state, command]
        assert change.mission.revision == m.revision + 1 and change.event is not None
        return
    with pytest.raises(MissionRejected) as error:
        invoke(m, command)
    expected = (
        {RejectionCode.TERMINAL}
        if state in TERMINAL
        else {
            RejectionCode.ILLEGAL_TRANSITION,
            RejectionCode.UNRESOLVED_EFFECT,
            RejectionCode.CLEANUP_UNSETTLED,
        }
    )
    assert error.value.code in expected


def test_transition_table_matches_the_legal_pairs():
    for (state, command), _ in LEGAL.items():
        assert state in TRANSITIONS[command]
    assert TRANSITIONS[Command.CANCEL] == ACTIVE
    assert S.CANCELLING not in ACTIVE and not (ACTIVE & TERMINAL)


@pytest.mark.parametrize("offset", [-1, 1, 5])
@pytest.mark.parametrize("state", [S.CREATED, S.RUNNING, S.EVALUATING, S.CANCELLING])
def test_stale_revision_is_rejected_before_any_change(state, offset):
    m = reach(state)
    command = {
        S.CREATED: lambda r: m.begin_planning(r),
        S.RUNNING: lambda r: m.pause(r),
        S.EVALUATING: lambda r: m.complete(r, EvidenceStatus.COMPLETE),
        S.CANCELLING: lambda r: m.finish_cancellation(r, EvidenceStatus.COMPLETE),
    }[state]
    with pytest.raises(MissionRejected) as error:
        command(m.revision + offset)
    assert error.value.code is RejectionCode.STALE_REVISION
    assert m.state is state


# -- plan graph ------------------------------------------------------------------------------


def test_plan_graph_depth_and_parallel_branches():
    plan = checkout_plan()
    assert plan.depth == 3
    assert plan.required_actions == {"submit_order", "refund_order"}
    assert MissionPlan(1, None, "parallel", (PlanTask("a", 1), PlanTask("b", 1))).depth == 1


@pytest.mark.parametrize(
    "edges",
    [
        (PlanEdge("a", "a"),),
        (PlanEdge("a", "b"), PlanEdge("b", "a")),
        (PlanEdge("a", "b"), PlanEdge("b", "c"), PlanEdge("c", "a")),
        (PlanEdge("a", "b"), PlanEdge("b", "c", EdgeKind.CONDITIONAL, "x"), PlanEdge("c", "b")),
    ],
)
def test_cycles_are_rejected(edges):
    tasks = (PlanTask("a", 1), PlanTask("b", 1), PlanTask("c", 1))
    with pytest.raises(MissionRejected) as error:
        MissionPlan(1, None, "cyclic", tasks, edges)
    assert error.value.code is RejectionCode.CYCLE


@pytest.mark.parametrize(
    "build",
    [
        lambda: MissionPlan(1, None, "empty", ()),
        lambda: MissionPlan(1, None, "dup", (PlanTask("a", 1), PlanTask("a", 1))),
        lambda: MissionPlan(1, None, "unknown", (PlanTask("a", 1),), (PlanEdge("a", "z"),)),
        lambda: MissionPlan(
            1,
            None,
            "dup edge",
            (PlanTask("a", 1), PlanTask("b", 1)),
            (PlanEdge("a", "b"), PlanEdge("a", "b", EdgeKind.CONDITIONAL, "c")),
        ),
        lambda: PlanEdge("a", "b", EdgeKind.CONDITIONAL),
        lambda: PlanEdge("a", "b", EdgeKind.SEQUENTIAL, "c"),
        lambda: PlanTask("a", 0),
        lambda: MissionPlan(2, None, "lineage", (PlanTask("a", 1),)),
        lambda: MissionPlan(3, 1, "lineage", (PlanTask("a", 1),)),
        lambda: MissionPlan(1, None, "reuse", (PlanTask("a", 1),), (), frozenset({"a"})),
        lambda: MissionPlan(2, 1, "reuse", (PlanTask("a", 1),), (), frozenset({"z"})),
    ],
)
def test_malformed_plans_are_rejected(build):
    with pytest.raises(MissionRejected) as error:
        build()
    assert error.value.code is RejectionCode.INVALID_INPUT


@pytest.mark.parametrize(
    "plan",
    [
        MissionPlan(1, None, "wide", tuple(PlanTask(f"t{i}", 1) for i in range(5))),
        MissionPlan(
            1,
            None,
            "deep",
            tuple(PlanTask(f"t{i}", 1) for i in range(4)),
            tuple(PlanEdge(f"t{i}", f"t{i + 1}") for i in range(3)),
        ),
        MissionPlan(1, None, "retries", (PlanTask("t", 4),)),
    ],
)
def test_plan_bounds_are_enforced(plan):
    m = reach(S.PLANNING)
    with pytest.raises(MissionRejected) as error:
        m.submit_plan(m.revision, plan, frozenset())
    assert error.value.code is RejectionCode.BOUND_EXCEEDED


def test_total_work_and_revisions_are_bounded_across_replans():
    m = step(reach(S.PLANNING).submit_plan(2, checkout_plan(), {"submit_order", "refund_order"}))
    m = step(m.start(m.revision, T0))
    m = step(m.begin_evaluation(m.revision))
    m = step(m.replan(m.revision, Reason(ReasonCode.EVALUATION_REPLAN)))
    reused = frozenset({"seed"})
    m = step(m.submit_plan(m.revision, checkout_plan(2, reused), {"submit_order", "refund_order"}))
    assert m.plan is not None and m.plan.reused_tasks == reused and len(m.plans) == 2
    m = step(m.start(m.revision, T0))
    m = step(m.begin_evaluation(m.revision))
    m = step(m.replan(m.revision, Reason(ReasonCode.EVALUATION_REPLAN)))
    two = MissionPlan(3, 2, "two", (PlanTask("a", 1), PlanTask("b", 1)))
    with pytest.raises(MissionRejected) as error:
        m.submit_plan(m.revision, two, frozenset())
    assert error.value.code is RejectionCode.BOUND_EXCEEDED  # 4 + 4 + 2 > 9 total tasks.
    m = step(m.submit_plan(m.revision, MissionPlan(3, 2, "x", (PlanTask("seed", 1),)), ()))
    m = step(m.start(m.revision, T0))
    m = step(m.begin_evaluation(m.revision))
    with pytest.raises(MissionRejected) as error:
        m.replan(m.revision, Reason(ReasonCode.EVALUATION_REPLAN))
    assert error.value.code is RejectionCode.BOUND_EXCEEDED  # Three revisions used.


@pytest.mark.parametrize("revision", [1, 3])
def test_stale_or_skipped_plan_revisions_are_rejected(revision):
    m = reach(S.AWAITING_APPROVAL)
    m = step(m.replan(m.revision, Reason(ReasonCode.APPROVAL_REVISION_CHANGED)))
    with pytest.raises(MissionRejected) as error:
        m.submit_plan(m.revision, single_plan(revision), frozenset())
    assert error.value.code is RejectionCode.STALE_PLAN


def test_reused_outputs_must_come_from_the_parent_plan():
    m = reach(S.AWAITING_APPROVAL)
    m = step(m.replan(m.revision, Reason(ReasonCode.SCOPE_CHANGED)))
    plan = MissionPlan(2, 1, "reuse", (PlanTask("other", 1),), (), frozenset({"other"}))
    with pytest.raises(MissionRejected) as error:
        m.submit_plan(m.revision, plan, frozenset())
    assert error.value.code is RejectionCode.INVALID_INPUT


# -- approval ---------------------------------------------------------------------------------


def test_preauthorized_plan_queues_and_expansion_requires_approval():
    m = reach(S.PLANNING)
    m = step(m.submit_plan(m.revision, single_plan(1, frozenset({"read"})), {"read"}))
    assert m.state is S.QUEUED and m.approval is None
    m = step(m.start(m.revision, T0))
    m = step(m.pause(m.revision))
    m = step(m.replan(m.revision, Reason(ReasonCode.SCOPE_CHANGED)))
    m = step(m.submit_plan(m.revision, single_plan(2, frozenset({"read", "write"})), {"read"}))
    assert m.state is S.AWAITING_APPROVAL


@pytest.mark.parametrize(
    "overrides,code",
    [
        ({"plan_revision": 2}, RejectionCode.STALE_APPROVAL),
        ({"expires_at": T0}, RejectionCode.APPROVAL_EXPIRED),
        ({"permitted_actions": frozenset({"submit_order"})}, RejectionCode.APPROVAL_INSUFFICIENT),
        ({"mission": MissionRef(SHOP, "mission-other")}, RejectionCode.SCOPE_MISMATCH),
    ],
)
def test_unusable_approvals_are_rejected(overrides, code):
    m = reach(S.AWAITING_APPROVAL)
    with pytest.raises(MissionRejected) as error:
        m.approve(m.revision, approval_for(m, **overrides), T0)
    assert error.value.code is code and m.state is S.AWAITING_APPROVAL


def test_approval_of_a_replaced_plan_revision_is_stale():
    m = reach(S.AWAITING_APPROVAL)
    old = approval_for(m)
    m = step(m.replan(m.revision, Reason(ReasonCode.APPROVAL_REVISION_CHANGED)))
    m = step(m.submit_plan(m.revision, checkout_plan(2), frozenset()))
    with pytest.raises(MissionRejected) as error:
        m.approve(m.revision, old, T0)
    assert error.value.code is RejectionCode.STALE_APPROVAL
    approved = step(m.approve(m.revision, approval_for(m), T0))
    assert approved.approval is not None and approved.approval.plan_revision == 2


def test_replanning_clears_a_granted_approval():
    m = reach(S.QUEUED)
    assert m.approval is not None
    m = step(m.start(m.revision, T0))
    m = step(m.pause(m.revision))
    assert step(m.replan(m.revision, Reason(ReasonCode.SCOPE_CHANGED))).approval is None


def test_naive_times_are_rejected():
    m = reach(S.AWAITING_APPROVAL)
    with pytest.raises(MissionRejected):
        m.approve(m.revision, approval_for(m), T0.replace(tzinfo=None))
    with pytest.raises(MissionRejected):
        approval_for(m, expires_at=T0.replace(tzinfo=None))


def test_denial_cancels_with_a_reason():
    m = reach(S.AWAITING_APPROVAL)
    m = step(m.deny(m.revision, "outside change window"))
    assert m.state is S.CANCELLING and m.reason == Reason(
        ReasonCode.APPROVAL_DENIED, "outside change window"
    )


def test_block_during_planning_resumes_to_planning_not_queued():
    m = reach(S.PLANNING)
    m = step(m.block(m.revision, Reason(ReasonCode.UNRESOLVED_REQUIREMENT)))
    m = step(m.resume(m.revision, T0))
    assert m.state is S.PLANNING and m.plan is None and not m.blocked_in_planning
    with pytest.raises(MissionRejected) as error:
        m.start(m.revision, T0)
    assert error.value.code is RejectionCode.ILLEGAL_TRANSITION


def test_block_after_replan_cannot_requeue_the_unapproved_plan():
    m = reach(S.AWAITING_APPROVAL)
    m = step(m.replan(m.revision, Reason(ReasonCode.APPROVAL_REVISION_CHANGED)))
    assert m.authorized_plan is None and m.plan is not None
    m = step(m.block(m.revision, Reason(ReasonCode.UNRESOLVED_REQUIREMENT)))
    m = step(m.resume(m.revision, T0))
    assert m.state is S.PLANNING and m.approval is None
    m = step(m.submit_plan(m.revision, checkout_plan(2), frozenset()))
    assert m.state is S.AWAITING_APPROVAL


@pytest.mark.parametrize("authorized", [None, 0])
def test_resume_and_requeue_reject_an_unauthorized_plan(authorized):
    """Defense in depth for rehydrated or hand-built aggregates."""

    blocked = replace(reach(S.PAUSED), authorized_plan=authorized)
    with pytest.raises(MissionRejected) as error:
        blocked.resume(blocked.revision, T0)
    assert error.value.code is RejectionCode.PLAN_UNAUTHORIZED
    recovering = replace(reach(S.RECOVERING), authorized_plan=authorized)
    with pytest.raises(MissionRejected) as error:
        recovering.reconcile(recovering.revision, Reconciliation.PRESENT)
    assert error.value.code is RejectionCode.PLAN_UNAUTHORIZED


@pytest.mark.parametrize("state", list(MissionState))
def test_queued_and_later_states_hold_an_authorized_plan(state):
    m = reach(state)
    if state not in {S.CREATED, S.PLANNING, S.AWAITING_APPROVAL}:
        assert m.plan is not None and m.authorized_plan == m.plan.revision


# -- elapsed bound ------------------------------------------------------------------------------


def test_elapsed_bound_blocks_start_and_resume():
    late = T0 + timedelta(hours=1, seconds=1)
    m = reach(S.QUEUED)
    with pytest.raises(MissionRejected) as error:
        m.start(m.revision, late)
    assert error.value.code is RejectionCode.BOUND_EXCEEDED
    paused = reach(S.PAUSED)
    with pytest.raises(MissionRejected):
        paused.resume(paused.revision, late)


# -- cancellation and races ----------------------------------------------------------------------


@pytest.mark.parametrize("state", sorted(ACTIVE))
def test_every_active_state_accepts_cancellation(state):
    m = reach(state)
    change = m.cancel(m.revision, REASON)
    assert change.mission.state is S.CANCELLING and change.event is not None


def test_repeated_cancellation_is_idempotent_without_dispatch():
    running = reach(S.RUNNING)
    m = step(running.cancel(running.revision, REASON))
    for revision in (m.revision, m.revision - 1):
        again = m.cancel(revision, Reason(ReasonCode.POLICY_REVOKED))
        assert again.event is None and again.mission is m


@pytest.mark.parametrize("state", sorted(TERMINAL))
def test_cancellation_after_commit_returns_the_committed_outcome(state):
    m = reach(state)
    change = m.cancel(1, REASON)
    assert change.event is None and change.mission is m and change.mission.state is state


@pytest.mark.parametrize("first", ["cancel", "complete"])
def test_cancel_and_complete_race_in_both_orders(first):
    snapshot = reach(S.EVALUATING)
    attempts = {
        "cancel": lambda m: m.cancel(snapshot.revision, REASON),
        "complete": lambda m: m.complete(snapshot.revision, EvidenceStatus.COMPLETE),
    }
    winner = attempts[first](snapshot).mission
    second = "complete" if first == "cancel" else "cancel"
    if second == "cancel":
        late = attempts[second](winner)
        assert late.event is None and late.mission.state is S.COMPLETED
    else:
        with pytest.raises(MissionRejected) as error:
            attempts[second](winner)
        assert error.value.code is RejectionCode.STALE_REVISION
        with pytest.raises(MissionRejected) as error:
            winner.complete(winner.revision, EvidenceStatus.COMPLETE)
        assert error.value.code is RejectionCode.ILLEGAL_TRANSITION
        assert winner.state is S.CANCELLING


RACERS: dict[str, Callable[[Mission, int], Change]] = {
    "cancel": lambda m, r: m.cancel(r, REASON),
    "pause": lambda m, r: m.pause(r),
    "interrupt": lambda m, r: m.interrupt(r),
    "evaluate": lambda m, r: m.begin_evaluation(r),
    "block": lambda m, r: m.block(r, Reason(ReasonCode.MISSING_INPUT)),
}


@pytest.mark.parametrize("order", list(itertools.permutations(RACERS)), ids=str)
def test_concurrent_commands_from_one_snapshot_commit_exactly_once(order):
    snapshot = reach(S.RUNNING)
    current, committed = snapshot, []
    for name in order:
        try:
            change = RACERS[name](current, snapshot.revision)
        except MissionRejected as error:
            assert error.code is RejectionCode.STALE_REVISION
            continue
        if change.event is not None:
            committed.append(name)
        current = change.mission
    assert committed == [order[0]]
    assert current.revision == snapshot.revision + 1


# -- interruption and recovery ---------------------------------------------------------------


@pytest.mark.parametrize("result", [Reconciliation.PRESENT, Reconciliation.ABSENT])
def test_interruption_reconciles_before_requeue(result):
    m = reach(S.RECOVERING)
    assert m.unknown_effect and m.recoveries == 1
    m = step(m.reconcile(m.revision, result))
    assert m.state is S.QUEUED and not m.unknown_effect and m.reason is None


def test_inconclusive_lookup_blocks_and_forbids_blind_resume_or_replan():
    recovering = reach(S.RECOVERING)
    m = step(recovering.reconcile(recovering.revision, Reconciliation.INCONCLUSIVE))
    assert m.state is S.BLOCKED and m.reason == Reason(ReasonCode.UNKNOWN_EFFECT)
    for attempt in (lambda: m.resume(m.revision, T0), lambda: m.replan(m.revision, REASON)):
        with pytest.raises(MissionRejected) as error:
            attempt()
        assert error.value.code is RejectionCode.UNRESOLVED_EFFECT
    unchanged = m.reconcile(m.revision, Reconciliation.INCONCLUSIVE)
    assert unchanged.event is None
    m = step(m.reconcile(m.revision, Reconciliation.PRESENT))
    assert m.state is S.QUEUED


def test_exhausted_recovery_fails_after_settlement():
    m = reach(S.RUNNING)
    for _ in range(LIMITS.max_recoveries):
        m = step(m.interrupt(m.revision))
        m = step(m.reconcile(m.revision, Reconciliation.ABSENT))
        m = step(m.start(m.revision, T0))
    m = step(m.interrupt(m.revision))
    m = step(m.reconcile(m.revision, Reconciliation.PRESENT))
    assert m.state is S.FAILED and m.reason == Reason(ReasonCode.RECOVERY_EXHAUSTED)
    assert m.recoveries == LIMITS.max_recoveries + 1 and not m.unknown_effect


def test_cancellation_during_recovery_reconciles_without_requeue():
    recovering = reach(S.RECOVERING)
    m = step(recovering.cancel(recovering.revision, REASON))
    m = step(m.record_cleanup(m.revision, CleanupOutcome(CleanupStatus.PENDING)))
    with pytest.raises(MissionRejected) as error:
        m.finish_cancellation(m.revision, EvidenceStatus.COMPLETE)
    assert error.value.code is RejectionCode.UNRESOLVED_EFFECT
    assert m.reconcile(m.revision, Reconciliation.INCONCLUSIVE).event is None
    m = step(m.reconcile(m.revision, Reconciliation.PRESENT))
    assert m.state is S.CANCELLING and m.reason == REASON and not m.unknown_effect
    with pytest.raises(MissionRejected) as error:
        m.finish_cancellation(m.revision, EvidenceStatus.COMPLETE)
    assert error.value.code is RejectionCode.CLEANUP_UNSETTLED
    orphan = CleanupOutcome(CleanupStatus.UNRESOLVED, None, "owner-ops", T0 + timedelta(hours=2))
    m = step(m.record_cleanup(m.revision, orphan))
    m = step(m.finish_cancellation(m.revision, EvidenceStatus.COMPLETE))
    assert m.state is S.CANCELLED and m.cleanup.status is CleanupStatus.UNRESOLVED


def test_reconcile_requires_an_unknown_effect():
    running = reach(S.RUNNING)
    m = step(running.block(running.revision, Reason(ReasonCode.MISSING_INPUT)))
    with pytest.raises(MissionRejected) as error:
        m.reconcile(m.revision, Reconciliation.PRESENT)
    assert error.value.code is RejectionCode.ILLEGAL_TRANSITION


# -- evidence and cleanup are reported separately --------------------------------------------------


@pytest.mark.parametrize("evidence", [EvidenceStatus.PENDING, EvidenceStatus.INCOMPLETE])
def test_completion_requires_complete_evidence(evidence):
    m = reach(S.EVALUATING)
    with pytest.raises(MissionRejected) as error:
        m.complete(m.revision, evidence)
    assert error.value.code is RejectionCode.EVIDENCE_INCOMPLETE


def test_failure_and_cancellation_record_final_evidence():
    m = reach(S.EVALUATING)
    with pytest.raises(MissionRejected):
        m.fail(m.revision, REASON, EvidenceStatus.PENDING)
    failed = step(m.fail(m.revision, REASON, EvidenceStatus.INCOMPLETE))
    assert (failed.state, failed.evidence) == (S.FAILED, EvidenceStatus.INCOMPLETE)
    c = reach(S.CANCELLING)
    with pytest.raises(MissionRejected):
        c.finish_cancellation(c.revision, EvidenceStatus.PENDING)


def test_cleanup_remains_observable_after_business_settlement():
    running = reach(S.RUNNING)
    m = step(running.record_cleanup(running.revision, CleanupOutcome(CleanupStatus.PENDING)))
    m = step(m.begin_evaluation(m.revision))
    m = step(m.complete(m.revision, EvidenceStatus.COMPLETE))
    orphan = CleanupOutcome(CleanupStatus.UNRESOLVED, None, "owner-ops", T0 + timedelta(hours=1))
    m = step(m.record_cleanup(m.revision, orphan))
    assert m.state is S.COMPLETED and m.cleanup == orphan
    assert m.record_cleanup(m.revision - 3, orphan).event is None
    released = CleanupOutcome(CleanupStatus.RELEASED, "release-receipt-1")
    m = step(m.record_cleanup(m.revision, released))
    with pytest.raises(MissionRejected) as error:
        m.record_cleanup(m.revision, CleanupOutcome(CleanupStatus.PENDING))
    assert error.value.code is RejectionCode.ILLEGAL_TRANSITION
    assert m.state is S.COMPLETED


@pytest.mark.parametrize(
    "current,target",
    [
        (CleanupStatus.NONE, CleanupOutcome(CleanupStatus.RELEASED, "receipt")),
        (CleanupStatus.PENDING, CleanupOutcome()),
    ],
)
def test_illegal_cleanup_transitions(current, target):
    m = reach(S.RUNNING)
    if current is CleanupStatus.PENDING:
        m = step(m.record_cleanup(m.revision, CleanupOutcome(CleanupStatus.PENDING)))
    with pytest.raises(MissionRejected) as error:
        m.record_cleanup(m.revision, target)
    assert error.value.code is RejectionCode.ILLEGAL_TRANSITION


def test_stale_cleanup_change_is_rejected():
    m = reach(S.RUNNING)
    with pytest.raises(MissionRejected) as error:
        m.record_cleanup(m.revision - 1, CleanupOutcome(CleanupStatus.PENDING))
    assert error.value.code is RejectionCode.STALE_REVISION


@pytest.mark.parametrize(
    "build",
    [
        lambda: CleanupOutcome(CleanupStatus.RELEASED),
        lambda: CleanupOutcome(CleanupStatus.PENDING, "receipt"),
        lambda: CleanupOutcome(CleanupStatus.UNRESOLVED, None, "owner"),
        lambda: CleanupOutcome(CleanupStatus.UNRESOLVED, None, None, T0),
        lambda: CleanupOutcome(CleanupStatus.PENDING, None, "owner", T0),
        lambda: CleanupOutcome(CleanupStatus.UNRESOLVED, None, "owner", T0.replace(tzinfo=None)),
    ],
)
def test_unconfirmed_release_and_ownerless_orphans_are_rejected(build):
    with pytest.raises(MissionRejected) as error:
        build()
    assert error.value.code is RejectionCode.INVALID_INPUT


# -- architecture ----------------------------------------------------------------------------------


def test_domain_module_uses_only_the_standard_library():
    path = Path(domain.__file__)
    source = path.read_text()
    assert not violations(str(path), source)
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module.split(".")[0])
    assert imported <= sys.stdlib_module_names


def test_aggregate_is_immutable():
    m = reach(S.RUNNING)
    with pytest.raises(AttributeError):
        m.state = S.COMPLETED  # ty: ignore[invalid-assignment]
