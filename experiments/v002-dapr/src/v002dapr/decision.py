"""Pure operation-recovery policy for the V002 prototype.

The workflow runtime resumes checkpoints; this module decides business retries. It never
infers absence from a timeout: only an authoritative target lookup can authorize a retry.
"""

from dataclasses import dataclass
from enum import StrEnum


class OpState(StrEnum):
    INTENDED = "intended"
    SUBMITTING = "submitting"
    COMMITTED = "committed"
    BLOCKED = "blocked"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Step(StrEnum):
    SUBMIT = "submit"
    LOOKUP = "lookup"
    BUSY = "busy"
    ALREADY_COMMITTED = "already_committed"
    CANCEL = "cancel"
    FAIL = "fail"
    TERMINAL = "terminal"


TERMINAL_STATES = frozenset({OpState.FAILED, OpState.CANCELLED})
UNKNOWN_OUTCOME_STATES = frozenset({OpState.SUBMITTING, OpState.BLOCKED})


@dataclass(frozen=True)
class OperationView:
    state: OpState
    attempts: int
    max_attempts: int
    cancel_requested: bool
    lease_active: bool


def plan(op: OperationView) -> Step:
    """Choose the next step for an operation before any external call is made."""
    if op.state is OpState.COMMITTED:
        return Step.ALREADY_COMMITTED
    if op.state in TERMINAL_STATES:
        return Step.TERMINAL
    if op.state in UNKNOWN_OUTCOME_STATES:
        # A previous attempt may have reached the target. Another holder may still be
        # in flight, so wait for its lease; afterwards look up before any resubmission.
        return Step.BUSY if op.lease_active else Step.LOOKUP
    if op.cancel_requested:
        return Step.CANCEL
    if op.attempts >= op.max_attempts:
        return Step.FAIL
    return Step.SUBMIT


def state_after_lookup(found: bool | None) -> OpState:
    """Map a reconciliation lookup to the recorded state.

    ``None`` means the lookup was inconclusive (unavailable, timeout, malformed). That
    blocks for review instead of being treated as absence.
    """
    if found is None:
        return OpState.BLOCKED
    return OpState.COMMITTED if found else OpState.INTENDED
