"""BC12 runtime delivery: workflow engines behind ports, attempts and the relay (#45).

``WorkflowDelivery`` implements the #44 ``RuntimeDelivery`` port for any
``WorkflowEngine``. Each scoped assignment generation maps to exactly one engine
instance, derived deterministically and recorded before the engine is contacted,
together with the engine's ``Submission`` path (#73): whether every submission of
the attempt must first record an intent through ``AttemptExecutor``. An
existing instance is never scheduled again: the official engine lets a finished
instance ID run a second time, so the adapter checks the engine first and treats any
known instance as a receipt. A mission is pinned to the engine of its first dispatch;
changing the default engine affects only missions that have not dispatched yet.

``AttemptExecutor`` runs inside the engine's activity. It rechecks the current
generation, stop requests and the lease, then looks up the target by the stable
operation key before submitting, so a replayed or redelivered activity attaches to
the committed effect instead of repeating it. It never retries a submission.

``RuntimeRelay`` is the scheduled system process: it consumes the mission outbox
(calling ``enqueue`` and ``settle_mission``), relays dispatch intents, observes
started instances and translates terminal engine states into worker callbacks,
forwards stop requests and fences expired leases. Every step is bounded. No engine
status completes work by itself: ``AdmissionService.complete`` applies generation,
worker and lease rules, so a late, duplicate or replayed callback cannot settle
anything twice. With a ``RecoveryService`` (#46) each tick also reconciles a bounded
number of uncertain generations from independent target records.
"""

import hashlib
import threading
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from passish_api.application.admission import (
    AdmissionService,
    CallbackResult,
    DispatchRequest,
)
from passish_api.application.mission import utc_now
from passish_api.application.mission_contract import (
    ContractViolation,
    Json,
    _enum,
    _int,
    _object,
    _str,
    _time,
    _uuid,
    encode_time,
)
from passish_api.application.registration_contract import ContractError
from passish_api.domain.assignment import Assignment, AssignmentRejected, Outcome
from passish_api.domain.mission import MissionScope
from passish_api.domain.registry import ErrorCode

if TYPE_CHECKING:
    from passish_api.application.recovery import RecoveryService

SCHEMA_VERSION = 1


# -- engine port ---------------------------------------------------------------------------


class EngineStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUSPENDED = "suspended"
    COMPLETED = "completed"
    FAILED = "failed"
    TERMINATED = "terminated"


TERMINAL = frozenset({EngineStatus.COMPLETED, EngineStatus.FAILED, EngineStatus.TERMINATED})


@dataclass(frozen=True)
class EngineState:
    status: EngineStatus
    output: Json | None


class EngineUnavailable(Exception):
    """The engine did not answer, or answered with an error: the outcome is unknown."""


class Submission(StrEnum):
    """How an engine's attempts reach the target (#73).

    GUARDED: the engine runs only ``attempt_workflow`` with ``AttemptExecutor.execute``
    as its activity, so every submission records its intent under the assignment's
    row lock before contacting the target. A missing intent then proves that the
    generation never submitted and, unclaimed, never will. EXTERNAL: the attempt runs
    code that may submit without recording an intent, such as a Job image; only the
    target's own fence can prove that a paused or delayed submission cannot commit.
    """

    GUARDED = "guarded"
    EXTERNAL = "external"


