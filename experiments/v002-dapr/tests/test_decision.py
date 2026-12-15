import pytest
from v002dapr.decision import OperationView, OpState, Step, plan, state_after_lookup


def view(state: OpState, **kw: object) -> OperationView:
    base = {"attempts": 0, "max_attempts": 3, "cancel_requested": False, "lease_active": False}
    return OperationView(state=state, **{**base, **kw})  # type: ignore[arg-type]


def test_fresh_intent_submits() -> None:
    assert plan(view(OpState.INTENDED)) is Step.SUBMIT


@pytest.mark.parametrize("state", [OpState.SUBMITTING, OpState.BLOCKED])
def test_unknown_outcome_never_resubmits_without_lookup(state: OpState) -> None:
    assert plan(view(state)) is Step.LOOKUP
    assert plan(view(state, cancel_requested=True)) is Step.LOOKUP
    assert plan(view(state, attempts=3)) is Step.LOOKUP


def test_live_lease_waits_for_current_holder() -> None:
    assert plan(view(OpState.SUBMITTING, lease_active=True)) is Step.BUSY


def test_attempt_budget_is_bounded() -> None:
    assert plan(view(OpState.INTENDED, attempts=3)) is Step.FAIL


def test_cancellation_before_submit() -> None:
    assert plan(view(OpState.INTENDED, cancel_requested=True)) is Step.CANCEL


def test_committed_and_terminal_states_are_sticky() -> None:
    assert plan(view(OpState.COMMITTED, cancel_requested=True)) is Step.ALREADY_COMMITTED
    assert plan(view(OpState.FAILED)) is Step.TERMINAL
    assert plan(view(OpState.CANCELLED)) is Step.TERMINAL


def test_inconclusive_lookup_blocks_instead_of_inferring_absence() -> None:
    assert state_after_lookup(None) is OpState.BLOCKED
    assert state_after_lookup(True) is OpState.COMMITTED
    assert state_after_lookup(False) is OpState.INTENDED
