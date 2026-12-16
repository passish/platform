"""Runner policy: vocabulary, scope and budget checks. Standard library only, no I/O."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum


class Product(StrEnum):
    SHOP = "shop"
    BOOKING = "booking"


class Goal(StrEnum):
    PURCHASE = "purchase"
    RESERVE_CANCEL = "reserve_cancel"


class Effect(StrEnum):
    READ = "read"
    MUTATION = "mutation"


class Status(StrEnum):
    OK = "ok"
    REJECTED = "rejected"
    UNACKNOWLEDGED = "unacknowledged"
    AMBIGUOUS = "ambiguous"
    CANCELLED = "cancelled"


class Denial(StrEnum):
    UNKNOWN_ACTION = "unknown_action"
    OUT_OF_SCOPE = "out_of_scope"
    NOT_PERMITTED = "not_permitted"
    ACTION_BUDGET = "action_budget"
    TIME_BUDGET = "time_budget"


class Stop(StrEnum):
    # The proposer has no further action. This is not evidence that the target reached the goal:
    # completion is judged by the independent evaluator from target state (BC09).
    PROPOSER_FINISHED = "proposer_finished"
    DENIED = "denied"
    BUDGET_EXHAUSTED = "budget_exhausted"
    TARGET_REJECTED = "target_rejected"
    NEEDS_HUMAN = "needs_human"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"
    OBSERVATION_LOST = "observation_lost"
    RETRY_DECISION_REQUIRED = "retry_decision_required"
    BLOCKED = "blocked"


# Reconciliation reads independent target records. Only the runner issues it.
RECONCILE = "reconcile"

ACTIONS: Mapping[Product, Mapping[str, Effect]] = {
    Product.SHOP: {
        "open_catalog": Effect.READ,
        "add_item": Effect.MUTATION,
        "checkout": Effect.MUTATION,
        "read_inventory": Effect.READ,
    },
    Product.BOOKING: {
        "read_availability": Effect.READ,
        "reserve": Effect.MUTATION,
        "cancel": Effect.MUTATION,
    },
}

GOAL_PRODUCT: Mapping[Goal, Product] = {
    Goal.PURCHASE: Product.SHOP,
    Goal.RESERVE_CANCEL: Product.BOOKING,
}

BUDGET_DENIALS = frozenset({Denial.ACTION_BUDGET, Denial.TIME_BUDGET})

type FactValue = int | str | bool


@dataclass(frozen=True, slots=True)
class Task:
    product: Product
    goal: Goal
    target: str
    allowed_actions: tuple[str, ...]
    max_actions: int
    max_elapsed_ms: int


@dataclass(frozen=True, slots=True)
class Observation:
    status: Status
    elapsed_ms: int
    facts: Mapping[str, FactValue]


@dataclass(frozen=True, slots=True)
class Proposal:
    action: str
    target: str
    args: Mapping[str, FactValue]


@dataclass(slots=True)
class Budget:
    used_actions: int = 0
    elapsed_ms: int = 0


def effect_of(product: Product, action: str) -> Effect | None:
    if action == RECONCILE:
        return Effect.READ
    return ACTIONS[product].get(action)


def authorize(
    task: Task, proposal: Proposal, budget: Budget, *, runner_owned: bool
) -> Denial | None:
    """Tool host check before execution, in a fixed order."""
    if effect_of(task.product, proposal.action) is None:
        return Denial.UNKNOWN_ACTION
    if proposal.target != task.target:
        return Denial.OUT_OF_SCOPE
    if not runner_owned and proposal.action not in task.allowed_actions:
        return Denial.NOT_PERMITTED
    if budget.used_actions >= task.max_actions:
        return Denial.ACTION_BUDGET
    if budget.elapsed_ms >= task.max_elapsed_ms:
        return Denial.TIME_BUDGET
    return None
