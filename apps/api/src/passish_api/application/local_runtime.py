"""Deterministic system actors for the opt-in local mission runtime (#70).

The local composition (``passish_api.local_runtime``) runs the existing admission,
runtime relay, recovery and environment use cases. These classes supply the actors
the product does not have yet, each deterministic and documented, and each acting only
through the existing use cases:

* ``ReleaseSource`` turns trusted synthetic release events into policy occurrences
  through ``AdmissionService.admit_occurrence``. The occurrence identity is the event
  position, so redelivery replays the recorded decision instead of admitting again.
* ``Planner`` plans admitted missions: a ``seed`` task followed by one task per
  admitted action (``plan_for``). It submits through the mission inbox, so an explicit
  request still waits for an owner's approval and a preauthorized policy queues.
* ``EnvironmentSteward`` acquires a BC11 lease when a mission is queued, provisions and
  observes readiness, and releases the lease when the mission ends. It reports the
  cleanup the independent inventory confirmed, or the orphan it left, on the mission,
  derived from the mission's retained lease so a restart between release and report
  reports once without releasing again.
* ``LeaseHolder`` lets a claim proceed only for the mission holding the environment's
  live, ready lease.
* ``Evaluator`` decides an evaluating mission from target records only: each task of
  the current plan must have exactly one committed effect under its operation key.
  Workflow, engine and assignment status are not evidence of a business effect.

The actors consume the mission outbox under their own consumer names and read current
state for every entry, so duplicate or reordered entries cannot act twice. Inbox event
identities make each mission command idempotent across restarts. None of them submits
a target effect, and none is a production planner, evaluator or event source.
"""

from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol, override
from uuid import UUID

from passish_api.application.admission import AdmissionRecord, AdmissionService
from passish_api.application.admission_contract import encode_occurrence
from passish_api.application.environment import (
    EnvironmentBusy,
    EnvironmentService,
    EnvironmentStore,
)
from passish_api.application.mission import MissionService
from passish_api.application.mission_contract import (
    Json,
    encode_cleanup,
    encode_plan,
    encode_reason,
    encode_time,
)
from passish_api.application.registration_contract import ContractError
from passish_api.application.runtime import OutboxEntry
from passish_api.domain.admission import (
    AdmissionRejected,
    Occurrence,
    Policy,
    TriggerKind,
    WorkSpec,
)
from passish_api.domain.assignment import Assignment, AssignmentRejected
from passish_api.domain.environment import LIVE, EnvironmentLease, LeaseState
from passish_api.domain.mission import (
    CleanupOutcome,
    CleanupStatus,
    Command,
    EvidenceStatus,
    Mission,
    MissionPlan,
    MissionRef,
    MissionRejected,
    MissionScope,
    MissionState,
    PlanEdge,
    PlanTask,
    Reason,
    ReasonCode,
    RejectionCode,
)
from passish_api.domain.resources import Resources

SEED_TASK = "seed"
# Task names for the synthetic actions; any other action becomes a task of its own name.
ACTION_TASKS = {"submit_order": "order", "reserve_slot": "booking"}
PLANNER = "local-planner"
EVALUATOR = "local-evaluator"
ENVIRONMENTS = "local-environment"
EVENTS = "local-release-events"
LEASE_STATES = frozenset({MissionState.QUEUED, MissionState.RUNNING})
REPORT_ATTEMPTS = 3


# -- ports -----------------------------------------------------------------------------------


class EffectLedger(Protocol):
    def effects(self, scope: MissionScope, operation_keys: Sequence[str]) -> dict[str, int]:
        """Committed effects per scoped operation key, read from target records only."""
        ...


@dataclass(frozen=True)
class ReleaseEvent:
    position: int
    scope: MissionScope
    target_revision: str
    observed_at: datetime


class ReleaseEvents(Protocol):
    """A trusted local event source with a per-consumer offset."""

    def pending(self, consumer: str, limit: int) -> list[ReleaseEvent]: ...
    def commit(self, consumer: str, position: int) -> None: ...


class StewardTransaction(Protocol):
    def outbox_pending(self, consumer: str, limit: int) -> list[OutboxEntry]: ...
    def acknowledge(self, consumer: str, entry: OutboxEntry, outcome: str) -> bool: ...
    def load(self, ref: MissionRef) -> Mission | None: ...
    def admission(self, ref: MissionRef) -> AdmissionRecord | None: ...
    def mission_assignments(self, ref: MissionRef) -> list[Assignment]: ...
    def policies(self, scope: MissionScope) -> list[Policy]: ...


