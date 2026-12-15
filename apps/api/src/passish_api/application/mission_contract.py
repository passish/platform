"""Versioned BC06 mission documents, event envelopes and command arguments (v1).

Documents are plain JSON values. Decoding is strict: unknown or missing fields,
wrong types and naive times raise ``ContractViolation`` with a JSON pointer, and
every value object is rebuilt through its domain constructor. Encoding is canonical
(sorted sets, UTC times) so that ``encode(decode(document)) == document``.
"""

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import cast
from uuid import UUID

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
    MissionRejected,
    MissionScope,
    MissionState,
    Origin,
    PlanEdge,
    PlanTask,
    PolicyOrigin,
    Reason,
    ReasonCode,
    Reconciliation,
)

SCHEMA_VERSION = 1
CREATE = "create"
EVENT_COMMANDS = frozenset({CREATE, *Command})
MICROSECOND = timedelta(microseconds=1)
type Json = object
type Apply = Callable[[Mission, int, datetime], Change]


class ContractViolation(ValueError):
    """A document or argument does not satisfy the v1 contract."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{path or '/'}: {reason}")
        self.path = path or "/"
        self.reason = reason


class ActorKind(StrEnum):
    PRINCIPAL = "principal"
    SOURCE = "source"


@dataclass(frozen=True)
class MissionEventRecord:
    """Persisted history and outbox envelope for one accepted mission revision."""

    event_id: UUID
    ref: MissionRef
    revision: int
    command: str
    from_state: MissionState | None
    to_state: MissionState
    reason: Reason | None
    actor_kind: ActorKind
    actor_id: str
    correlation_id: str
    occurred_at: datetime

    @property
    def event_type(self) -> str:
        return f"mission.{self.command}"


@dataclass(frozen=True)
class MissionResult:
    """Outcome returned to a caller; ``event_id`` is None for an idempotent no-op."""

    mission: Mission
    event_id: UUID | None


# -- primitive readers --------------------------------------------------------------


def _object(value: Json, path: str, required: Sequence[str]) -> dict[str, Json]:
    if not isinstance(value, dict):
        raise ContractViolation(path, "must be an object")
    value = cast(dict[str, Json], value)
    for key in value:
        if key not in required:
            raise ContractViolation(f"{path}/{key}", "unknown field")
    for key in required:
        if key not in value:
            raise ContractViolation(f"{path}/{key}", "required")
    return value


def _str(value: Json, path: str) -> str:
    if not isinstance(value, str):
        raise ContractViolation(path, "must be a string")
    return value


def _int(value: Json, path: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ContractViolation(path, f"must be an integer >= {minimum}")
    return value


def _bool(value: Json, path: str) -> bool:
    if type(value) is not bool:
        raise ContractViolation(path, "must be a boolean")
    return value


def _list(value: Json, path: str) -> list[Json]:
    if not isinstance(value, list):
        raise ContractViolation(path, "must be an array")
    return cast(list[Json], value)


def _strings(value: Json, path: str) -> frozenset[str]:
    """Encoded sorted; any order decodes, so reordered sets share a fingerprint."""

    items = [_str(item, f"{path}/{i}") for i, item in enumerate(_list(value, path))]
    if len(set(items)) != len(items):
        raise ContractViolation(path, "must not repeat a value")
    return frozenset(items)


def _enum[E: StrEnum](kind: type[E], value: Json, path: str) -> E:
    try:
        return kind(_str(value, path))
    except ValueError:
        raise ContractViolation(path, "unknown value") from None


def _time(value: Json, path: str) -> datetime:
    text = _str(value, path)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ContractViolation(path, "must be an RFC 3339 time") from None
    if parsed.tzinfo is None:
        raise ContractViolation(path, "must include a UTC offset")
    return parsed


def _uuid(value: Json, path: str) -> UUID:
    text = _str(value, path)
    try:
        parsed = UUID(text)
    except ValueError:
        raise ContractViolation(path, "must be a UUID") from None
    if str(parsed) != text:
        raise ContractViolation(path, "must be a canonical UUID")
    return parsed


def _optional[T](value: Json, read: Callable[[Json, str], T], path: str) -> T | None:
    return None if value is None else read(value, path)


def _build[T](path: str, factory: Callable[..., T], *args: object) -> T:
    """Rebuild a value object; domain validation failures become contract violations."""

    try:
        return factory(*args)
    except MissionRejected as error:
        raise ContractViolation(path, error.detail) from None


def encode_time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


# -- value objects ----------------------------------------------------------------------

LIMIT_FIELDS = (
    "max_plan_revisions",
    "max_tasks_per_plan",
    "max_total_tasks",
    "max_depth",
    "max_attempts_per_task",
    "max_recoveries",
    "max_approval_renewals",
)


def encode_limits(limits: MissionLimits) -> dict[str, Json]:
    document: dict[str, Json] = {name: getattr(limits, name) for name in LIMIT_FIELDS}
    document["max_elapsed_us"] = limits.max_elapsed // MICROSECOND
    return document


def decode_limits(value: Json, path: str) -> MissionLimits:
    data = _object(value, path, (*LIMIT_FIELDS, "max_elapsed_us"))
    counts = {name: _int(data[name], f"{path}/{name}") for name in LIMIT_FIELDS}
    elapsed = timedelta(microseconds=_int(data["max_elapsed_us"], f"{path}/max_elapsed_us", 1))
    return _build(path, lambda: MissionLimits(**counts, max_elapsed=elapsed))


def encode_origin(origin: Origin) -> dict[str, Json]:
    match origin:
        case ExplicitOrigin():
            return {
                "kind": origin.kind.value,
                "principal_id": origin.principal_id,
                "request_key": origin.request_key,
                "payload_fingerprint": origin.payload_fingerprint,
            }
        case PolicyOrigin():
            return {
                "kind": origin.kind.value,
                "policy_id": origin.policy_id,
                "policy_revision": origin.policy_revision,
                "occurrence_id": origin.occurrence_id,
                "owner_id": origin.owner_id,
            }


def decode_origin(value: Json, path: str) -> Origin:
    if not isinstance(value, dict) or value.get("kind") not in ("explicit", "policy"):
        raise ContractViolation(f"{path}/kind", "must be explicit or policy")
    if value["kind"] == "explicit":
        fields = ("principal_id", "request_key", "payload_fingerprint")
        data = _object(value, path, ("kind", *fields))
        text = [_str(data[name], f"{path}/{name}") for name in fields]
        return _build(path, lambda: ExplicitOrigin(*text))
    data = _object(
        value, path, ("kind", "policy_id", "policy_revision", "occurrence_id", "owner_id")
    )
    policy_id = _str(data["policy_id"], f"{path}/policy_id")
    revision = _int(data["policy_revision"], f"{path}/policy_revision", 1)
    occurrence = _str(data["occurrence_id"], f"{path}/occurrence_id")
    owner = _str(data["owner_id"], f"{path}/owner_id")
    return _build(path, lambda: PolicyOrigin(policy_id, revision, occurrence, owner))


def encode_reason(reason: Reason | None) -> dict[str, Json] | None:
    return None if reason is None else {"code": reason.code.value, "detail": reason.detail}


def decode_reason(value: Json, path: str) -> Reason:
    data = _object(value, path, ("code", "detail"))
    code = _enum(ReasonCode, data["code"], f"{path}/code")
    detail = _str(data["detail"], f"{path}/detail")
    return _build(path, lambda: Reason(code, detail))


def encode_cleanup(cleanup: CleanupOutcome) -> dict[str, Json]:
    return {
        "status": cleanup.status.value,
        "confirmation_ref": cleanup.confirmation_ref,
        "owner_id": cleanup.owner_id,
        "retry_by": None if cleanup.retry_by is None else encode_time(cleanup.retry_by),
    }


def decode_cleanup(value: Json, path: str) -> CleanupOutcome:
    data = _object(value, path, ("status", "confirmation_ref", "owner_id", "retry_by"))
    status = _enum(CleanupStatus, data["status"], f"{path}/status")
    confirmation = _optional(data["confirmation_ref"], _str, f"{path}/confirmation_ref")
    owner = _optional(data["owner_id"], _str, f"{path}/owner_id")
    retry_by = _optional(data["retry_by"], _time, f"{path}/retry_by")
    return _build(path, lambda: CleanupOutcome(status, confirmation, owner, retry_by))


def encode_plan(plan: MissionPlan) -> dict[str, Json]:
    return {
        "revision": plan.revision,
        "parent_revision": plan.parent_revision,
        "reason": plan.reason,
        "tasks": [
            {"task_id": t.task_id, "max_attempts": t.max_attempts, "actions": sorted(t.actions)}
            for t in plan.tasks
        ],
        "edges": [
            {"before": e.before, "after": e.after, "kind": e.kind.value, "condition": e.condition}
            for e in plan.edges
        ],
        "reused_tasks": sorted(plan.reused_tasks),
    }


def decode_plan(value: Json, path: str) -> MissionPlan:
    data = _object(
        value, path, ("revision", "parent_revision", "reason", "tasks", "edges", "reused_tasks")
    )
    tasks = []
    for i, item in enumerate(_list(data["tasks"], f"{path}/tasks")):
        at = f"{path}/tasks/{i}"
        task = _object(item, at, ("task_id", "max_attempts", "actions"))
        task_id = _str(task["task_id"], f"{at}/task_id")
        attempts = _int(task["max_attempts"], f"{at}/max_attempts", 1)
        actions = _strings(task["actions"], f"{at}/actions")
        tasks.append(_build(at, PlanTask, task_id, attempts, actions))
    edges = []
    for i, item in enumerate(_list(data["edges"], f"{path}/edges")):
        at = f"{path}/edges/{i}"
        edge = _object(item, at, ("before", "after", "kind", "condition"))
        before, after = _str(edge["before"], f"{at}/before"), _str(edge["after"], f"{at}/after")
        kind = _enum(EdgeKind, edge["kind"], f"{at}/kind")
        condition = _optional(edge["condition"], _str, f"{at}/condition")
        edges.append(_build(at, PlanEdge, before, after, kind, condition))
    revision = _int(data["revision"], f"{path}/revision", 1)
    parent = _optional(data["parent_revision"], _int, f"{path}/parent_revision")
    reason = _str(data["reason"], f"{path}/reason")
    reused = _strings(data["reused_tasks"], f"{path}/reused_tasks")
    return _build(
        path, lambda: MissionPlan(revision, parent, reason, tuple(tasks), tuple(edges), reused)
    )


def encode_approval(approval: Approval) -> dict[str, Json]:
    return {
        "approver_id": approval.approver_id,
        "plan_revision": approval.plan_revision,
        "permitted_actions": sorted(approval.permitted_actions),
        "expires_at": encode_time(approval.expires_at),
    }


def decode_approval(value: Json, path: str, ref: MissionRef) -> Approval:
    """Approvals are persisted inside their mission, so the binding is implied."""

    fields = ("approver_id", "plan_revision", "permitted_actions", "expires_at")
    data = _object(value, path, fields)
    approver = _str(data["approver_id"], f"{path}/approver_id")
    revision = _int(data["plan_revision"], f"{path}/plan_revision", 1)
    actions = _strings(data["permitted_actions"], f"{path}/permitted_actions")
    expires = _time(data["expires_at"], f"{path}/expires_at")
    return _build(path, lambda: Approval(approver, ref, revision, actions, expires))


# -- mission state ----------------------------------------------------------------------

STATE_FIELDS = (
    "schema_version",
    "revision",
    "state",
    "objective",
    "work_fingerprint",
    "limits",
    "created_at",
    "origins",
    "plan_count",
    "approval",
    "authorized_plan",
    "approval_renewals",
    "blocked_from",
    "reason",
    "unknown_effect",
    "recoveries",
    "evidence",
    "cleanup",
    "repeats",
)
NEEDS_PLAN = frozenset(
    {
        MissionState.AWAITING_APPROVAL,
        MissionState.QUEUED,
        MissionState.RUNNING,
        MissionState.PAUSED,
        MissionState.RECOVERING,
        MissionState.EVALUATING,
        MissionState.COMPLETED,
    }
)


def encode_state(mission: Mission) -> dict[str, Json]:
    """Complete aggregate state except scope (storage key) and plans (own records)."""

    if mission.approval is not None and mission.approval.mission != mission.ref:
        raise ContractViolation("/approval", "approval is bound to another mission")
    if mission.repeats is not None and mission.repeats.scope != mission.ref.scope:
        raise ContractViolation("/repeats", "a repeat links within its own scope")
    return {
        "schema_version": SCHEMA_VERSION,
        "revision": mission.revision,
        "state": mission.state.value,
        "objective": mission.objective,
        "work_fingerprint": mission.work_fingerprint,
        "limits": encode_limits(mission.limits),
        "created_at": encode_time(mission.created_at),
        "origins": [encode_origin(origin) for origin in mission.origins],
        "plan_count": len(mission.plans),
        "approval": None if mission.approval is None else encode_approval(mission.approval),
        "authorized_plan": mission.authorized_plan,
        "approval_renewals": mission.approval_renewals,
        "blocked_from": None if mission.blocked_from is None else mission.blocked_from.value,
        "reason": encode_reason(mission.reason),
        "unknown_effect": mission.unknown_effect,
        "recoveries": mission.recoveries,
        "evidence": mission.evidence.value,
        "cleanup": encode_cleanup(mission.cleanup),
        "repeats": None if mission.repeats is None else mission.repeats.mission_id,
    }


EXECUTABLE = frozenset(
    {
        MissionState.QUEUED,
        MissionState.RUNNING,
        MissionState.PAUSED,
        MissionState.RECOVERING,
        MissionState.EVALUATING,
        MissionState.COMPLETED,
    }
)
UNKNOWN_EFFECT_STATES = frozenset(
    {MissionState.RECOVERING, MissionState.BLOCKED, MissionState.CANCELLING}
)
BLOCKED_PHASES = frozenset({MissionState.PLANNING, MissionState.RUNNING, MissionState.RECOVERING})
TERMINAL_STATES = frozenset({MissionState.COMPLETED, MissionState.FAILED, MissionState.CANCELLED})


def _check_lifecycle(
    data: Mapping[str, Json],
    status: MissionState,
    plans: tuple[MissionPlan, ...],
    limits: MissionLimits,
    authorized: int | None,
    approval: Approval | None,
    blocked_from: MissionState | None,
) -> None:
    """Reject snapshots that no sequence of domain commands can produce.

    Approval expiry is deliberately not checked: a historical read must still
    rehydrate a mission whose approval has since expired.
    """

    unknown = _bool(data["unknown_effect"], "/unknown_effect")
    evidence = _enum(EvidenceStatus, data["evidence"], "/evidence")
    recoveries = _int(data["recoveries"], "/recoveries")
    if len(plans) > limits.max_plan_revisions:
        raise ContractViolation("/plan_count", "exceeds the plan revision limit")
    if recoveries > limits.max_recoveries + 1:
        raise ContractViolation("/recoveries", "exceeds the recovery limit")
    if (status is MissionState.RECOVERING and not unknown) or (
        unknown and status not in UNKNOWN_EFFECT_STATES
    ):
        raise ContractViolation("/unknown_effect", f"{status} cannot have this effect state")
    if status in TERMINAL_STATES:
        expected = {MissionState.COMPLETED: {EvidenceStatus.COMPLETE}}.get(
            status, {EvidenceStatus.COMPLETE, EvidenceStatus.INCOMPLETE}
        )
        if evidence not in expected:
            raise ContractViolation("/evidence", f"{status} requires final evidence")
    elif evidence is not EvidenceStatus.PENDING:
        raise ContractViolation("/evidence", "only a terminal mission has final evidence")
    if status in EXECUTABLE and (not plans or authorized != plans[-1].revision):
        raise ContractViolation("/authorized_plan", f"{status} needs the current plan authorized")
    if status is MissionState.AWAITING_APPROVAL and authorized is not None:
        raise ContractViolation("/authorized_plan", "a plan awaiting approval is not authorized")
    if (
        approval is not None
        and plans
        and not plans[-1].required_actions <= approval.permitted_actions
    ):
        raise ContractViolation("/approval", "approval does not cover the plan's actions")
    if blocked_from is not None and blocked_from not in BLOCKED_PHASES:
        raise ContractViolation("/blocked_from", "a mission cannot be blocked from that phase")


def decode_mission(ref: MissionRef, state: Json, plans: Sequence[Json]) -> Mission:
    """Rehydrate and check cross-field consistency that only the commands establish."""

    data = _object(state, "", STATE_FIELDS)
    if data["schema_version"] != SCHEMA_VERSION:
        raise ContractViolation("/schema_version", f"must be {SCHEMA_VERSION}")
    decoded = tuple(decode_plan(plan, f"/plans/{i}") for i, plan in enumerate(plans))
    if _int(data["plan_count"], "/plan_count") != len(decoded):
        raise ContractViolation("/plan_count", "does not match the stored plan revisions")
    if [plan.revision for plan in decoded] != list(range(1, len(decoded) + 1)):
        raise ContractViolation("/plans", "plan revisions must be contiguous from 1")
    limits = decode_limits(data["limits"], "/limits")
    status = _enum(MissionState, data["state"], "/state")
    authorized = _optional(data["authorized_plan"], _int, "/authorized_plan")
    if authorized is not None and (not decoded or authorized != decoded[-1].revision):
        raise ContractViolation("/authorized_plan", "only the current plan can be authorized")
    approval = _optional(
        data["approval"], lambda value, path: decode_approval(value, path, ref), "/approval"
    )
    if approval is not None and approval.plan_revision != authorized:
        raise ContractViolation("/approval", "approval must authorize the current plan")
    blocked_from = _optional(
        data["blocked_from"], lambda value, path: _enum(MissionState, value, path), "/blocked_from"
    )
    if blocked_from is not None and status is not MissionState.BLOCKED:
        raise ContractViolation("/blocked_from", "only a blocked mission records its phase")
    if (status is MissionState.CREATED and decoded) or (status in NEEDS_PLAN and not decoded):
        raise ContractViolation("/plan_count", f"{status} has an inconsistent plan history")
    renewals = _int(data["approval_renewals"], "/approval_renewals")
    if renewals > limits.max_approval_renewals:
        raise ContractViolation("/approval_renewals", "exceeds the renewal limit")
    _check_lifecycle(data, status, decoded, limits, authorized, approval, blocked_from)
    origin_values = _list(data["origins"], "/origins")
    origins = tuple(decode_origin(item, f"/origins/{i}") for i, item in enumerate(origin_values))
    if not origins or len(set(origins)) != len(origins):
        raise ContractViolation("/origins", "must be non-empty and unique")
    repeats_id = _optional(data["repeats"], _str, "/repeats")
    repeats = None
    if repeats_id is not None:
        if repeats_id == ref.mission_id:
            raise ContractViolation("/repeats", "a mission cannot repeat itself")
        repeats = _build("/repeats", lambda: MissionRef(ref.scope, repeats_id))
    objective = _str(data["objective"], "/objective")
    work = _str(data["work_fingerprint"], "/work_fingerprint")
    created_at = _time(data["created_at"], "/created_at")
    # ``create`` validates identity, text and scope of a fresh aggregate.
    base = _build(
        "", lambda: Mission.create(ref, origins[0], objective, work, limits, created_at, repeats)
    )
    return Mission(
        ref=base.ref,
        origins=origins,
        objective=base.objective,
        work_fingerprint=base.work_fingerprint,
        limits=limits,
        created_at=created_at,
        state=status,
        revision=_int(data["revision"], "/revision", 1),
        plans=decoded,
        approval=approval,
        authorized_plan=authorized,
        approval_renewals=renewals,
        blocked_from=blocked_from,
        reason=_optional(data["reason"], decode_reason, "/reason"),
        unknown_effect=_bool(data["unknown_effect"], "/unknown_effect"),
        recoveries=_int(data["recoveries"], "/recoveries"),
        evidence=_enum(EvidenceStatus, data["evidence"], "/evidence"),
        cleanup=decode_cleanup(data["cleanup"], "/cleanup"),
        repeats=repeats,
    )


def encode_snapshot(mission: Mission) -> dict[str, Json]:
    """Self-contained mission value, used for replayed responses."""

    return {
        "schema_version": SCHEMA_VERSION,
        "organization_id": mission.ref.scope.organization_id,
        "product_id": mission.ref.scope.product_id,
        "mission_id": mission.ref.mission_id,
        "state": encode_state(mission),
        "plans": [encode_plan(plan) for plan in mission.plans],
    }


def decode_snapshot(value: Json, path: str = "") -> Mission:
    fields = ("schema_version", "organization_id", "product_id", "mission_id", "state", "plans")
    data = _object(value, path, fields)
    if data["schema_version"] != SCHEMA_VERSION:
        raise ContractViolation(f"{path}/schema_version", f"must be {SCHEMA_VERSION}")
    organization = _str(data["organization_id"], f"{path}/organization_id")
    product = _str(data["product_id"], f"{path}/product_id")
    mission_id = _str(data["mission_id"], f"{path}/mission_id")
    ref = _build(path, lambda: MissionRef(MissionScope(organization, product), mission_id))
    return decode_mission(ref, data["state"], _list(data["plans"], f"{path}/plans"))


def encode_result(result: MissionResult) -> dict[str, Json]:
    return {
        "schema_version": SCHEMA_VERSION,
        "mission": encode_snapshot(result.mission),
        "event_id": None if result.event_id is None else str(result.event_id),
    }


def decode_result(value: Json) -> MissionResult:
    data = _object(value, "", ("schema_version", "mission", "event_id"))
    if data["schema_version"] != SCHEMA_VERSION:
        raise ContractViolation("/schema_version", f"must be {SCHEMA_VERSION}")
    return MissionResult(
        decode_snapshot(data["mission"], "/mission"),
        _optional(data["event_id"], _uuid, "/event_id"),
    )


# -- event envelope ---------------------------------------------------------------------

EVENT_FIELDS = (
    "schema_version",
    "event_id",
    "event_type",
    "organization_id",
    "product_id",
    "mission_id",
    "revision",
    "command",
    "from_state",
    "to_state",
    "reason",
    "actor_kind",
    "actor_id",
    "correlation_id",
    "occurred_at",
)


def encode_event(event: MissionEventRecord) -> dict[str, Json]:
    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": str(event.event_id),
        "event_type": event.event_type,
        "organization_id": event.ref.scope.organization_id,
        "product_id": event.ref.scope.product_id,
        "mission_id": event.ref.mission_id,
        "revision": event.revision,
        "command": event.command,
        "from_state": None if event.from_state is None else event.from_state.value,
        "to_state": event.to_state.value,
        "reason": encode_reason(event.reason),
        "actor_kind": event.actor_kind.value,
        "actor_id": event.actor_id,
        "correlation_id": event.correlation_id,
        "occurred_at": encode_time(event.occurred_at),
    }


def decode_event(value: Json) -> MissionEventRecord:
    data = _object(value, "", EVENT_FIELDS)
    if data["schema_version"] != SCHEMA_VERSION:
        raise ContractViolation("/schema_version", f"must be {SCHEMA_VERSION}")
    command = _str(data["command"], "/command")
    if command not in EVENT_COMMANDS:
        raise ContractViolation("/command", "unknown value")
    if data["event_type"] != f"mission.{command}":
        raise ContractViolation("/event_type", "must be mission.<command>")
    organization = _str(data["organization_id"], "/organization_id")
    product = _str(data["product_id"], "/product_id")
    mission_id = _str(data["mission_id"], "/mission_id")
    from_state = _optional(
        data["from_state"], lambda value, path: _enum(MissionState, value, path), "/from_state"
    )
    if (from_state is None) != (command == CREATE):
        raise ContractViolation("/from_state", "only creation has no previous state")
    return MissionEventRecord(
        event_id=_uuid(data["event_id"], "/event_id"),
        ref=_build("", lambda: MissionRef(MissionScope(organization, product), mission_id)),
        revision=_int(data["revision"], "/revision", 1),
        command=command,
        from_state=from_state,
        to_state=_enum(MissionState, data["to_state"], "/to_state"),
        reason=_optional(data["reason"], decode_reason, "/reason"),
        actor_kind=_enum(ActorKind, data["actor_kind"], "/actor_kind"),
        actor_id=_str(data["actor_id"], "/actor_id"),
        correlation_id=_str(data["correlation_id"], "/correlation_id"),
        occurred_at=_time(data["occurred_at"], "/occurred_at"),
    )


# -- caller arguments -------------------------------------------------------------------


@dataclass(frozen=True)
class Draft:
    """Validated creation arguments and their canonical form."""

    canonical: dict[str, Json]
    objective: str
    work_fingerprint: str
    limits: MissionLimits
    repeats: UUID | None


def decode_draft(arguments: Json) -> Draft:
    path = "/arguments"
    data = _object(arguments, path, ("objective", "work_fingerprint", "limits", "repeats"))
    objective = _str(data["objective"], f"{path}/objective")
    work = _str(data["work_fingerprint"], f"{path}/work_fingerprint")
    limits = decode_limits(data["limits"], f"{path}/limits")
    repeats = _optional(data["repeats"], _uuid, f"{path}/repeats")
    canonical: dict[str, Json] = {
        "objective": objective,
        "work_fingerprint": work,
        "limits": encode_limits(limits),
        "repeats": None if repeats is None else str(repeats),
    }
    return Draft(canonical, objective, work, limits, repeats)


def _text_argument(data: Mapping[str, Json], name: str) -> str:
    return _str(data[name], f"/arguments/{name}")


def bind_command(
    command: Command,
    arguments: Json,
    ref: MissionRef,
    actor_id: str,
    preauthorized: frozenset[str],
) -> tuple[dict[str, Json], Apply]:
    """Decode a command's arguments into canonical JSON and a domain call.

    The canonical form feeds the request fingerprint, so equivalent inputs (for
    example reordered action sets) replay instead of conflicting. Approvals are
    bound to the calling principal and the addressed mission; callers cannot name
    another approver.
    """

    path = "/arguments"

    def fields(*names: str) -> dict[str, Json]:
        return _object(arguments, path, names)

    match command:
        case Command.BEGIN_PLANNING:
            fields()
            return {}, lambda m, r, _: m.begin_planning(r)
        case Command.SUBMIT_PLAN:
            plan = decode_plan(fields("plan")["plan"], f"{path}/plan")
            return {"plan": encode_plan(plan)}, lambda m, r, _: m.submit_plan(
                r, plan, preauthorized
            )
        case Command.APPROVE:
            data = fields("plan_revision", "permitted_actions", "expires_at")
            data = {**data, "approver_id": actor_id}
            approval = decode_approval(data, path, ref)
            canonical = encode_approval(approval)
            del canonical["approver_id"]
            return canonical, lambda m, r, now: m.approve(r, approval, now)
        case Command.DENY:
            detail = _text_argument(fields("detail"), "detail")
            return {"detail": detail}, lambda m, r, _: m.deny(r, detail)
        case Command.REPLAN | Command.BLOCK | Command.CANCEL:
            reason = decode_reason(fields("reason")["reason"], f"{path}/reason")
            canonical = {"reason": encode_reason(reason)}
            if command is Command.REPLAN:
                return canonical, lambda m, r, _: m.replan(r, reason)
            if command is Command.BLOCK:
                return canonical, lambda m, r, _: m.block(r, reason)
            return canonical, lambda m, r, _: m.cancel(r, reason)
        case Command.START | Command.RESUME | Command.REQUEST_APPROVAL:
            fields()
            if command is Command.START:
                return {}, lambda m, r, now: m.start(r, now)
            if command is Command.RESUME:
                return {}, lambda m, r, now: m.resume(r, now)
            return {}, lambda m, r, now: m.request_approval(r, now)
        case Command.PAUSE | Command.BEGIN_EVALUATION:
            fields()
            if command is Command.PAUSE:
                return {}, lambda m, r, _: m.pause(r)
            return {}, lambda m, r, _: m.begin_evaluation(r)
        case Command.INTERRUPT:
            detail = _text_argument(fields("detail"), "detail")
            return {"detail": detail}, lambda m, r, _: m.interrupt(r, detail)
        case Command.RECONCILE:
            result = _enum(Reconciliation, fields("result")["result"], f"{path}/result")
            return {"result": result.value}, lambda m, r, now: m.reconcile(r, result, now)
        case Command.COMPLETE | Command.FINISH_CANCELLATION:
            evidence = _enum(EvidenceStatus, fields("evidence")["evidence"], f"{path}/evidence")
            canonical = {"evidence": evidence.value}
            if command is Command.COMPLETE:
                return canonical, lambda m, r, _: m.complete(r, evidence)
            return canonical, lambda m, r, _: m.finish_cancellation(r, evidence)
        case Command.FAIL:
            data = fields("reason", "evidence")
            reason = decode_reason(data["reason"], f"{path}/reason")
            evidence = _enum(EvidenceStatus, data["evidence"], f"{path}/evidence")
            canonical = {"reason": encode_reason(reason), "evidence": evidence.value}
            return canonical, lambda m, r, _: m.fail(r, reason, evidence)
        case Command.RECORD_CLEANUP:
            outcome = decode_cleanup(fields("outcome")["outcome"], f"{path}/outcome")
            return {"outcome": encode_cleanup(outcome)}, lambda m, r, _: m.record_cleanup(
                r, outcome
            )
        case Command.COALESCE:
            data = fields("origin", "work_fingerprint")
            origin = decode_origin(data["origin"], f"{path}/origin")
            if isinstance(origin, ExplicitOrigin) and origin.principal_id != actor_id:
                raise ContractViolation(f"{path}/origin/principal_id", "must be the caller")
            work = _text_argument(data, "work_fingerprint")
            canonical = {"origin": encode_origin(origin), "work_fingerprint": work}
            return canonical, lambda m, r, _: m.coalesce(r, origin, work)


def fingerprint(document: Json) -> str:
    """SHA-256 of canonical JSON: sorted keys, no insignificant whitespace."""

    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()
