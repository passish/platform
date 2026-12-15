"""Framework-free admission rules (#44): budgets, reservations, leases, policies, fairness.

No storage, clock or runtime: every time and identity is supplied. Shop and booking
are synthetic product identifiers.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from passish_api.domain.admission import (
    AdmissionRejected,
    Candidate,
    Occurrence,
    PickRule,
    Policy,
    PolicyMode,
    PolicyStatus,
    PolicyTerms,
    SchedulerConfig,
    Served,
    TriggerKind,
    Verdict,
    VerdictReason,
    WorkSpec,
    evaluate_occurrence,
    order,
)
from passish_api.domain.assignment import (
    Assignment,
    AssignmentRejected,
    AssignmentRejection,
    AssignmentStatus,
    Delivery,
    Outcome,
    PriorityClass,
    Proof,
    WorkKind,
)
from passish_api.domain.mission import MissionLimits, Reconciliation
from passish_api.domain.resources import (
    BudgetAccount,
    Purpose,
    Reservation,
    ReservationStatus,
    ResourceKind,
    ResourceRejected,
    ResourceRejection,
    Resources,
)

T0 = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
LEASE = timedelta(minutes=2)
CAPS = frozenset({"browser"})


def res(**amounts: int) -> Resources:
    return Resources.of({ResourceKind(k): v for k, v in amounts.items()})


# -- resources --------------------------------------------------------------------------


def test_resources_are_canonical_and_reject_unknown_or_negative_amounts():
    assert res(tokens=0, worker_slots=2) == res(worker_slots=2)
    assert res(worker_slots=2) + res(tokens=3) == res(tokens=3, worker_slots=2)
    assert res(worker_slots=1).minus(res(worker_slots=5)) == Resources()
    bad_inputs: list[dict[str, Any]] = [
        {"gpu": 1},
        {"tokens": -1},
        {"tokens": True},
        {"tokens": 1.5},
    ]
    for bad in bad_inputs:
        with pytest.raises(ResourceRejected):
            Resources.of(bad)
    with pytest.raises(ResourceRejected):
        Resources(((ResourceKind.TOKENS, 1), (ResourceKind.CPU_MILLIS, 1)))  # Unsorted.


def test_work_cannot_use_the_cleanup_reserve_and_unconfigured_kinds_are_denied():
    account = BudgetAccount(res(worker_slots=3), res(worker_slots=1))
    held = account.reserve(res(worker_slots=2), Purpose.WORK)
    with pytest.raises(ResourceRejected) as error:
        held.reserve(res(worker_slots=1), Purpose.WORK)
    assert error.value.code is ResourceRejection.INSUFFICIENT
    assert held.reserve(res(worker_slots=1), Purpose.CLEANUP).available(Purpose.CLEANUP) == (
        Resources()
    )
    assert account.shortfall(res(tokens=1), Purpose.WORK) == {ResourceKind.TOKENS}
    with pytest.raises(ResourceRejected):
        BudgetAccount(res(worker_slots=1), res(worker_slots=2))
    with pytest.raises(ResourceRejected):
        BudgetAccount(res(worker_slots=1), reserved=res(worker_slots=2))


def test_usage_charges_the_hold_once_records_overrun_and_release_returns_balance_once():
    account = BudgetAccount(res(tokens=100)).reserve(res(tokens=40), Purpose.WORK)
    hold = Reservation(res(tokens=40), Purpose.WORK, T0 + LEASE)
    hold, usage = hold.record_usage(res(tokens=30))
    account = account.charge(usage)
    assert (usage.charged, usage.overrun) == (res(tokens=30), Resources())
    hold, usage = hold.record_usage(res(tokens=25))
    account = account.charge(usage)
    assert (usage.charged, usage.overrun) == (res(tokens=10), res(tokens=15))
    assert (account.reserved, account.consumed, account.overrun) == (
        Resources(),
        res(tokens=40),
        res(tokens=15),
    )
    assert account.available(Purpose.WORK) == res(tokens=45)  # Overrun blocks new work.
    released, returned = hold.release()
    assert returned == Resources() and released.status is ReservationStatus.RELEASED
    assert released.release() == (released, Resources())
    late, usage = released.record_usage(res(tokens=5))
    assert usage.charged == Resources() and usage.overrun == res(tokens=5)
    assert late.used == res(tokens=60)


def test_reservation_renewal_never_revives_an_expired_or_released_hold():
    hold = Reservation(res(worker_slots=1), Purpose.WORK, T0 + LEASE)
    assert hold.renew(T0, T0 + 2 * LEASE).expires_at == T0 + 2 * LEASE
    with pytest.raises(ResourceRejected) as error:
        hold.renew(T0 + LEASE, T0 + 3 * LEASE)
    assert error.value.code is ResourceRejection.RESERVATION_EXPIRED
    with pytest.raises(ResourceRejected) as error:
        hold.release()[0].renew(T0, T0 + 3 * LEASE)
    assert error.value.code is ResourceRejection.RESERVATION_CLOSED


# -- assignments --------------------------------------------------------------------------


def assignment(max_attempts: int = 2, deadline: timedelta = timedelta(hours=1)) -> Assignment:
    return Assignment(
        "a-1",
        "m-1",
        1,
        "order",
        WorkKind.REGRESSION,
        PriorityClass.STANDARD,
        CAPS,
        "env-1",
        res(worker_slots=1),
        max_attempts,
        T0 + deadline,
        T0,
    )


def code(call, expected: AssignmentRejection) -> None:
    with pytest.raises(AssignmentRejected) as error:
        call()
    assert error.value.code is expected


def test_claim_fences_generation_and_bounds_lease_by_deadline():
    work = assignment(deadline=timedelta(minutes=1))
    code(
        lambda: work.claim("w", frozenset(), "fp", T0, LEASE),
        AssignmentRejection.CAPABILITY_MISMATCH,
    )
    claimed = work.claim("w", CAPS, "fp", T0, LEASE)
    assert (claimed.generation, claimed.attempts, claimed.delivery) == (1, 1, Delivery.PENDING)
    assert claimed.lease_expires_at == T0 + timedelta(minutes=1)
    assert claimed.operation_key == "m-1:1:order"
    code(lambda: claimed.claim("w2", CAPS, "fp", T0, LEASE), AssignmentRejection.ILLEGAL_TRANSITION)
    code(
        lambda: work.claim("w", CAPS, "fp", T0 + LEASE, LEASE), AssignmentRejection.DEADLINE_PASSED
    )
    code(lambda: claimed.heartbeat(2, "w", T0, LEASE), AssignmentRejection.STALE_GENERATION)
    code(lambda: claimed.heartbeat(1, "x", T0, LEASE), AssignmentRejection.WRONG_WORKER)


def test_expired_lease_is_never_revived_and_unsent_work_is_requeued_without_spending_an_attempt():
    claimed = assignment(max_attempts=1).claim("w", CAPS, "fp", T0, LEASE)
    later = T0 + LEASE
    code(lambda: claimed.heartbeat(1, "w", later, LEASE), AssignmentRejection.LEASE_EXPIRED)
    code(lambda: claimed.begin_send(1, later), AssignmentRejection.LEASE_EXPIRED)
    assert claimed.expire(T0) is None
    requeued = claimed.expire(later)
    assert requeued is not None
    assert (requeued.status, requeued.attempts, requeued.generation) == (
        AssignmentStatus.ELIGIBLE,
        0,
        1,
    )
    code(
        lambda: requeued.complete(1, "w", Outcome.SUCCEEDED, later),
        AssignmentRejection.STALE_GENERATION,
    )
    assert requeued.claim("w2", CAPS, "fp", later, LEASE).generation == 2


@pytest.mark.parametrize("delivery", [Delivery.SENDING, Delivery.DELIVERED, Delivery.UNKNOWN])
def test_possibly_started_work_becomes_uncertain_and_is_never_reassigned(delivery: Delivery):
    claimed = assignment().claim("w", CAPS, "fp", T0, LEASE)
    sending = claimed.begin_send(1, T0)
    started = (
        sending
        if delivery is Delivery.SENDING
        else sending.record_delivery(1, delivery is Delivery.DELIVERED)
    )
    expired = started.expire(T0 + LEASE)
    assert expired is not None and expired.status is AssignmentStatus.UNCERTAIN
    assert expired.claimable(CAPS, T0 + LEASE) is AssignmentRejection.ILLEGAL_TRANSITION
    assert expired.stop("cancelled").stop_requested


def test_completion_is_idempotent_and_only_no_effect_failures_retry():
    claimed = assignment(max_attempts=2).claim("w", CAPS, "fp", T0, LEASE)
    done = claimed.complete(1, "w", Outcome.SUCCEEDED, T0)
    assert done.status is AssignmentStatus.COMPLETED
    assert done.complete(1, "w", Outcome.SUCCEEDED, T0) is done
    code(
        lambda: done.complete(1, "w", Outcome.FAILED_NO_EFFECT, T0),
        AssignmentRejection.STALE_GENERATION,
    )
    retry = claimed.complete(1, "w", Outcome.FAILED_NO_EFFECT, T0)
    assert (retry.status, retry.attempts) == (AssignmentStatus.ELIGIBLE, 1)
    second = retry.claim("w", CAPS, "fp", T0, LEASE)
    exhausted = second.complete(2, "w", Outcome.FAILED_NO_EFFECT, T0)
    assert (exhausted.status, exhausted.reason) == (AssignmentStatus.FAILED, "attempts_exhausted")
    unknown = claimed.complete(1, "w", Outcome.EFFECT_UNKNOWN, T0)
    assert unknown.status is AssignmentStatus.UNCERTAIN


def test_stop_fences_unsent_work_and_forbids_another_submission_for_started_work():
    claimed = assignment().claim("w", CAPS, "fp", T0, LEASE)
    assert claimed.stop("revoked").status is AssignmentStatus.CANCELLED
    unknown = claimed.begin_send(1, T0).record_delivery(1, False)
    stopped = unknown.stop("revoked")
    assert stopped.status is AssignmentStatus.CLAIMED and stopped.stop_requested
    code(lambda: stopped.begin_send(1, T0), AssignmentRejection.STOP_REQUESTED)
    assert stopped.complete(1, "w", Outcome.FAILED_NO_EFFECT, T0).status is (
        AssignmentStatus.CANCELLED
    )
    code(lambda: unknown.record_delivery(1, True), AssignmentRejection.STALE_GENERATION)


# -- reconciliation (#46) ---------------------------------------------------------------------


def uncertain(max_attempts: int = 2) -> Assignment:
    claimed = assignment(max_attempts).claim("w", CAPS, "fp", T0, LEASE)
    return claimed.complete(1, "w", Outcome.EFFECT_UNKNOWN, T0)


def test_reconciliation_completes_a_present_effect_once_and_rejects_other_generations():
    work = uncertain()
    done = work.reconcile(1, Reconciliation.PRESENT, Proof.NONE, T0)
    assert (done.status, done.outcome, done.reason) == (
        AssignmentStatus.COMPLETED,
        Outcome.SUCCEEDED,
        "reconciled_present",
    )
    code(
        lambda: done.reconcile(1, Reconciliation.PRESENT, Proof.NONE, T0),
        AssignmentRejection.STALE_GENERATION,
    )
    code(
        lambda: work.reconcile(2, Reconciliation.PRESENT, Proof.NONE, T0),
        AssignmentRejection.STALE_GENERATION,
    )
    claimed = assignment().claim("w", CAPS, "fp", T0, LEASE)
    code(
        lambda: claimed.reconcile(1, Reconciliation.PRESENT, Proof.NONE, T0),
        AssignmentRejection.STALE_GENERATION,
    )


@pytest.mark.parametrize("result", [Reconciliation.INCONCLUSIVE, Reconciliation.ABSENT])
def test_unproven_absence_and_inconclusive_lookups_keep_the_work_uncertain(result):
    work = uncertain()
    assert work.reconcile(1, result, Proof.NONE, T0) is work
    assert work.reconcile(1, Reconciliation.INCONCLUSIVE, Proof.TARGET_FENCED, T0) is work


@pytest.mark.parametrize("proof", [Proof.NO_INTENT, Proof.TARGET_FENCED])
def test_proven_absence_retries_within_bounds_unless_stopped_or_unauthorized(proof):
    retry = uncertain().reconcile(1, Reconciliation.ABSENT, proof, T0)
    assert (retry.status, retry.generation, retry.outcome) == (
        AssignmentStatus.ELIGIBLE,
        1,
        Outcome.FAILED_NO_EFFECT,
    )
    claimed = retry.claim("w2", CAPS, "fp", T0, LEASE)
    assert (claimed.generation, claimed.operation_key) == (2, "m-1:1:order")
    exhausted = uncertain(max_attempts=1).reconcile(1, Reconciliation.ABSENT, proof, T0)
    assert (exhausted.status, exhausted.reason) == (AssignmentStatus.FAILED, "attempts_exhausted")
    late = uncertain().reconcile(1, Reconciliation.ABSENT, proof, T0 + timedelta(hours=1))
    assert (late.status, late.reason) == (AssignmentStatus.FAILED, "deadline_passed")
    stopped = uncertain().stop("operator").reconcile(1, Reconciliation.ABSENT, proof, T0)
    assert (stopped.status, stopped.reason) == (AssignmentStatus.CANCELLED, "operator")
    refused = uncertain().reconcile(1, Reconciliation.ABSENT, proof, T0, "authority_revoked")
    assert (refused.status, refused.reason) == (AssignmentStatus.CANCELLED, "authority_revoked")


# -- policies -------------------------------------------------------------------------------


LIMITS = MissionLimits(3, 4, 9, 3, 3, 2, timedelta(hours=1))


def work(**changes: object) -> WorkSpec:
    values: dict[str, Any] = {
        "objective": "Booking availability probe",
        "target_revision": "r7",
        "environment_id": "env-1",
        "execution_profile": "browser-default",
        "evidence": frozenset({"booking_record"}),
        "actions": frozenset({"create_booking"}),
        "capabilities": CAPS,
        "kind": WorkKind.EXPLORATION,
        "priority": PriorityClass.BACKGROUND,
        "estimate": res(worker_slots=1),
        "mission_budget": res(worker_slots=2),
        "limits": LIMITS,
    }
    values.update(changes)
    return WorkSpec(**values)


def terms(**changes: object) -> PolicyTerms:
    values: dict[str, Any] = {
        "mode": PolicyMode.APPROVAL_REQUIRED,
        "triggers": frozenset({TriggerKind.RELEASE_EVENT}),
        "work": work(),
        "cooldown": timedelta(minutes=10),
        "concurrency_cap": 1,
        "spend_window": timedelta(hours=1),
        "spend_cap": res(worker_slots=2),
        "expires_at": T0 + timedelta(days=1),
        "interval": None,
    }
    values.update(changes)
    return PolicyTerms(**values)


def occurrence(**changes: object) -> Occurrence:
    values: dict[str, Any] = {
        "policy_id": "p",
        "policy_revision": 1,
        "occurrence_id": "o",
        "trigger": TriggerKind.RELEASE_EVENT,
        "observed_at": T0,
    }
    values.update(changes)
    return Occurrence(**values)


def test_work_specs_and_policy_terms_reject_unbounded_or_ambiguous_input():
    for bad in (
        {"evidence": frozenset()},
        {"estimate": Resources()},
        {"mission_budget": res(tokens=1)},
        {"kind": WorkKind.CLEANUP},
        {"actions": "submit_order"},
    ):
        with pytest.raises(AdmissionRejected):
            work(**bad)
    for bad in (
        {"triggers": frozenset()},
        {"concurrency_cap": 0},
        {"spend_cap": Resources()},
        {"interval": timedelta(hours=1)},
        {"triggers": frozenset({TriggerKind.SCHEDULE})},
        {"expires_at": datetime(2026, 12, 16)},
    ):
        with pytest.raises(AdmissionRejected):
            terms(**bad)


def test_policy_is_off_by_default_and_grant_expansion_suspends_it():
    policy = Policy("p", "owner", terms(mode=PolicyMode.PREAUTHORIZED))
    assert policy.status is PolicyStatus.DISABLED
    assert policy.terms.granted_actions == {"create_booking"}
    enabled = policy.with_status(PolicyStatus.ENABLED)
    same = enabled.revise(terms(mode=PolicyMode.PREAUTHORIZED, cooldown=timedelta(0)))
    assert (same.revision, same.status) == (2, PolicyStatus.ENABLED)
    wider = enabled.revise(
        terms(mode=PolicyMode.PREAUTHORIZED, work=work(actions=frozenset({"create_booking", "x"})))
    )
    assert (wider.revision, wider.status) == (2, PolicyStatus.SUSPENDED)
    narrower = enabled.revise(terms(mode=PolicyMode.APPROVAL_REQUIRED))
    assert narrower.status is PolicyStatus.ENABLED and narrower.terms.granted_actions == set()
    revoked = enabled.with_status(PolicyStatus.REVOKED)
    with pytest.raises(AdmissionRejected):
        revoked.with_status(PolicyStatus.ENABLED)
    with pytest.raises(AdmissionRejected):
        revoked.revise(terms())


def test_every_control_write_advances_the_version_and_keeps_the_grant_revision():
    policy = Policy("p", "owner", terms(mode=PolicyMode.PREAUTHORIZED))
    enabled = policy.with_status(PolicyStatus.ENABLED)
    paused = enabled.with_status(PolicyStatus.SUSPENDED)
    resumed = paused.with_status(PolicyStatus.ENABLED)
    # Same status as ``enabled`` (ABA), yet a distinct version; the grant is unchanged.
    assert resumed.status is enabled.status and resumed.version != enabled.version
    assert [p.version for p in (policy, enabled, paused, resumed)] == [1, 2, 3, 4]
    assert {p.revision for p in (policy, enabled, paused, resumed)} == {1}
    revised = resumed.revise(terms(mode=PolicyMode.PREAUTHORIZED))
    assert (revised.revision, revised.version) == (2, 5)
    kept = replace(revised, last_admitted_at=T0, next_evaluation_at=T0)
    assert (kept.revision, kept.version) == (2, 5)  # Bookkeeping is not a control write.
    for bad in (0, -1, True, "2"):
        with pytest.raises(AdmissionRejected):
            replace(policy, version=bad)


def evaluate(policy: Policy, event: Occurrence | None = None, **state: object):
    values: dict[str, Any] = {
        "now": T0,
        "owner_authorized": True,
        "active_missions": 0,
        "window_spend": Resources(),
    }
    values.update(state)
    return evaluate_occurrence(policy, event or occurrence(), **values)


def test_occurrence_checks_authority_before_capacity_in_a_fixed_order():
    enabled = Policy("p", "owner", terms()).with_status(PolicyStatus.ENABLED)
    cases = [
        (enabled, occurrence(policy_revision=2), {}, VerdictReason.POLICY_REVISION_STALE),
        (enabled.with_status(PolicyStatus.REVOKED), None, {}, VerdictReason.POLICY_REVOKED),
        (enabled, None, {"now": T0 + timedelta(days=2)}, VerdictReason.POLICY_EXPIRED),
        (enabled, None, {"owner_authorized": False}, VerdictReason.OWNER_UNAUTHORIZED),
        (Policy("p", "owner", terms()), None, {}, VerdictReason.POLICY_NOT_ENABLED),
        (
            enabled,
            occurrence(trigger=TriggerKind.STALE_EVIDENCE),
            {},
            VerdictReason.TRIGGER_NOT_ALLOWED,
        ),
        (enabled, occurrence(caused_by_policy="p"), {}, VerdictReason.SELF_TRIGGERED),
        (
            replace(enabled, last_admitted_at=T0),
            None,
            {},
            VerdictReason.COOLDOWN,
        ),
        (enabled, None, {"active_missions": 1}, VerdictReason.CONCURRENCY_CAP),
        (enabled, None, {"window_spend": res(worker_slots=2)}, VerdictReason.SPEND_WINDOW),
    ]
    for policy, event, state, reason in cases:
        assert evaluate(policy, event, **state).reason is reason
    assert evaluate(enabled).verdict is Verdict.ADMIT
    observe = Policy("p", "o", terms(mode=PolicyMode.OBSERVE_ONLY), status=PolicyStatus.ENABLED)
    assert evaluate(observe).verdict is Verdict.PROPOSE
    with pytest.raises(AdmissionRejected):
        evaluate(enabled, occurrence(policy_id="q"))


def test_missed_intervals_fold_into_one_and_cooldown_reports_the_next_time():
    scheduled = Policy(
        "p",
        "owner",
        terms(triggers=frozenset({TriggerKind.SCHEDULE}), interval=timedelta(hours=1)),
        status=PolicyStatus.ENABLED,
    )
    now = T0 + timedelta(hours=5)
    first = evaluate(
        scheduled,
        occurrence(trigger=TriggerKind.SCHEDULE, scheduled_for=T0 + timedelta(hours=1)),
        now=now,
    )
    assert first.verdict is Verdict.ADMIT and first.next_evaluation_at == now + timedelta(hours=1)
    advanced = replace(scheduled, next_evaluation_at=now)
    missed = evaluate(
        advanced,
        occurrence(trigger=TriggerKind.SCHEDULE, scheduled_for=T0 + timedelta(hours=2)),
        now=now,
    )
    assert (missed.verdict, missed.reason) == (Verdict.SUPPRESS, VerdictReason.MISSED_INTERVAL)
    with pytest.raises(AdmissionRejected):
        occurrence(trigger=TriggerKind.SCHEDULE)  # Scheduled occurrences name their slot.


# -- scheduling -------------------------------------------------------------------------------


def candidate(key: str, product: str, kind: WorkKind, priority: PriorityClass, minute: int = 0):
    return Candidate(key, product, kind, priority, T0 + timedelta(minutes=minute))


def test_protected_exploration_is_served_within_its_window_under_sustained_demand():
    shop = [
        candidate(f"s{i}", "shop", WorkKind.REGRESSION, PriorityClass.URGENT) for i in range(20)
    ]
    booking = [candidate("b", "booking", WorkKind.EXPLORATION, PriorityClass.BACKGROUND, 5)]
    recent = [Served("shop", WorkKind.REGRESSION)] * 3
    picks = order(shop + booking, recent, SchedulerConfig(), T0 + timedelta(minutes=5))
    assert picks[0].candidate.key == "b" and picks[0].rule is PickRule.PROTECTED_EXPLORATION
    unprotected = SchedulerConfig(exploration_share=0, max_promotion=0)
    picks = order(shop + booking, recent, unprotected, T0 + timedelta(minutes=5))
    assert [p.candidate.key for p in picks].index("b") == 20  # Starved without protection.


def test_weighted_fair_share_aging_and_cleanup_first_are_deterministic():
    work = [
        candidate(f"s{i}", "shop", WorkKind.REGRESSION, PriorityClass.STANDARD) for i in range(4)
    ]
    work += [
        candidate(f"b{i}", "booking", WorkKind.REGRESSION, PriorityClass.STANDARD, 1)
        for i in range(4)
    ]
    config = SchedulerConfig(exploration_share=0, product_weights={"shop": 3})
    picks = order(work, [], config, T0 + timedelta(minutes=1))
    products = [p.candidate.product_id for p in picks]
    assert products[:4].count("shop") == 3  # Weight 3 earns three of every four.
    assert order(work, [], config, T0 + timedelta(minutes=1)) == picks
    old = candidate("old", "booking", WorkKind.REGRESSION, PriorityClass.BACKGROUND, -30)
    fresh = candidate("new", "shop", WorkKind.REGRESSION, PriorityClass.STANDARD, 0)
    aged = order([fresh, old], [], SchedulerConfig(exploration_share=0), T0)
    assert aged[0].candidate.key == "old" and aged[0].effective_priority is PriorityClass.STANDARD
    capped = order(
        [candidate("u", "shop", WorkKind.REGRESSION, PriorityClass.URGENT), old],
        [],
        SchedulerConfig(exploration_share=0),
        T0,
    )
    assert capped[0].candidate.key == "u"  # Aging promotes at most one class by default.
    cleanup = candidate("c", "shop", WorkKind.CLEANUP, PriorityClass.BACKGROUND)
    assert order([fresh, cleanup], [], SchedulerConfig(), T0)[0].rule is PickRule.CLEANUP_FIRST
    assert len(order(work, [], SchedulerConfig(max_batch=3), T0)) == 3
    with pytest.raises(AdmissionRejected):
        SchedulerConfig(exploration_share=5, exploration_window=4)
    with pytest.raises(AdmissionRejected):
        SchedulerConfig(product_weights={"shop": 0})
