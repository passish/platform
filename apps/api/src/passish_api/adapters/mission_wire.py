"""One validated mission command, view and error mapping shared by REST and MCP (#47).

Both transports call ``MissionTransport.call`` with the authenticated principal and
the same flat arguments, so they reach the same application use case and produce
the same body. Only principal operations are offered: worker claims, heartbeats,
callbacks, plan submission and runtime events have no transport here.
"""

import json
from collections.abc import Callable
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from passish_api.adapters.registry_wire import validation_error
from passish_api.application.admission import AdmissionPreview, ReservationRecord, Worker
from passish_api.application.admission_contract import (
    encode_admission,
    encode_assignment,
    encode_policy,
    encode_resources,
    encode_work,
)
from passish_api.application.mission import InvalidArgument
from passish_api.application.mission_api import (
    ActivityEntry,
    MissionApi,
    MissionView,
    Page,
    PrincipalCommand,
    ProductStatus,
    QueueItem,
    RoundView,
)
from passish_api.application.mission_contract import (
    SCHEMA_VERSION,
    Json,
    encode_event,
    encode_reason,
    encode_result,
    encode_snapshot,
    encode_time,
)
from passish_api.application.registration_contract import ContractError
from passish_api.application.registry import Principal
from passish_api.domain.admission import AdmissionRejected, AdmissionRejection, PolicyStatus
from passish_api.domain.assignment import AssignmentRejected
from passish_api.domain.mission import Mission, MissionRejected, MissionState, RejectionCode
from passish_api.domain.registry import ErrorCode, InvalidReason
from passish_api.domain.resources import BudgetAccount, ResourceRejected


class MissionOperation(StrEnum):
    PREVIEW = "preview_mission"
    CREATE = "create_mission"
    GET = "get_mission"
    LIST = "list_missions"
    QUEUE = "list_mission_queue"
    HISTORY = "list_mission_history"
    ACTIVITY = "list_mission_activity"
    PAUSE = "pause_mission"
    RESUME = "resume_mission"
    CANCEL = "cancel_mission"
    APPROVE = "approve_mission"
    DENY = "deny_mission"
    RECONCILE = "reconcile_mission"
    LIST_POLICIES = "list_policies"
    GET_POLICY = "get_policy"
    PUT_POLICY = "put_policy"
    SET_POLICY_STATUS = "set_policy_status"
    STATUS = "get_product_status"


READ_ONLY = frozenset(
    {
        MissionOperation.PREVIEW,
        MissionOperation.GET,
        MissionOperation.LIST,
        MissionOperation.QUEUE,
        MissionOperation.HISTORY,
        MissionOperation.ACTIVITY,
        MissionOperation.LIST_POLICIES,
        MissionOperation.GET_POLICY,
        MissionOperation.STATUS,
    }
)
DESTRUCTIVE = frozenset(
    {MissionOperation.CANCEL, MissionOperation.DENY, MissionOperation.SET_POLICY_STATUS}
)
COMMANDS = {
    MissionOperation.PAUSE: PrincipalCommand.PAUSE,
    MissionOperation.RESUME: PrincipalCommand.RESUME,
    MissionOperation.CANCEL: PrincipalCommand.CANCEL,
    MissionOperation.APPROVE: PrincipalCommand.APPROVE,
    MissionOperation.DENY: PrincipalCommand.DENY,
}


class PolicyControl(StrEnum):
    """Owner controls; ``suspended`` pauses a policy and leaves its missions alone."""

    ENABLED = PolicyStatus.ENABLED.value
    SUSPENDED = PolicyStatus.SUSPENDED.value
    REVOKED = PolicyStatus.REVOKED.value


# -- inputs ------------------------------------------------------------------------------

RequestKeyText = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"\S")]
Detail = Annotated[str, StringConstraints(max_length=200)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ProductScope(Input):
    organization_id: UUID
    product_id: UUID


class MissionIdentity(ProductScope):
    mission_id: UUID


class PageInput(Input):
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=200)


class AdmitInput(ProductScope):
    request_key: RequestKeyText
    work: dict[str, Any] = Field(description="Bounded work specification (docs: work)")
    fresh: bool = False