class StewardStore(Protocol):
    def transaction(self) -> AbstractContextManager[StewardTransaction]: ...


# -- deterministic planner -------------------------------------------------------------------


def plan_for(work: WorkSpec, revision: int = 1) -> MissionPlan:
    """Seed the environment, then perform each admitted action once, in name order."""

    attempts = work.limits.max_attempts_per_task
    tasks = [PlanTask(SEED_TASK, attempts)]
    edges = []
    for action in sorted(work.actions):
        task = ACTION_TASKS.get(action, action)
        tasks.append(PlanTask(task, attempts, frozenset({action})))
        edges.append(PlanEdge(SEED_TASK, task))
    parent = None if revision == 1 else revision - 1
    return MissionPlan(revision, parent, "deterministic local plan", tuple(tasks), tuple(edges))


# -- outbox consumption ----------------------------------------------------------------------


class _Consumer:
    """Read current state for each outbox entry; acknowledge once a handler decided.

    A handler returns an outcome to acknowledge, or None to look again on the next
    tick. A stale revision is retried; any other refusal is acknowledged with its code,
    so a decision the domain rejects is not repeated forever.
    """

    consumer: str

    def __init__(
        self,
        store: StewardStore,
        missions: MissionService,
        scopes: frozenset[MissionScope],
        limit: int = 50,
    ) -> None:
        self.store = store
        self.missions = missions
        self.scopes = scopes
        self.limit = limit

    def handle(self, ref: MissionRef, mission: Mission, record: AdmissionRecord) -> str | None:
        raise NotImplementedError

    def consume(self) -> int:
        with self.store.transaction() as tx:
            entries = tx.outbox_pending(self.consumer, self.limit)
        decided = 0
        for entry in entries:
            outcome = self._decide(entry)
            if outcome is None:
                continue
            with self.store.transaction() as tx:
                decided += tx.acknowledge(self.consumer, entry, outcome[:100])
        return decided

    def _decide(self, entry: OutboxEntry) -> str | None:
        if entry.scope not in self.scopes:
            return "out_of_scope"
        ref = MissionRef(entry.scope, entry.mission_id)
        with self.store.transaction() as tx:
            mission = tx.load(ref)
            record = tx.admission(ref)
        if mission is None or record is None:
            return "not_admitted"
        try:
            return self.handle(ref, mission, record)
        except MissionRejected as error:
            if error.code is RejectionCode.STALE_REVISION:
                return None
            return f"rejected:{error.code.value}"
        except (ContractError, AdmissionRejected, AssignmentRejected, EnvironmentBusy):
            return None

    def receive(
        self, ref: MissionRef, event_id: str, command: Command, revision: int, arguments: Json
    ) -> Mission | None:
        result = self.missions.receive(
            UUID(ref.scope.organization_id),
            UUID(ref.scope.product_id),
            self.consumer,
            event_id,
            UUID(ref.mission_id),
            command,
            revision,
            arguments,
        )
        return None if result is None else result.mission


class Planner(_Consumer):
    consumer = PLANNER

    @override
    def handle(self, ref: MissionRef, mission: Mission, record: AdmissionRecord) -> str | None:
        mid = ref.mission_id
        if mission.state is MissionState.CREATED:
            began = self.receive(
                ref, f"{mid}:begin-planning", Command.BEGIN_PLANNING, mission.revision, {}
            )
            if began is None:
                return None  # Consumed earlier; a later entry carries the new state.
            mission = began
        if mission.state is not MissionState.PLANNING or mission.plans:
            return "noop"
        plan = plan_for(record.work)
        arguments: Json = {"plan": encode_plan(plan)}
        self.receive(
            ref, f"{mid}:plan:{plan.revision}", Command.SUBMIT_PLAN, mission.revision, arguments
        )
        return f"planned:{plan.revision}"


