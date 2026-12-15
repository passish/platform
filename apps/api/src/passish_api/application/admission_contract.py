"""Versioned admission documents (v1): work specs, policies, occurrences and records.

Decoding is strict, like the mission contract: unknown or missing fields, wrong JSON
types and naive times are rejected and values are rebuilt through domain
constructors. Encoding is canonical, so equal inputs have equal fingerprints. Admission
requests never carry a work fingerprint or a grant; the service derives both.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import cast
from uuid import UUID

from passish_api.application.mission_contract import (
    ContractViolation,
    Json,
    _bool,
    _enum,
    _int,
    _object,
    _optional,
    _str,
    _strings,
    _time,
    _uuid,
    decode_limits,
    decode_snapshot,
    encode_limits,
    encode_snapshot,
    encode_time,
    fingerprint,
)
from passish_api.domain.admission import (
    AdmissionRejected,
    Occurrence,
    Policy,
    PolicyMode,
    PolicyStatus,
    PolicyTerms,
    TriggerKind,
    WorkSpec,
)
from passish_api.domain.assignment import (
    Assignment,
    AssignmentStatus,
    Delivery,
    Outcome,
    PriorityClass,
    WorkKind,
)
from passish_api.domain.mission import Mission, MissionRejected
from passish_api.domain.resources import (
    Purpose,
    Reservation,
    ReservationStatus,
    ResourceKind,
    ResourceRejected,
    Resources,
)

SCHEMA_VERSION = 1
SECOND = timedelta(seconds=1)


def _make[T](path: str, factory: Callable[[], T]) -> T:
    try:
        return factory()
    except (AdmissionRejected, ResourceRejected, MissionRejected) as error:
        raise ContractViolation(path, error.detail) from None
    except ValueError as error:
        raise ContractViolation(path, str(error)) from None


def _seconds(value: Json, path: str, minimum: int = 0) -> timedelta:
    return timedelta(seconds=_int(value, path, minimum))


def encode_resources(value: Resources) -> dict[str, Json]:
    return {kind.value: amount for kind, amount in value.amounts}


def decode_resources(value: Json, path: str) -> Resources:
    if not isinstance(value, dict):
        raise ContractViolation(path, "must be an object")
    data = cast(dict[str, Json], value)
    amounts: dict[ResourceKind, int] = {}
    for name, amount in data.items():
        kind = _enum(ResourceKind, name, f"{path}/{name}")
        amounts[kind] = _int(amount, f"{path}/{name}")
    return _make(path, lambda: Resources.of(amounts))


WORK_FIELDS = (
    "objective",
    "target_revision",
    "environment_id",
    "execution_profile",
    "evidence",
    "actions",
    "capabilities",
    "kind",
    "priority",
    "estimate",
    "mission_budget",
    "limits",
)


def encode_work(work: WorkSpec) -> dict[str, Json]:
    return {
        "objective": work.objective,
        "target_revision": work.target_revision,
        "environment_id": work.environment_id,
        "execution_profile": work.execution_profile,
        "evidence": sorted(work.evidence),
        "actions": sorted(work.actions),
        "capabilities": sorted(work.capabilities),
        "kind": work.kind.value,
        "priority": work.priority.value,
        "estimate": encode_resources(work.estimate),
        "mission_budget": encode_resources(work.mission_budget),
        "limits": encode_limits(work.limits),
    }


def decode_work(value: Json, path: str) -> WorkSpec:
    data = _object(value, path, WORK_FIELDS)
    environment = str(_uuid(data["environment_id"], f"{path}/environment_id"))
    texts = {
        name: _str(data[name], f"{path}/{name}")
        for name in ("objective", "target_revision", "execution_profile")
    }
    sets = {
        name: _strings(data[name], f"{path}/{name}")
        for name in ("evidence", "actions", "capabilities")
    }
    kind = _enum(WorkKind, data["kind"], f"{path}/kind")
    priority = _enum(PriorityClass, data["priority"], f"{path}/priority")
    estimate = decode_resources(data["estimate"], f"{path}/estimate")
    budget = decode_resources(data["mission_budget"], f"{path}/mission_budget")
    limits = decode_limits(data["limits"], f"{path}/limits")
    return _make(
        path,
        lambda: WorkSpec(
            texts["objective"],
            texts["target_revision"],
            environment,
            texts["execution_profile"],
            sets["evidence"],
            sets["actions"],
            sets["capabilities"],
            kind,
            priority,
            estimate,
            budget,
            limits,
        ),
    )


@dataclass(frozen=True)
class ExplicitRequest:
    work: WorkSpec
    fresh: bool
    canonical: dict[str, Json]


def decode_explicit_request(arguments: Json) -> ExplicitRequest:
    """``fresh`` asks for a new mission even if equivalent work is pending."""

    data = _object(arguments, "/arguments", ("work", "fresh"))
    work = decode_work(data["work"], "/arguments/work")
    fresh = _bool(data["fresh"], "/arguments/fresh")
    return ExplicitRequest(work, fresh, {"work": encode_work(work), "fresh": fresh})


def work_fingerprint(
    organization_id: UUID, product_id: UUID, work: WorkSpec, granted: frozenset[str]
) -> str:
    """Server-derived identity of equivalent work: scope, authority, inputs and evidence."""

    return fingerprint(
        {
            "organization_id": str(organization_id),
            "product_id": str(product_id),
            "work": encode_work(work),
            "granted_actions": sorted(granted),
        }
    )


# -- policies -------------------------------------------------------------------------------

TERMS_FIELDS = (
    "mode",
    "triggers",
    "work",
    "cooldown_s",
    "concurrency_cap",
    "spend_window_s",
    "spend_cap",
    "expires_at",
    "interval_s",
)


def encode_terms(terms: PolicyTerms) -> dict[str, Json]:
    return {
        "mode": terms.mode.value,
        "triggers": sorted(t.value for t in terms.triggers),
        "work": encode_work(terms.work),
        "cooldown_s": terms.cooldown // SECOND,
        "concurrency_cap": terms.concurrency_cap,
        "spend_window_s": terms.spend_window // SECOND,
        "spend_cap": encode_resources(terms.spend_cap),
        "expires_at": encode_time(terms.expires_at),
        "interval_s": None if terms.interval is None else terms.interval // SECOND,
    }


def decode_terms(value: Json, path: str) -> PolicyTerms:
    data = _object(value, path, TERMS_FIELDS)
    mode = _enum(PolicyMode, data["mode"], f"{path}/mode")
    triggers = frozenset(
        _enum(TriggerKind, t, f"{path}/triggers")
        for t in _strings(data["triggers"], f"{path}/triggers")
    )
    work = decode_work(data["work"], f"{path}/work")
    cooldown = _seconds(data["cooldown_s"], f"{path}/cooldown_s")
    cap = _int(data["concurrency_cap"], f"{path}/concurrency_cap", 1)
    window = _seconds(data["spend_window_s"], f"{path}/spend_window_s", 1)
    spend = decode_resources(data["spend_cap"], f"{path}/spend_cap")
    expires = _time(data["expires_at"], f"{path}/expires_at")
    interval = _optional(data["interval_s"], lambda v, p: _seconds(v, p, 1), f"{path}/interval_s")
    return _make(
        path,
        lambda: PolicyTerms(mode, triggers, work, cooldown, cap, window, spend, expires, interval),
    )


POLICY_FIELDS = (
    "schema_version",
    "policy_id",
    "owner_id",
    "revision",
    "status",
    "terms",
    "next_evaluation_at",
    "last_admitted_at",
    "version",
)


def encode_policy(policy: Policy) -> dict[str, Json]:
    return {
        "schema_version": SCHEMA_VERSION,
        "policy_id": policy.policy_id,
        "owner_id": policy.owner_id,
        "revision": policy.revision,
        "status": policy.status.value,
        "terms": encode_terms(policy.terms),
        "next_evaluation_at": _encode_optional_time(policy.next_evaluation_at),
        "last_admitted_at": _encode_optional_time(policy.last_admitted_at),
        "version": policy.version,
    }


def decode_policy(value: Json) -> Policy:
    data = _object(value, "", POLICY_FIELDS)
    _version(data)
    return _make(
        "",
        lambda: Policy(
            _str(data["policy_id"], "/policy_id"),
            _str(data["owner_id"], "/owner_id"),
            decode_terms(data["terms"], "/terms"),
            _int(data["revision"], "/revision", 1),
            _enum(PolicyStatus, data["status"], "/status"),
            _optional(data["next_evaluation_at"], _time, "/next_evaluation_at"),
            _optional(data["last_admitted_at"], _time, "/last_admitted_at"),
            _int(data["version"], "/version", 1),
        ),
    )


def decode_occurrence(value: Json) -> Occurrence:
    fields = (
        "policy_id",
        "policy_revision",
        "occurrence_id",
        "trigger",
        "observed_at",
        "scheduled_for",
        "caused_by_policy",
    )
    data = _object(value, "/occurrence", fields)
    return _make(
        "/occurrence",
        lambda: Occurrence(
            _str(data["policy_id"], "/occurrence/policy_id"),
            _int(data["policy_revision"], "/occurrence/policy_revision", 1),
            _str(data["occurrence_id"], "/occurrence/occurrence_id"),
            _enum(TriggerKind, data["trigger"], "/occurrence/trigger"),
            _time(data["observed_at"], "/occurrence/observed_at"),
            _optional(data["scheduled_for"], _time, "/occurrence/scheduled_for"),
            _optional(data["caused_by_policy"], _str, "/occurrence/caused_by_policy"),
        ),
    )


def encode_occurrence(occurrence: Occurrence) -> dict[str, Json]:
    return {
        "policy_id": occurrence.policy_id,
        "policy_revision": occurrence.policy_revision,
        "occurrence_id": occurrence.occurrence_id,
        "trigger": occurrence.trigger.value,
        "observed_at": encode_time(occurrence.observed_at),
        "scheduled_for": _encode_optional_time(occurrence.scheduled_for),
        "caused_by_policy": occurrence.caused_by_policy,
    }


def _encode_optional_time(value: datetime | None) -> str | None:
    return None if value is None else encode_time(value)


def _version(data: dict[str, Json]) -> None:
    if data["schema_version"] != SCHEMA_VERSION:
        raise ContractViolation("/schema_version", f"must be {SCHEMA_VERSION}")


# -- assignments and reservations -------------------------------------------------------------

ASSIGNMENT_FIELDS = (
    "schema_version",
    "assignment_id",
    "mission_id",
    "plan_revision",
    "task_id",
    "operation_key",
    "kind",
    "priority",
    "capabilities",
    "environment_id",
    "estimate",
    "max_attempts",
    "deadline",
    "enqueued_at",
    "generation",
    "status",
    "delivery",
    "worker_id",
    "lease_expires_at",
    "attempts",
    "stop_requested",
    "reason",
    "expected_fingerprint",
    "outcome",
)


def encode_assignment(assignment: Assignment) -> dict[str, Json]:
    return {
        "schema_version": SCHEMA_VERSION,
        "assignment_id": assignment.assignment_id,
        "mission_id": assignment.mission_id,
        "plan_revision": assignment.plan_revision,
        "task_id": assignment.task_id,
        "operation_key": assignment.operation_key,
        "kind": assignment.kind.value,
        "priority": assignment.priority.value,
        "capabilities": sorted(assignment.capabilities),
        "environment_id": assignment.environment_id,
        "estimate": encode_resources(assignment.estimate),
        "max_attempts": assignment.max_attempts,
        "deadline": encode_time(assignment.deadline),
        "enqueued_at": encode_time(assignment.enqueued_at),
        "generation": assignment.generation,
        "status": assignment.status.value,
        "delivery": assignment.delivery.value,
        "worker_id": assignment.worker_id,
        "lease_expires_at": _encode_optional_time(assignment.lease_expires_at),
        "attempts": assignment.attempts,
        "stop_requested": assignment.stop_requested,
        "reason": assignment.reason,
        "expected_fingerprint": assignment.expected_fingerprint,
        "outcome": None if assignment.outcome is None else assignment.outcome.value,
    }


def decode_assignment(value: Json) -> Assignment:
    data = _object(value, "", ASSIGNMENT_FIELDS)
    _version(data)
    assignment = _make(
        "",
        lambda: Assignment(
            assignment_id=_str(data["assignment_id"], "/assignment_id"),
            mission_id=_str(data["mission_id"], "/mission_id"),
            plan_revision=_int(data["plan_revision"], "/plan_revision", 1),
            task_id=_str(data["task_id"], "/task_id"),
            kind=_enum(WorkKind, data["kind"], "/kind"),
            priority=_enum(PriorityClass, data["priority"], "/priority"),
            capabilities=_strings(data["capabilities"], "/capabilities"),
            environment_id=_str(data["environment_id"], "/environment_id"),
            estimate=decode_resources(data["estimate"], "/estimate"),
            max_attempts=_int(data["max_attempts"], "/max_attempts", 1),
            deadline=_time(data["deadline"], "/deadline"),
            enqueued_at=_time(data["enqueued_at"], "/enqueued_at"),
            generation=_int(data["generation"], "/generation"),
            status=_enum(AssignmentStatus, data["status"], "/status"),
            delivery=_enum(Delivery, data["delivery"], "/delivery"),
            worker_id=_optional(data["worker_id"], _str, "/worker_id"),
            lease_expires_at=_optional(data["lease_expires_at"], _time, "/lease_expires_at"),
            attempts=_int(data["attempts"], "/attempts"),
            stop_requested=_bool(data["stop_requested"], "/stop_requested"),
            reason=_optional(data["reason"], _str, "/reason"),
            expected_fingerprint=_optional(
                data["expected_fingerprint"], _str, "/expected_fingerprint"
            ),
            outcome=_optional(data["outcome"], lambda v, p: _enum(Outcome, v, p), "/outcome"),
        ),
    )
    if data["operation_key"] != assignment.operation_key:
        raise ContractViolation("/operation_key", "must match mission, plan and task")
    return assignment


RESERVATION_FIELDS = ("schema_version", "held", "purpose", "expires_at", "used", "status")


def encode_reservation(reservation: Reservation) -> dict[str, Json]:
    return {
        "schema_version": SCHEMA_VERSION,
        "held": encode_resources(reservation.held),
        "purpose": reservation.purpose.value,
        "expires_at": encode_time(reservation.expires_at),
        "used": encode_resources(reservation.used),
        "status": reservation.status.value,
    }


def decode_reservation(value: Json) -> Reservation:
    data = _object(value, "", RESERVATION_FIELDS)
    _version(data)
    return _make(
        "",
        lambda: Reservation(
            decode_resources(data["held"], "/held"),
            _enum(Purpose, data["purpose"], "/purpose"),
            _time(data["expires_at"], "/expires_at"),
            decode_resources(data["used"], "/used"),
            _enum(ReservationStatus, data["status"], "/status"),
        ),
    )


# -- admission outcomes ----------------------------------------------------------------------


class AdmissionOutcome(StrEnum):
    CREATED = "created"
    COALESCED = "coalesced"
    PROPOSED = "proposed"
    DEFERRED = "deferred"
    SUPPRESSED = "suppressed"
    REJECTED = "rejected"


@dataclass(frozen=True)
class AdmissionResult:
    """Recorded decision; replayed verbatim for a repeated request or occurrence."""

    outcome: AdmissionOutcome
    reason: str | None
    work_fingerprint: str
    mission: Mission | None
    event_id: UUID | None


def encode_admission(result: AdmissionResult) -> dict[str, Json]:
    return {
        "schema_version": SCHEMA_VERSION,
        "outcome": result.outcome.value,
        "reason": result.reason,
        "work_fingerprint": result.work_fingerprint,
        "mission": None if result.mission is None else encode_snapshot(result.mission),
        "event_id": None if result.event_id is None else str(result.event_id),
    }


def decode_admission(value: Json) -> AdmissionResult:
    fields = ("schema_version", "outcome", "reason", "work_fingerprint", "mission", "event_id")
    data = _object(value, "", fields)
    _version(data)
    return AdmissionResult(
        _enum(AdmissionOutcome, data["outcome"], "/outcome"),
        _optional(data["reason"], _str, "/reason"),
        _str(data["work_fingerprint"], "/work_fingerprint"),
        _optional(data["mission"], decode_snapshot, "/mission"),
        _optional(data["event_id"], _uuid, "/event_id"),
    )