class MissionPage(ProductScope, PageInput):
    state: list[MissionState] = Field(default_factory=list, max_length=13)


class QueuePage(ProductScope, PageInput):
    pass


class HistoryPage(MissionIdentity):
    after_revision: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)


class ActivityPage(MissionIdentity):
    after: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)


class CommandInput(MissionIdentity):
    request_key: RequestKeyText
    expected_revision: int = Field(ge=1)


class ReasonedCommand(CommandInput):
    detail: Detail = ""


class ApproveInput(CommandInput):
    plan_revision: int = Field(ge=1)
    permitted_actions: list[Annotated[str, StringConstraints(min_length=1, max_length=200)]] = (
        Field(max_length=64)
    )
    expires_at: str = Field(max_length=64, description="RFC 3339 time with offset")


class PolicyIdentity(ProductScope):
    policy_id: Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"\S")]


class PutPolicyInput(PolicyIdentity):
    request_key: RequestKeyText
    terms: dict[str, Any] = Field(description="Policy terms (docs: policy terms)")
    expected_version: int | None = Field(
        default=None, ge=1, description="Control version read; omit only to create"
    )


class PolicyStatusInput(PolicyIdentity):
    request_key: RequestKeyText
    status: PolicyControl
    expected_version: int = Field(ge=1, description="Control version read")


INPUTS: dict[MissionOperation, type[Input]] = {
    MissionOperation.PREVIEW: AdmitInput,
    MissionOperation.CREATE: AdmitInput,
    MissionOperation.GET: MissionIdentity,
    MissionOperation.LIST: MissionPage,
    MissionOperation.QUEUE: QueuePage,
    MissionOperation.HISTORY: HistoryPage,
    MissionOperation.ACTIVITY: ActivityPage,
    MissionOperation.PAUSE: CommandInput,
    MissionOperation.RESUME: CommandInput,
    MissionOperation.CANCEL: ReasonedCommand,
    MissionOperation.APPROVE: ApproveInput,
    MissionOperation.DENY: ReasonedCommand,
    MissionOperation.RECONCILE: CommandInput,
    MissionOperation.LIST_POLICIES: ProductScope,
    MissionOperation.GET_POLICY: PolicyIdentity,
    MissionOperation.PUT_POLICY: PutPolicyInput,
    MissionOperation.SET_POLICY_STATUS: PolicyStatusInput,
    MissionOperation.STATUS: ProductScope,
}


# -- errors ------------------------------------------------------------------------------


class ErrorKind(StrEnum):
    """Stable top-level error codes; ``details.reason`` carries the specific cause."""

    UNAUTHENTICATED = "unauthenticated"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    INVALID_INPUT = "invalid_input"
    STALE_REVISION = "stale_revision"
    REQUEST_CONFLICT = "request_conflict"
    REJECTED = "rejected"
    UNAVAILABLE = "unavailable"


STATUS = {
    ErrorKind.UNAUTHENTICATED: 401,
    ErrorKind.FORBIDDEN: 403,
    ErrorKind.NOT_FOUND: 404,
    ErrorKind.INVALID_INPUT: 422,
    ErrorKind.STALE_REVISION: 409,
    ErrorKind.REQUEST_CONFLICT: 409,
    ErrorKind.REJECTED: 409,
    ErrorKind.UNAVAILABLE: 503,
}
MESSAGES = {
    ErrorKind.UNAUTHENTICATED: "Authentication required",
    ErrorKind.FORBIDDEN: "Permission denied",
    ErrorKind.NOT_FOUND: "Resource not found",
    ErrorKind.INVALID_INPUT: "Input validation failed",
    ErrorKind.STALE_REVISION: "Revision changed; reload before retrying",
    ErrorKind.REQUEST_CONFLICT: "Request key reused with different input",
    ErrorKind.REJECTED: "Command rejected in the current state",
    ErrorKind.UNAVAILABLE: "Service unavailable",
}


class WireError(Exception):
    def __init__(self, kind: ErrorKind, details: dict[str, Json]) -> None:
        super().__init__(kind.value)
        self.kind = kind
        self.details = details