class Evaluator(_Consumer):
    consumer = EVALUATOR

    def __init__(
        self,
        store: StewardStore,
        missions: MissionService,
        scopes: frozenset[MissionScope],
        ledger: EffectLedger,
        limit: int = 50,
    ) -> None:
        super().__init__(store, missions, scopes, limit)
        self.ledger = ledger

    @override
    def handle(self, ref: MissionRef, mission: Mission, record: AdmissionRecord) -> str | None:
        plan = mission.plan
        if mission.state is not MissionState.EVALUATING or plan is None:
            return "noop"
        with self.store.transaction() as tx:
            assignments = tx.mission_assignments(ref)
        keys = {a.task_id: a.operation_key for a in assignments if a.plan_revision == plan.revision}
        missing = sorted(t.task_id for t in plan.tasks if t.task_id not in keys)
        counts = self.ledger.effects(ref.scope, sorted(keys.values()))
        wrong = sorted(f"{task}={counts[key]}" for task, key in keys.items() if counts[key] != 1)
        event_id = f"{ref.mission_id}:evaluate:{mission.revision}"
        if not missing and not wrong:
            arguments: Json = {"evidence": EvidenceStatus.COMPLETE.value}
            self.receive(ref, event_id, Command.COMPLETE, mission.revision, arguments)
            return "completed"
        detail = "effects " + ",".join(wrong + [f"{task}=unassigned" for task in missing])
        reason = Reason(ReasonCode.EVALUATION_FAILED, detail[:200])
        arguments = {
            "reason": encode_reason(reason),
            "evidence": EvidenceStatus.INCOMPLETE.value,
        }
        self.receive(ref, event_id, Command.FAIL, mission.revision, arguments)
        return "failed"


@dataclass(frozen=True)
class LeaseSettings:
    """Local placeholders, not measured values."""

    holder: str = "local-runtime"
    ttl: timedelta = timedelta(minutes=10)
    cleanup_estimate: Resources = Resources()


class LeaseHolder:
    """``ReadinessHolder`` for this composition: only the mission holding the live, ready
    lease may claim or dispatch on the environment's readiness.

    Readiness is recorded per environment, so without this a second queued mission of
    the same product could claim on the first mission's lease. Other environments, such
    as booking's, are unaffected.
    """

    def __init__(self, leases: EnvironmentStore) -> None:
        self.leases = leases

    def holds(
        self, scope: MissionScope, environment_id: str, mission_id: str, now: datetime
    ) -> bool:
        with self.leases.transaction() as tx:
            current = tx.current_lease(scope, environment_id, lock=False)
        return (
            current is not None
            and current.mission_id == mission_id
            and current.state is LeaseState.READY
            and current.live(now)
        )


