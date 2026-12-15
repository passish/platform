"""Admission v1 documents round-trip canonically and decode strictly (#44)."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from passish_api.application.admission_contract import (
    ASSIGNMENT_FIELDS,
    AdmissionOutcome,
    AdmissionResult,
    decode_admission,
    decode_assignment,
    decode_explicit_request,
    decode_occurrence,
    decode_policy,
    decode_reservation,
    decode_resources,
    encode_admission,
    encode_assignment,
    encode_occurrence,
    encode_policy,
    encode_reservation,
    encode_work,
    work_fingerprint,
)
from passish_api.application.mission_contract import ContractViolation
from passish_api.domain.admission import (
    Occurrence,
    Policy,
    PolicyMode,
    PolicyStatus,
    PolicyTerms,
    TriggerKind,
    WorkSpec,
)
from passish_api.domain.assignment import Assignment, Outcome, PriorityClass, WorkKind
from passish_api.domain.mission import MissionLimits
from passish_api.domain.resources import Purpose, Reservation, ResourceKind, Resources

T0 = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
ENV = "7d4c5e2a-1111-4222-8333-944455556666"
ORG, SHOP = UUID(int=1), UUID(int=2)
SLOT = Resources.of({ResourceKind.WORKER_SLOTS: 1})
WORK = WorkSpec(
    "Checkout regression",
    "r7",
    ENV,
    "browser-default",
    frozenset({"order_record", "evidence_b"}),
    frozenset({"submit_order"}),
    frozenset({"browser"}),
    WorkKind.REGRESSION,
    PriorityClass.STANDARD,
    SLOT,
    Resources.of({ResourceKind.WORKER_SLOTS: 2}),
    MissionLimits(3, 4, 9, 3, 3, 2, timedelta(hours=1)),
)


def request(**changes: Any) -> dict[str, Any]:
    return {"work": {**encode_work(WORK), **changes}, "fresh": False}


def test_explicit_request_is_canonical_and_fingerprint_depends_on_scope_and_grant():
    reordered = request(evidence=["order_record", "evidence_b"])
    assert (
        decode_explicit_request(reordered).canonical == decode_explicit_request(request()).canonical
    )
    base = work_fingerprint(ORG, SHOP, WORK, frozenset())
    assert work_fingerprint(ORG, SHOP, decode_explicit_request(reordered).work, frozenset()) == base
    assert work_fingerprint(ORG, UUID(int=3), WORK, frozenset()) != base
    assert work_fingerprint(ORG, SHOP, WORK, frozenset({"submit_order"})) != base


@pytest.mark.parametrize(
    ("changes", "pointer"),
    [
        ({"work_fingerprint": "x"}, "/arguments/work/work_fingerprint"),
        ({"kind": "cleanup"}, "/arguments/work"),
        ({"kind": "unknown"}, "/arguments/work/kind"),
        ({"estimate": {"gpu": 1}}, "/arguments/work/estimate/gpu"),
        ({"estimate": {"worker_slots": True}}, "/arguments/work/estimate/worker_slots"),
        ({"environment_id": "not-a-uuid"}, "/arguments/work/environment_id"),
        ({"evidence": ["a", "a"]}, "/arguments/work/evidence"),
    ],
)
def test_explicit_request_rejects_unknown_or_ambiguous_fields(changes, pointer):
    with pytest.raises(ContractViolation) as error:
        decode_explicit_request(request(**changes))
    assert error.value.path == pointer


def test_policy_occurrence_assignment_reservation_and_result_round_trip():
    terms = PolicyTerms(
        PolicyMode.PREAUTHORIZED,
        frozenset({TriggerKind.SCHEDULE, TriggerKind.RELEASE_EVENT}),
        WORK,
        timedelta(minutes=5),
        2,
        timedelta(hours=1),
        Resources.of({ResourceKind.WORKER_SLOTS: 4}),
        T0 + timedelta(days=1),
        timedelta(hours=1),
    )
    policy = Policy("p", "owner", terms, 3, PolicyStatus.ENABLED, T0, None)
    assert decode_policy(encode_policy(policy)) == policy
    event = Occurrence("p", 3, "o", TriggerKind.SCHEDULE, T0, T0, None)
    assert decode_occurrence(encode_occurrence(event)) == event
    claimed = Assignment(
        "a",
        "m",
        1,
        "order",
        WorkKind.EXPLORATION,
        PriorityClass.BACKGROUND,
        frozenset({"browser"}),
        ENV,
        SLOT,
        2,
        T0 + timedelta(hours=1),
        T0,
    ).claim("w", frozenset({"browser"}), "fp", T0, timedelta(minutes=2))
    done = claimed.complete(1, "w", Outcome.SUCCEEDED, T0)
    for value in (claimed, done):
        assert decode_assignment(encode_assignment(value)) == value
    assert set(encode_assignment(done)) == set(ASSIGNMENT_FIELDS)
    tampered = {**encode_assignment(done), "operation_key": "m:1:other"}
    with pytest.raises(ContractViolation):
        decode_assignment(tampered)
    hold = Reservation(SLOT, Purpose.CLEANUP, T0)
    assert decode_reservation(encode_reservation(hold)) == hold
    result = AdmissionResult(AdmissionOutcome.DEFERRED, "cooldown", "f" * 64, None, None)
    assert decode_admission(encode_admission(result)) == result
    with pytest.raises(ContractViolation):
        decode_policy({**encode_policy(policy), "schema_version": 2})
    with pytest.raises(ContractViolation):
        decode_resources({"worker_slots": -1}, "/r")
    naive = {**encode_occurrence(event), "observed_at": "2026-12-15T09:00:00"}
    with pytest.raises(ContractViolation):
        decode_occurrence(naive)