def _field_reason(text: str) -> InvalidReason:
    if text == "required":
        return InvalidReason.REQUIRED
    if text in ("unknown field", "unknown_field"):
        return InvalidReason.UNKNOWN_FIELD
    if "out_of_range" in text or ">=" in text or "exceeds" in text:
        return InvalidReason.OUT_OF_RANGE
    return InvalidReason.INVALID_FORMAT


def _wire_path(path: str) -> str:
    """Application arguments are flattened into the transport's top-level fields."""

    return path.removeprefix("/arguments") or "/"


def _rejection(code: StrEnum, detail: str) -> WireError:
    if code.value == RejectionCode.STALE_REVISION.value:
        kind = ErrorKind.STALE_REVISION
    elif code.value == RejectionCode.REQUEST_CONFLICT.value:
        kind = ErrorKind.REQUEST_CONFLICT
    elif code.value == RejectionCode.INVALID_INPUT.value:
        return WireError(ErrorKind.INVALID_INPUT, {"fields": [], "detail": detail})
    else:
        kind = ErrorKind.REJECTED
    return WireError(kind, {"reason": code.value, "detail": detail})


def translate(error: Exception) -> WireError | None:
    """Map application and domain failures to the stable wire vocabulary."""

    match error:
        case WireError():
            return error
        case ContractError():
            if error.code is ErrorCode.DUPLICATE_KEY:
                return WireError(ErrorKind.REJECTED, {"reason": error.code.value})
            return WireError(ErrorKind(error.code.value), dict(error.details))
        case InvalidArgument():
            field = {
                "path": _wire_path(error.path),
                "reason": _field_reason(error.reason).value,
                "detail": error.reason,
            }
            return WireError(ErrorKind.INVALID_INPUT, {"fields": [field]})
        case MissionRejected():
            return _rejection(error.code, error.detail)
        case AdmissionRejected():
            if error.code is AdmissionRejection.INVALID_INPUT:
                return WireError(ErrorKind.INVALID_INPUT, {"fields": [], "detail": error.detail})
            return _rejection(error.code, error.detail)
        case AssignmentRejected() | ResourceRejected():
            return _rejection(error.code, error.detail)
    return None


def error_body(error: WireError, request_id: str) -> dict[str, Json]:
    return {
        "error": {
            "code": error.kind.value,
            "message": MESSAGES[error.kind],
            "details": error.details,
            "request_id": request_id,
        }
    }


def validate(operation: MissionOperation, arguments: dict[str, Any]) -> Input:
    try:
        return INPUTS[operation].model_validate_json(json.dumps(arguments))
    except ValidationError as error:
        fields = validation_error(error).details["fields"]
        raise WireError(ErrorKind.INVALID_INPUT, {"fields": fields}) from None


# -- outputs -----------------------------------------------------------------------------


def encode_account(account: BudgetAccount | None) -> dict[str, Json] | None:
    if account is None:
        return None
    return {
        "capacity": encode_resources(account.capacity),
        "cleanup_reserve": encode_resources(account.cleanup_reserve),
        "reserved": encode_resources(account.reserved),
        "consumed": encode_resources(account.consumed),
        "overrun": encode_resources(account.overrun),
    }


def encode_hold(record: ReservationRecord) -> dict[str, Json]:
    held = record.reservation
    return {
        "reservation_id": record.reservation_id,
        "assignment_id": record.assignment_id,
        "purpose": held.purpose.value,
        "held": encode_resources(held.held),
        "used": encode_resources(held.used),
        "expires_at": encode_time(held.expires_at),
        "status": held.status.value,
    }


def encode_round(item: RoundView) -> dict[str, Json]:
    return {
        "round_id": item.round_id,
        "assignment_id": item.assignment_id,
        "generation": item.generation,
        "operation_key": item.operation_key,
        "reconciler": item.reconciler,
        "started_at": encode_time(item.started_at),
        "finished_at": None if item.finished_at is None else encode_time(item.finished_at),
        "result": item.result,
        "fenced_through": item.fenced_through,
        "proof": item.proof,
        "decision": item.decision,
        "detail": item.detail,
    }


