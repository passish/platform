"""Application loop: propose, authorize, execute, reconcile, stop. Ports are Protocols."""

from dataclasses import dataclass, field
from typing import Protocol

from .domain import (
    BUDGET_DENIALS,
    RECONCILE,
    Budget,
    Denial,
    Effect,
    Observation,
    Proposal,
    Status,
    Stop,
    Task,
    authorize,
    effect_of,
)


class Proposer(Protocol):
    """Proposes one action at a time. It cannot authorize, retry or reconcile."""

    def propose(self, task: Task, completed: int, last: Observation | None) -> Proposal | None: ...


class Target(Protocol):
    """Executes an authorized action and returns its observation, or None if none arrived."""

    def execute(self, step: int, proposal: Proposal, operation_id: str) -> Observation | None: ...

    def unused(self) -> int: ...


@dataclass(frozen=True, slots=True)
class ActionEvent:
    step: int
    proposal: Proposal
    effect: Effect | None
    operation_id: str


@dataclass(frozen=True, slots=True)
class DecisionEvent:
    step: int
    denial: Denial | None
    actions_remaining: int


@dataclass(frozen=True, slots=True)
class OutcomeEvent:
    step: int
    stop: Stop
    reason: Denial | None
    actions_used: int
    elapsed_ms: int
    committed: tuple[str, ...]
    pending: str | None
    unused_observations: int


type Event = ActionEvent | DecisionEvent | OutcomeEvent


@dataclass(slots=True)
class _Run:
    task: Task
    target: Target
    attempt: int
    events: list[Event] = field(default_factory=list)
    budget: Budget = field(default_factory=Budget)
    committed: list[str] = field(default_factory=list)
    step: int = 0
    completed: int = 0

    def finish(
        self, stop: Stop, pending: str | None = None, reason: Denial | None = None
    ) -> list[Event]:
        self.events.append(
            OutcomeEvent(
                self.step + 1,
                stop,
                reason,
                self.budget.used_actions,
                self.budget.elapsed_ms,
                tuple(self.committed),
                pending,
                self.target.unused(),
            )
        )
        return self.events

    def execute(
        self, proposal: Proposal, *, runner_owned: bool, pending: str | None
    ) -> tuple[str, Effect | None, Observation] | list[Event]:
        self.step += 1
        effect = effect_of(self.task.product, proposal.action)
        operation_id = f"op-{self.attempt}-{self.step:04d}"
        self.events.append(ActionEvent(self.step, proposal, effect, operation_id))
        denial = authorize(self.task, proposal, self.budget, runner_owned=runner_owned)
        remaining = self.task.max_actions - self.budget.used_actions
        self.events.append(DecisionEvent(self.step, denial, remaining))
        if denial is not None:
            stop = Stop.BUDGET_EXHAUSTED if denial in BUDGET_DENIALS else Stop.DENIED
            return self.finish(stop, pending, denial)
        self.budget.used_actions += 1
        observation = self.target.execute(self.step, proposal, operation_id)
        if observation is None:
            return self.finish(
                Stop.INTERRUPTED, operation_id if effect is Effect.MUTATION else pending
            )
        self.budget.elapsed_ms += observation.elapsed_ms
        return operation_id, effect, observation


_TERMINAL = {
    Status.REJECTED: Stop.TARGET_REJECTED,
    Status.AMBIGUOUS: Stop.NEEDS_HUMAN,
    Status.CANCELLED: Stop.CANCELLED,
}


def run(task: Task, proposer: Proposer, target: Target, attempt: int) -> list[Event]:
    state = _Run(task, target, attempt)
    last: Observation | None = None
    while True:
        proposal = proposer.propose(task, state.completed, last)
        if proposal is None:
            return state.finish(Stop.PROPOSER_FINISHED)
        result = state.execute(proposal, runner_owned=False, pending=None)
        if isinstance(result, list):
            return result
        operation_id, effect, observation = result
        if observation.status in _TERMINAL:
            # A cancelled or ambiguous mutation has an unknown effect and stays pending.
            uncertain = effect is Effect.MUTATION and observation.status is not Status.REJECTED
            return state.finish(_TERMINAL[observation.status], operation_id if uncertain else None)
        if observation.status is Status.UNACKNOWLEDGED:
            if effect is not Effect.MUTATION:
                return state.finish(Stop.OBSERVATION_LOST)
            # A lost acknowledgement is reconciled, never retried by the runner or proposer.
            check = Proposal(RECONCILE, task.target, {"operation_id": operation_id})
            reconciled = state.execute(check, runner_owned=True, pending=operation_id)
            if isinstance(reconciled, list):
                return reconciled
            observation = reconciled[2]
            if observation.status is Status.CANCELLED:
                return state.finish(Stop.CANCELLED, operation_id)
            outcome = observation.facts.get("effect") if observation.status is Status.OK else None
            if outcome == "absent":
                return state.finish(Stop.RETRY_DECISION_REQUIRED, operation_id)
            if outcome != "committed":
                return state.finish(Stop.BLOCKED, operation_id)
        if effect is Effect.MUTATION:
            state.committed.append(operation_id)
        state.completed += 1
        last = observation