class EnvironmentSteward(_Consumer):
    """Lease, provision and observe on queue; release and report cleanup on exit."""

    consumer = ENVIRONMENTS

    def __init__(
        self,
        store: StewardStore,
        missions: MissionService,
        scopes: frozenset[MissionScope],
        environments: EnvironmentService,
        leases: EnvironmentStore,
        settings: LeaseSettings,
        limit: int = 50,
    ) -> None:
        super().__init__(store, missions, scopes, limit)
        self.environments = environments
        self.leases = leases
        self.settings = settings

    def _current(self, scope: MissionScope, environment_id: str) -> EnvironmentLease | None:
        with self.leases.transaction() as tx:
            return tx.current_lease(scope, environment_id, lock=False)

    def _held(self, ref: MissionRef, environment_id: str) -> EnvironmentLease | None:
        """The newest lease this mission held, retained after release or a successor."""

        with self.leases.transaction() as tx:
            held = tx.mission_leases(ref.scope, environment_id, ref.mission_id)
        return held[0] if held else None

    @override
    def handle(self, ref: MissionRef, mission: Mission, record: AdmissionRecord) -> str | None:
        scope = ref.scope
        environment_id = record.work.environment_id
        if mission.terminal:
            return self._settle(ref, environment_id)
        if mission.state not in LEASE_STATES:
            return "noop"
        current = self._current(scope, environment_id)
        own = current if current is not None and current.mission_id == ref.mission_id else None
        org, product = UUID(scope.organization_id), UUID(scope.product_id)
        if own is None or own.state not in LIVE:
            own = self.environments.acquire(
                org,
                product,
                UUID(ref.mission_id),
                UUID(environment_id),
                f"{ref.mission_id}:environment",
                self.settings.holder,
                self.settings.ttl,
                self.settings.cleanup_estimate,
            )
        if own.state is LeaseState.PROVISIONING:
            own = self.environments.provision(org, product, own.lease_id)
        if own.state is not LeaseState.READY:
            return None  # Not observed ready yet, or cleaned up: look again next tick.
        if not self._record(ref, CleanupOutcome(CleanupStatus.PENDING), own):
            return None
        return "ready"

    def _settle(self, ref: MissionRef, environment_id: str) -> str | None:
        """Release a live lease, or finish and report one released before a restart.

        The report is derived from the mission's own retained lease, not from the
        environment's current lease, so a release that committed before the process
        stopped is reported once on the next pass without releasing again, even after
        another mission has leased the environment.
        """

        lease = self._held(ref, environment_id)
        if lease is None:
            return "no_lease"
        scope = ref.scope
        if lease.state in LIVE:
            lease = self.environments.release(
                UUID(scope.organization_id),
                UUID(scope.product_id),
                lease.lease_id,
                lease.generation,
                lease.holder,
            )
        elif lease.state is LeaseState.RELEASING:
            lease = self.environments.cleanup(scope, lease)
        if not self.report(scope, lease):
            return None  # Stale after every attempt: look again on the next tick.
        return f"cleanup:{lease.state.value}"

    def sweep(self) -> int:
        """Fence expired leases, retry due cleanups and report their outcome."""

        settled = self.environments.sweep()
        for lease in settled:
            scope = next((s for s in self.scopes if self._retains(s, lease)), None)
            if scope is not None:
                self.report(scope, lease)
        return len(settled)

    def _retains(self, scope: MissionScope, lease: EnvironmentLease) -> bool:
        with self.leases.transaction() as tx:
            return tx.lease(scope, lease.lease_id, lock=False) is not None

    def report(self, scope: MissionScope, lease: EnvironmentLease) -> bool:
        """Record what the inventory confirmed on the mission that held the lease.

        Returns False only when every attempt met a stale mission revision.
        """

        if lease.state is LeaseState.RELEASED:
            confirmation = f"lease:{lease.lease_id}:{lease.generation}"
            outcome = CleanupOutcome(CleanupStatus.RELEASED, confirmation)
        elif lease.state is LeaseState.ORPHANED and lease.orphan is not None:
            outcome = CleanupOutcome(
                CleanupStatus.UNRESOLVED, None, lease.orphan.owner, lease.orphan.retry_at
            )
        else:
            return True  # Nothing confirmed yet; the sweep reports it when it settles.
        ref = MissionRef(scope, lease.mission_id)
        try:
            return self._record(ref, outcome, lease)
        except (MissionRejected, ContractError):
            return True  # The domain refused this report, such as one after a final outcome.

    def _record(self, ref: MissionRef, outcome: CleanupOutcome, lease: EnvironmentLease) -> bool:
        """Record a cleanup outcome against the current revision, retrying stale writes."""

        retry = "" if outcome.retry_by is None else encode_time(outcome.retry_by)
        event_id = f"{ref.mission_id}:cleanup:{lease.lease_id}:{outcome.status.value}:{retry}"
        arguments: Json = {"outcome": encode_cleanup(outcome)}
        for _ in range(REPORT_ATTEMPTS):
            with self.store.transaction() as tx:
                mission = tx.load(ref)
            if mission is None or mission.cleanup == outcome:
                return True
            try:
                self.receive(ref, event_id, Command.RECORD_CLEANUP, mission.revision, arguments)
            except MissionRejected as error:
                if error.code is not RejectionCode.STALE_REVISION:
                    raise
                continue  # Another command advanced the mission: reload and try again.
            return True
        return False


# -- trusted release events ------------------------------------------------------------------


class ReleaseSource:
    """Deliver release events to enabled policies that listen for them."""

    def __init__(
        self,
        events: ReleaseEvents,
        store: StewardStore,
        admission: AdmissionService,
        scopes: frozenset[MissionScope],
        limit: int = 20,
    ) -> None:
        self.events = events
        self.store = store
        self.admission = admission
        self.scopes = scopes
        self.limit = limit

    def poll(self) -> list[str]:
        """Return admission outcomes; the offset advances only after every policy decided."""

        outcomes = []
        for event in self.events.pending(EVENTS, self.limit):
            if event.scope in self.scopes:
                with self.store.transaction() as tx:
                    policies = tx.policies(event.scope)
                for policy in policies:
                    if not policy.enabled or TriggerKind.RELEASE_EVENT not in policy.terms.triggers:
                        continue
                    occurrence = Occurrence(
                        policy.policy_id,
                        policy.revision,
                        f"release-{event.position}",
                        TriggerKind.RELEASE_EVENT,
                        event.observed_at,
                    )
                    result = self.admission.admit_occurrence(
                        UUID(event.scope.organization_id),
                        UUID(event.scope.product_id),
                        encode_occurrence(occurrence),
                    )
                    outcomes.append(result.outcome.value)
            self.events.commit(EVENTS, event.position)
        return outcomes


__all__ = [
    "ACTION_TASKS",
    "EVALUATOR",
    "EnvironmentSteward",
    "EffectLedger",
    "Evaluator",
    "LeaseHolder",
    "LeaseSettings",
    "Planner",
    "ReleaseEvent",
    "ReleaseEvents",
    "ReleaseSource",
    "SEED_TASK",
    "StewardStore",
    "StewardTransaction",
    "plan_for",
]