def encode_view(view: MissionView) -> dict[str, Json]:
    """Snapshot plus the plan as a keyboard-friendly task list and recovery evidence."""

    mission = view.mission
    plan = mission.plan
    current = {
        a.task_id: a
        for a in view.assignments
        if plan is not None and a.plan_revision == plan.revision
    }
    tasks: list[Json] = []
    if plan is not None:
        for task in plan.tasks:
            work = current.get(task.task_id)
            tasks.append(
                {
                    "task_id": task.task_id,
                    "max_attempts": task.max_attempts,
                    "actions": sorted(task.actions),
                    "after": sorted(e.before for e in plan.edges if e.after == task.task_id),
                    "assignment_id": None if work is None else work.assignment_id,
                    "status": None if work is None else work.status.value,
                    "delivery": None if work is None else work.delivery.value,
                    "generation": None if work is None else work.generation,
                    "attempts": None if work is None else work.attempts,
                }
            )
    admission = view.admission
    return {
        "schema_version": SCHEMA_VERSION,
        "mission": encode_snapshot(mission),
        "admission": None
        if admission is None
        else {
            "work": encode_work(admission.work),
            "work_fingerprint": admission.work_fingerprint,
            "policy_id": admission.policy_id,
            "policy_revision": admission.policy_revision,
            "admitted_at": encode_time(admission.admitted_at),
        },
        "tasks": tasks,
        "assignments": [encode_assignment(a) for a in view.assignments],
        "holds": [encode_hold(h) for h in view.holds],
        "budget": encode_account(view.budget),
        "recovery": {
            "unknown_effect": mission.unknown_effect,
            "rounds": [encode_round(r) for r in view.rounds],
        },
    }


def encode_summary(mission: Mission) -> dict[str, Json]:
    return {
        "mission_id": mission.ref.mission_id,
        "revision": mission.revision,
        "state": mission.state.value,
        "objective": mission.objective,
        "created_at": encode_time(mission.created_at),
        "origins": sorted({origin.kind.value for origin in mission.origins}),
        "reason": encode_reason(mission.reason),
        "unknown_effect": mission.unknown_effect,
        "evidence": mission.evidence.value,
        "plan_revision": None if mission.plan is None else mission.plan.revision,
    }


def encode_queue_item(item: QueueItem) -> dict[str, Json]:
    return {
        "mission_state": item.mission_state.value,
        "assignment": encode_assignment(item.assignment),
    }


def encode_preview(preview: AdmissionPreview) -> dict[str, Json]:
    return {
        "schema_version": SCHEMA_VERSION,
        "outcome": preview.outcome.value,
        "reason": preview.reason,
        "work_fingerprint": preview.work_fingerprint,
        "coalesce_with": preview.coalesce_with,
        "estimate": encode_resources(preview.estimate),
        "blocked": list(preview.blocked),
    }


def encode_worker(worker: Worker) -> dict[str, Json]:
    return {
        "worker_id": worker.worker_id,
        "capabilities": sorted(worker.capabilities),
        "enabled": worker.enabled,
        "liveness": None,
    }


def encode_status(status: ProductStatus) -> dict[str, Json]:
    return {
        "schema_version": SCHEMA_VERSION,
        "budget": {level.value: encode_account(a) for level, a in status.accounts.items()},
        "workers": [encode_worker(w) for w in status.workers],
        "environments": [
            {
                "environment_id": r.environment_id,
                "target_revision": r.target_revision,
                "fingerprint": r.fingerprint,
                "ready": r.ready,
                "valid_until": encode_time(r.valid_until),
            }
            for r in status.environments
        ],
        "unavailable": [item.value for item in status.unavailable],
    }


def encode_activity(entry: ActivityEntry) -> dict[str, Json]:
    return {
        "position": entry.position,
        "event_type": entry.event_type,
        "detail": entry.detail,
        "recorded_at": encode_time(entry.recorded_at),
    }


# -- dispatch ----------------------------------------------------------------------------