class WorkflowEngine(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def submission(self) -> Submission:
        """Fixed per adapter; recorded on each dispatch before the engine is contacted."""
        ...

    def start(self, instance_id: str, attempt: Json) -> None:
        """Schedule a new instance. Raise ``EngineUnavailable`` when the outcome is unknown."""
        ...

    def state(self, instance_id: str) -> EngineState | None:
        """None means the engine reports no such instance; raise when it cannot answer."""
        ...

    def request_stop(self, instance_id: str) -> None:
        """Advisory signal; the executor's recheck is what prevents a new submission."""
        ...


# -- v1 attempt documents ------------------------------------------------------------------

ATTEMPT_FIELDS = (
    "schema_version",
    "engine",
    "instance_id",
    "organization_id",
    "product_id",
    "mission_id",
    "assignment_id",
    "operation_key",
    "attempt",
    "generation",
    "worker_id",
    "deadline",
)
RESULT_FIELDS = (
    "schema_version",
    "instance_id",
    "operation_key",
    "generation",
    "outcome",
    "detail",
)


@dataclass(frozen=True)
class Attempt:
    """What an engine instance carries: scoped identity, attempt and fencing generation."""

    engine: str
    instance_id: str
    scope: MissionScope
    mission_id: str
    assignment_id: str
    operation_key: str
    attempt: int
    generation: int
    worker_id: str
    deadline: datetime


def instance_id(engine: str, request: DispatchRequest) -> str:
    """Deterministic, scoped and unique per assignment generation; reveals no identifiers."""

    material = "\n".join(
        (
            engine,
            request.organization_id,
            request.product_id,
            request.assignment_id,
            str(request.generation),
        )
    )
    return "passish-" + hashlib.sha256(material.encode()).hexdigest()[:40]


def attempt_for(engine: str, request: DispatchRequest) -> Attempt:
    return Attempt(
        engine,
        instance_id(engine, request),
        MissionScope(request.organization_id, request.product_id),
        request.mission_id,
        request.assignment_id,
        request.operation_key,
        request.attempt,
        request.generation,
        request.worker_id,
        request.deadline,
    )


def encode_attempt(attempt: Attempt) -> dict[str, Json]:
    return {
        "schema_version": SCHEMA_VERSION,
        "engine": attempt.engine,
        "instance_id": attempt.instance_id,
        "organization_id": attempt.scope.organization_id,
        "product_id": attempt.scope.product_id,
        "mission_id": attempt.mission_id,
        "assignment_id": attempt.assignment_id,
        "operation_key": attempt.operation_key,
        "attempt": attempt.attempt,
        "generation": attempt.generation,
        "worker_id": attempt.worker_id,
        "deadline": encode_time(attempt.deadline),
    }


def _version(data: dict[str, Json]) -> None:
    if data["schema_version"] != SCHEMA_VERSION:
        raise ContractViolation("/schema_version", f"must be {SCHEMA_VERSION}")


def decode_attempt(value: Json) -> Attempt:
    data = _object(value, "", ATTEMPT_FIELDS)
    _version(data)
    ids = {
        name: str(_uuid(data[name], f"/{name}"))
        for name in ("organization_id", "product_id", "mission_id", "assignment_id")
    }
    attempt = Attempt(
        _str(data["engine"], "/engine"),
        _str(data["instance_id"], "/instance_id"),
        MissionScope(ids["organization_id"], ids["product_id"]),
        ids["mission_id"],
        ids["assignment_id"],
        _str(data["operation_key"], "/operation_key"),
        _int(data["attempt"], "/attempt", 1),
        _int(data["generation"], "/generation", 1),
        _str(data["worker_id"], "/worker_id"),
        _time(data["deadline"], "/deadline"),
    )
    if not attempt.operation_key.startswith(f"{attempt.mission_id}:"):
        raise ContractViolation("/operation_key", "must belong to the mission")
    return attempt


@dataclass(frozen=True)
class AttemptResult:
    """Workflow output: the worker's report, echoing the identity it ran under."""

    instance_id: str
    operation_key: str
    generation: int
    outcome: Outcome
    detail: str


def encode_result(result: AttemptResult) -> dict[str, Json]:
    return {
        "schema_version": SCHEMA_VERSION,
        "instance_id": result.instance_id,
        "operation_key": result.operation_key,
        "generation": result.generation,
        "outcome": result.outcome.value,
        "detail": result.detail,
    }


def decode_result(value: Json) -> AttemptResult:
    data = _object(value, "", RESULT_FIELDS)
    _version(data)
    return AttemptResult(
        _str(data["instance_id"], "/instance_id"),
        _str(data["operation_key"], "/operation_key"),
        _int(data["generation"], "/generation", 1),
        _enum(Outcome, data["outcome"], "/outcome"),
        _str(data["detail"], "/detail"),
    )


# -- mapping store port ----------------------------------------------------------------------


class DispatchState(StrEnum):
    """INTENDED before the engine is contacted, STARTED on a receipt, SETTLED once the
    terminal state was translated into a callback."""

    INTENDED = "intended"
    STARTED = "started"
    SETTLED = "settled"


@dataclass(frozen=True)
class DispatchMapping:
    """``submission`` is None only for a mapping recorded before #73: unknown."""

    attempt: Attempt
    submission: Submission | None
    state: DispatchState = DispatchState.INTENDED
    stop_sent: bool = False
    engine_status: EngineStatus | None = None
    callback: str | None = None

    @property
    def scope(self) -> MissionScope:
        return self.attempt.scope


@dataclass(frozen=True)
class OutboxEntry:
    position: int
    scope: MissionScope
    mission_id: str
    revision: int


class RuntimeTransaction(Protocol):
    def pin_engine(self, scope: MissionScope, mission_id: str, engine: str) -> str:
        """Record the mission's engine if it has none; return the recorded engine."""
        ...

    def add_dispatch(self, mapping: DispatchMapping) -> DispatchMapping:
        """Insert unless the assignment generation is mapped; return the stored mapping.

        The submission path is stored with the mapping and never changes afterwards.
        """
        ...

    def dispatch(
        self, scope: MissionScope, assignment_id: str, generation: int
    ) -> DispatchMapping | None: ...

    def save_dispatch(self, mapping: DispatchMapping, previous: DispatchMapping) -> bool:
        """Compare-and-swap on the previous state; False if another relay won."""
        ...

    def open_dispatches(self, limit: int) -> list[DispatchMapping]:
        """Unsettled mappings, least recently observed first; marks them observed."""
        ...

    def stop_requests(self, limit: int) -> list[DispatchMapping]:
        """Started mappings whose claimed assignment has a stop request not yet sent."""
        ...

    def claim_send(self, mapping: DispatchMapping, now: datetime, until: datetime) -> str | None:
        """Take the intended mapping's send window unless another sender holds it.

        Returns the window's token, or None.
        """
        ...

    def release_send(self, mapping: DispatchMapping, token: str) -> None:
        """Release the window only if it is still the one this token took."""
        ...

    def assignment(
        self, scope: MissionScope, assignment_id: str, lock: bool
    ) -> Assignment | None: ...

    def intent_exists(self, scope: MissionScope, operation_key: str) -> bool:
        """An intent of the scoped key exists that reconciliation has not proven absent."""
        ...

    def record_intent(self, attempt: Attempt) -> bool:
        """Durably record the one live submission of the scoped operation key.

        False if a live or present intent exists. Only an intent that reconciliation
        proved absent frees the key for a later generation (#46).
        """
        ...

    def outbox_pending(self, consumer: str, limit: int) -> list[OutboxEntry]: ...

    def acknowledge(self, consumer: str, entry: OutboxEntry, outcome: str) -> bool:
        """Record consumption once; False if another consumer already acknowledged it."""
        ...

    def log(
        self, scope: MissionScope, mission_id: str | None, event_type: str, detail: Json
    ) -> None: ...


class RuntimeStore(Protocol):
    def transaction(self) -> AbstractContextManager[RuntimeTransaction]: ...


class RuntimeConflict(Exception):
    """A mapped generation was requested with a different identity; never dispatched."""


# -- delivery ------------------------------------------------------------------------------


class WorkflowDelivery:
    """``RuntimeDelivery`` over workflow engines, pinned per mission.

    One sender at a time contacts the engine for a generation: a sender first takes
    the mapping's send window by compare-and-swap; a concurrent caller gets an unknown
    answer without contacting the engine. If the engine could not be asked at all the
    window is released; after a start whose answer is unknown it is kept, so a resend
    waits until a delayed start would have landed. ``send_window`` must exceed the
    engine client's own timeout. A start delayed beyond the window can still reach the
    engine; ``AttemptExecutor``'s submission intent keeps that from repeating an effect.

    The engine's submission path is stored with the mapping in the same transaction,
    before the engine can be contacted. A mapping whose stored path differs from the
    configured engine's, after a reconfiguration, or that has no recorded path
    because it predates #73, is never sent: the stored record is what
    reconciliation trusts, so an intended mapping without one stays unsent.
    """

    def __init__(
        self,
        store: RuntimeStore,
        engines: Mapping[str, WorkflowEngine],
        default: str,
        clock: Callable[[], datetime] = utc_now,
        send_window: timedelta = timedelta(seconds=30),
    ) -> None:
        if default not in engines:
            raise ValueError("default engine must be configured")
        self.store = store
        self.engines = dict(engines)
        self.default = default
        self.clock = clock
        self.send_window = send_window

    def deliver(self, request: DispatchRequest) -> bool:
        """True on a receipt; False when unknown. Never schedules a known instance."""

        scope = MissionScope(request.organization_id, request.product_id)
        now = self.clock()
        with self.store.transaction() as tx:
            engine_name = tx.pin_engine(scope, request.mission_id, self.default)
            engine = self.engines.get(engine_name)
            if engine is None:
                # The pinned engine is not installed here. In-flight work never switches,
                # and no mapping is recorded without a known submission path.
                return False
            wanted = attempt_for(engine_name, request)
            mapping = tx.add_dispatch(DispatchMapping(wanted, Submission(engine.submission)))
            if mapping.attempt != wanted:
                tx.log(
                    scope,
                    request.mission_id,
                    "runtime.dispatch_conflict",
                    {"assignment_id": request.assignment_id, "generation": request.generation},
                )
                raise RuntimeConflict("assignment generation already mapped differently")
            if mapping.state is not DispatchState.INTENDED:
                return True
            configured = Submission(engine.submission)
            if mapping.submission != configured:
                # A mapping recorded before #73 has no path, and the adapter now installed
                # under its name may not be the one it was recorded for. Either way the
                # path is not durable: never take the window or contact the engine.
                tx.log(
                    scope,
                    request.mission_id,
                    "runtime.submission_mismatch",
                    {
                        "assignment_id": request.assignment_id,
                        "generation": request.generation,
                        "recorded": "unknown"
                        if mapping.submission is None
                        else mapping.submission.value,
                        "configured": configured.value,
                    },
                )
                return False
            token = tx.claim_send(mapping, now, now + self.send_window)
            if token is None:
                return False  # Another sender owns this generation's window.
        attempt = mapping.attempt
        try:
            known = engine.state(attempt.instance_id) is not None
        except Exception:  # noqa: BLE001 - not asked: release the window, stay unknown.
            with self.store.transaction() as tx:
                tx.release_send(mapping, token)
            return False
        if not known:
            try:
                engine.start(attempt.instance_id, encode_attempt(attempt))
            except Exception:  # noqa: BLE001 - the start may still land: keep the window.
                return False
        with self.store.transaction() as tx:
            current = tx.dispatch(scope, request.assignment_id, request.generation)
            if current is not None and current.state is DispatchState.INTENDED:
                tx.save_dispatch(replace(current, state=DispatchState.STARTED), current)
        return True


# -- worker side -----------------------------------------------------------------------------


class TargetUncertain(Exception):
    """The target could not say whether the operation exists, or the submission failed."""


class EffectTarget(Protocol):
    """A target that can look up a business operation by its stable key (guarded path).

    ``lookup`` must report a committed effect of the operation key, or raise
    ``TargetUncertain``; absence it cannot vouch for is not ``False``. A fencing target
    also refuses a second effect for one key atomically. A non-fencing target relies on
    the executor's submission intent, which only covers submissions made through it.
    """

    def lookup(self, attempt: Attempt) -> bool: ...
    def submit(self, attempt: Attempt) -> None: ...


class AttemptExecutor:
    """Activity body: recheck, look up, record intent, submit at most once, report.

    Eligibility (generation, worker, stop request, lease) is decided under the
    assignment's row lock in the same transaction that records the intent, so a stop or
    expiry committed while the lookup ran prevents the submission. One that commits
    after the intent cannot: the submission then races it, as on any target, and its
    effect is recorded rather than undone.

    The submission intent is unique per scoped operation key and commits before the
    target is contacted, so overlapping or replayed activities, a rerun of a reused
    engine ID and a later generation can never submit a second time. Whoever finds an
    intent it does not hold, without a committed effect, reports an unknown effect for
    reconciliation (#46), which owns any authorized bounded retry.
    """

    def __init__(
        self, admission: AdmissionService, store: RuntimeStore, target: EffectTarget
    ) -> None:
        self.admission = admission
        self.store = store
        self.target = target

    def execute(self, payload: Json) -> dict[str, Json]:
        attempt = decode_attempt(payload)

        def report(outcome: Outcome, detail: str) -> dict[str, Json]:
            result = AttemptResult(
                attempt.instance_id, attempt.operation_key, attempt.generation, outcome, detail
            )
            return encode_result(result)

        problem = self._renew(attempt)
        if problem is None:
            try:
                if self.target.lookup(attempt):
                    return report(Outcome.SUCCEEDED, "attached")
            except TargetUncertain:
                return report(Outcome.EFFECT_UNKNOWN, "lookup_inconclusive")
            problem, owned = self._intend(attempt)
            if problem is None and not owned:
                return report(Outcome.EFFECT_UNKNOWN, "intent_held_elsewhere")
        if problem is not None:
            return report(*self._fenced(attempt, problem))
        try:
            self.target.submit(attempt)
        except TargetUncertain:
            return report(Outcome.EFFECT_UNKNOWN, "submission_uncertain")
        return report(Outcome.SUCCEEDED, "submitted")

    def _renew(self, attempt: Attempt) -> str | None:
        """Early check and lease renewal; the binding check is ``_intend``."""

        scope = attempt.scope
        try:
            self.admission.heartbeat(
                UUID(scope.organization_id),
                UUID(scope.product_id),
                attempt.worker_id,
                attempt.assignment_id,
                attempt.generation,
            )
        except AssignmentRejected as error:
            return error.code.value
        except ContractError as error:
            return error.code.value
        return None

    def _intend(self, attempt: Attempt) -> tuple[str | None, bool]:
        """Under the assignment's row lock, recheck eligibility and record the intent."""

        with self.store.transaction() as tx:
            current = tx.assignment(attempt.scope, attempt.assignment_id, lock=True)
            if current is None or current.operation_key != attempt.operation_key:
                return "unknown_assignment", False
            # Read the clock only once the lock is held: waiting for it can outlast the lease.
            now = self.admission.clock()
            problem = current.submission_problem(attempt.generation, attempt.worker_id, now)
            if problem is not None:
                return problem.value, False
            return None, tx.record_intent(attempt)

    def _fenced(self, attempt: Attempt, problem: str) -> tuple[Outcome, str]:
        """A fenced attempt proves no effect only if nobody ever intended to submit."""

        with self.store.transaction() as tx:
            intended = tx.intent_exists(attempt.scope, attempt.operation_key)
        if not intended:
            return Outcome.FAILED_NO_EFFECT, problem
        try:
            if self.target.lookup(attempt):
                return Outcome.SUCCEEDED, "attached"
        except TargetUncertain:
            pass
        return Outcome.EFFECT_UNKNOWN, f"fenced_after_intent:{problem}"


# -- relay -------------------------------------------------------------------------------------


def outcome_of(state: EngineState, attempt: Attempt) -> tuple[Outcome | None, str]:
    """Translate a terminal engine state. None: the output is not this attempt's."""

    if state.status is not EngineStatus.COMPLETED:
        # A failed or terminated instance may have committed before it stopped.
        return Outcome.EFFECT_UNKNOWN, f"engine_{state.status.value}"
    try:
        result = decode_result(state.output)
    except ContractViolation:
        return Outcome.EFFECT_UNKNOWN, "invalid_output"
    if (result.instance_id, result.operation_key, result.generation) != (
        attempt.instance_id,
        attempt.operation_key,
        attempt.generation,
    ):
        return None, "identity_mismatch"
    return result.outcome, result.detail


@dataclass(frozen=True)
class RelaySettings:
    """Per-tick bounds; the defaults are placeholders for tests and development."""

    consumer: str = "runtime-relay"
    outbox_limit: int = 50
    delivery_limit: int = 50
    observe_limit: int = 50
    stop_limit: int = 50
    interval_s: float = 1.0


@dataclass(frozen=True)
class TickReport:
    consumed: int
    delivered: int
    callbacks: int
    stops: int
    expired: int
    reconciled: int = 0


class RuntimeRelay:
    def __init__(
        self,
        admission: AdmissionService,
        store: RuntimeStore,
        delivery: WorkflowDelivery,
        settings: RelaySettings = RelaySettings(),
        clock: Callable[[], datetime] = utc_now,
        recovery: "RecoveryService | None" = None,
    ) -> None:
        self.admission = admission
        self.store = store
        self.delivery = delivery
        self.settings = settings
        self.clock = clock
        self.recovery = recovery

    def consume_outbox(self) -> int:
        """Enqueue ready work and fence stopped missions for each mission change.

        Handlers read current state, so duplicate, reordered or concurrently consumed
        entries cannot change the result. An entry is acknowledged after its handlers
        commit; a failure leaves it for the next tick without blocking later entries.
        """

        consumer = self.settings.consumer
        with self.store.transaction() as tx:
            entries = tx.outbox_pending(consumer, self.settings.outbox_limit)
        consumed = 0
        for entry in entries:
            organization, product = (
                UUID(entry.scope.organization_id),
                UUID(entry.scope.product_id),
            )
            mission = UUID(entry.mission_id)
            try:
                created = self.admission.enqueue(organization, product, mission)
                stopped = self.admission.settle_mission(organization, product, mission)
                outcome = f"enqueued:{len(created)},stopped:{stopped}"
            except ContractError as error:
                if error.code is not ErrorCode.NOT_FOUND:
                    continue
                outcome = "not_admitted"  # Created outside admission: nothing to dispatch.
            except AssignmentRejected:
                continue  # Lost a race with another writer; the next tick retries.
            with self.store.transaction() as tx:
                if tx.acknowledge(consumer, entry, outcome):
                    consumed += 1
        return consumed

    def observe(self) -> int:
        """Translate terminal engine states into callbacks.

        Intended mappings are observed too: if the relay stopped after the engine
        accepted an instance but before the receipt was recorded, the instance's
        result still reaches the assignment.
        """

        with self.store.transaction() as tx:
            mappings = tx.open_dispatches(self.settings.observe_limit)
        settled = 0
        for mapping in mappings:
            engine = self.delivery.engines.get(mapping.attempt.engine)
            if engine is None:
                continue
            try:
                state = engine.state(mapping.attempt.instance_id)
            except Exception:  # noqa: BLE001 - unknown; observe again later.
                continue
            if state is None:
                if mapping.state is DispatchState.STARTED:
                    # The engine lost a started instance: reconciliation (#46) decides.
                    self._log(mapping, "runtime.instance_missing", {})
                continue
            if state.status not in TERMINAL:
                continue
            if self._settle(mapping, state):
                settled += 1
        return settled

    def _settle(self, mapping: DispatchMapping, state: EngineState) -> bool:
        attempt = mapping.attempt
        outcome, detail = outcome_of(state, attempt)
        if outcome is None:
            callback = "identity_mismatch"
            self._log(mapping, "runtime.callback_rejected", {"reason": detail})
        else:
            try:
                answer = self.admission.complete(
                    UUID(attempt.scope.organization_id),
                    UUID(attempt.scope.product_id),
                    attempt.worker_id,
                    attempt.assignment_id,
                    attempt.generation,
                    outcome,
                )
                callback = answer.value
            except ContractError as error:
                callback = f"rejected:{error.code.value}"
            except AssignmentRejected:
                return False  # Lost a race; observe again.
            self._log(
                mapping,
                "runtime.callback",
                {"outcome": outcome.value, "detail": detail, "result": callback},
            )
        with self.store.transaction() as tx:
            current = tx.dispatch(attempt.scope, attempt.assignment_id, attempt.generation)
            if current is None or current.state is DispatchState.SETTLED:
                return False
            done = replace(
                current,
                state=DispatchState.SETTLED,
                engine_status=state.status,
                callback=callback,
            )
            return tx.save_dispatch(done, current) and callback == CallbackResult.ACCEPTED

    def relay_stops(self) -> int:
        """Forward stop requests of started work once; never terminate an instance."""

        with self.store.transaction() as tx:
            mappings = tx.stop_requests(self.settings.stop_limit)
        sent = 0
        for mapping in mappings:
            engine = self.delivery.engines.get(mapping.attempt.engine)
            if engine is None:
                continue
            try:
                engine.request_stop(mapping.attempt.instance_id)
            except Exception:  # noqa: BLE001 - retried on the next tick.
                continue
            with self.store.transaction() as tx:
                if tx.save_dispatch(replace(mapping, stop_sent=True), mapping):
                    sent += 1
        return sent

    def tick(self) -> TickReport:
        consumed = self.consume_outbox()
        delivered = self.admission.deliver_pending(self.delivery, self.settings.delivery_limit)
        callbacks = self.observe()
        stops = self.relay_stops()
        expired = self.admission.expire()
        reconciled = 0 if self.recovery is None else len(self.recovery.sweep())
        return TickReport(consumed, len(delivered), callbacks, stops, expired, reconciled)

    def run(self, stop: threading.Event) -> None:
        """Tick until ``stop`` is set; an unexpected error ends the loop visibly."""

        while not stop.is_set():
            self.tick()
            stop.wait(self.settings.interval_s)

    def _log(self, mapping: DispatchMapping, event_type: str, detail: dict[str, Json]) -> None:
        attempt = mapping.attempt
        with self.store.transaction() as tx:
            tx.log(
                attempt.scope,
                attempt.mission_id,
                event_type,
                {
                    "engine": attempt.engine,
                    "assignment_id": attempt.assignment_id,
                    "generation": attempt.generation,
                    **detail,
                },
            )


__all__ = [
    "Attempt",
    "AttemptExecutor",
    "AttemptResult",
    "DispatchMapping",
    "DispatchState",
    "EffectTarget",
    "EngineState",
    "EngineStatus",
    "EngineUnavailable",
    "OutboxEntry",
    "RelaySettings",
    "RuntimeConflict",
    "RuntimeRelay",
    "RuntimeStore",
    "RuntimeTransaction",
    "Submission",
    "TargetUncertain",
    "TickReport",
    "WorkflowDelivery",
    "WorkflowEngine",
    "attempt_for",
    "decode_attempt",
    "decode_result",
    "encode_attempt",
    "encode_result",
    "instance_id",
    "outcome_of",
]