class MissionTransport:
    """Validate once, call the shared use case and encode its result."""

    def __init__(self, api: MissionApi) -> None:
        self.api = api

    def call(
        self,
        operation: MissionOperation,
        principal: Principal,
        arguments: dict[str, Any],
        request_id: str,
    ) -> dict[str, Json]:
        command = validate(operation, arguments)
        try:
            return self._dispatch(operation, principal, command.model_dump(mode="json"))
        except Exception as error:
            wire = translate(error)
            if wire is None:
                raise
            raise wire from None

    def _dispatch(
        self, operation: MissionOperation, principal: Principal, args: dict[str, Any]
    ) -> dict[str, Json]:
        api = self.api
        org, product = UUID(args["organization_id"]), UUID(args["product_id"])
        mission = UUID(args["mission_id"]) if "mission_id" in args else None
        handlers: dict[MissionOperation, Callable[[], dict[str, Json]]] = {
            MissionOperation.PREVIEW: lambda: encode_preview(
                api.preview(principal, org, product, args["request_key"], _admit(args))
            ),
            MissionOperation.CREATE: lambda: encode_admission(
                api.create(principal, org, product, args["request_key"], _admit(args))
            ),
            MissionOperation.LIST_POLICIES: lambda: {
                "items": [encode_policy(p) for p in api.list_policies(principal, org, product)]
            },
            MissionOperation.GET_POLICY: lambda: encode_policy(
                api.get_policy(principal, org, product, args["policy_id"])
            ),
            MissionOperation.PUT_POLICY: lambda: encode_policy(
                api.put_policy(
                    principal,
                    org,
                    product,
                    args["policy_id"],
                    args["terms"],
                    args["expected_version"],
                    args["request_key"],
                )
            ),
            MissionOperation.SET_POLICY_STATUS: lambda: encode_policy(
                api.set_policy_status(
                    principal,
                    org,
                    product,
                    args["policy_id"],
                    PolicyStatus(args["status"]),
                    args["expected_version"],
                    args["request_key"],
                )
            ),
            MissionOperation.STATUS: lambda: encode_status(api.status(principal, org, product)),
            MissionOperation.LIST: lambda: _page(
                api.list_missions(
                    principal, org, product, args["state"], args["limit"], args["cursor"]
                ),
                encode_summary,
            ),
            MissionOperation.QUEUE: lambda: _page(
                api.queue(principal, org, product, args["limit"], args["cursor"]),
                encode_queue_item,
            ),
        }
        if operation in handlers:
            return handlers[operation]()
        assert mission is not None
        if operation is MissionOperation.GET:
            return encode_view(api.get(principal, org, product, mission))
        if operation is MissionOperation.HISTORY:
            events = api.history(
                principal, org, product, mission, args["after_revision"], args["limit"]
            )
            more = len(events) == args["limit"]
            return {
                "items": [encode_event(e) for e in events],
                "next_after_revision": events[-1].revision if more and events else None,
            }
        if operation is MissionOperation.ACTIVITY:
            entries = api.activity(principal, org, product, mission, args["after"], args["limit"])
            more = len(entries) == args["limit"]
            return {
                "items": [encode_activity(e) for e in entries],
                "next_after": entries[-1].position if more and entries else None,
            }
        if operation is MissionOperation.RECONCILE:
            return encode_result(
                api.reconcile(
                    principal, org, product, mission, args["request_key"], args["expected_revision"]
                )
            )
        command = COMMANDS[operation]
        return encode_result(
            api.command(
                principal,
                org,
                product,
                mission,
                args["request_key"],
                command,
                args["expected_revision"],
                _command_arguments(command, args),
            )
        )


def _admit(args: dict[str, Any]) -> Json:
    return {"work": args["work"], "fresh": args["fresh"]}


def _command_arguments(command: PrincipalCommand, args: dict[str, Any]) -> Json:
    if command is PrincipalCommand.APPROVE:
        return {
            "plan_revision": args["plan_revision"],
            "permitted_actions": args["permitted_actions"],
            "expires_at": args["expires_at"],
        }
    if command in (PrincipalCommand.CANCEL, PrincipalCommand.DENY):
        return {"detail": args["detail"]}
    return {}


def _page[T](page: Page[T], encode: Callable[[T], dict[str, Json]]) -> dict[str, Json]:
    return {"items": [encode(item) for item in page.items], "next_cursor": page.next_cursor}


__all__ = [
    "DESTRUCTIVE",
    "INPUTS",
    "READ_ONLY",
    "STATUS",
    "ErrorKind",
    "MissionOperation",
    "MissionTransport",
    "PolicyControl",
    "WireError",
    "error_body",
    "translate",
]
