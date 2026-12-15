"""Reconciler decisions against in-memory fakes (the real runs are in evidence/settlement)."""

from v002dapr import reconciler
from v002dapr.decision import OpState, state_after_lookup
from v002dapr.target_client import Lookup


class FakeLedger:
    def __init__(self, state: str, lease_active: bool = False) -> None:
        self.state, self.lease_active, self.generation = state, lease_active, 1
        self.completed: list[tuple[str, str]] = []
        self.recorded: list[dict[str, object]] = []

    def unsettled(self, org: str, product: str) -> list[dict[str, object]]:
        if self.completed:
            return []
        return [
            {
                "operation_key": "shop:org-a:m1",
                "mission_id": "m1",
                "instance_id": "org-a__shop__m1",
                "state": self.state,
            }
        ]

    def settle_claim(self, key: str) -> tuple[str, int, dict[str, object]]:
        if self.lease_active:
            return "skip_lease_active", self.generation, {}
        self.generation += 1
        if self.state == OpState.INTENDED:
            self.state = OpState.CANCELLED
            return "complete_cancelled", self.generation, {}
        return "lookup", self.generation, {}

    def resolve_lookup(self, key: str, gen: int, lookup: Lookup, *, settle: bool) -> OpState:
        state = state_after_lookup(lookup.found, lookup.fenced)
        if state is OpState.INTENDED and settle:
            state = OpState.CANCELLED
        self.state = state
        return state

    def complete(
        self, mission: str, key: str, outcome: str, *, settled_by: str
    ) -> tuple[bool, str]:
        self.completed.append((outcome, settled_by))
        return True, outcome


class FakeTarget:
    def __init__(self, lookup: Lookup) -> None:
        self.result, self.lookups = lookup, 0

    def lookup(self, product: str, key: str, fence: int | None = None) -> Lookup:
        self.lookups += 1
        return self.result

    def submit(self, *args: object, **kwargs: object) -> None:
        raise AssertionError("the reconciler must never submit")


def run(ledger: FakeLedger, target: FakeTarget, status: str) -> list[dict[str, object]]:
    original = reconciler._record
    reconciler._record = lambda _l, _p, d: ledger.recorded.append(d)  # type: ignore[assignment]
    try:
        return reconciler.settle_pass(ledger, target, lambda _m: status, "o", "shop", "p")  # type: ignore[arg-type]
    finally:
        reconciler._record = original


def test_active_engine_is_left_alone() -> None:
    ledger, target = FakeLedger("submitting"), FakeTarget(Lookup(True, 7, True))
    decisions = run(ledger, target, "RUNNING")
    assert decisions[0]["action"] == "skip_engine_active"
    assert target.lookups == 0 and ledger.completed == []


def test_pre_submit_termination_settles_without_target_contact() -> None:
    ledger, target = FakeLedger("intended"), FakeTarget(Lookup(True, 7, True))
    run(ledger, target, "TERMINATED")
    assert ledger.completed == [("not_submitted_engine_terminated", "reconciler")]
    assert target.lookups == 0


def test_found_effect_settles_committed() -> None:
    ledger, target = FakeLedger("submitting"), FakeTarget(Lookup(True, 7, True))
    run(ledger, target, "TERMINATED")
    assert ledger.completed == [("committed_engine_terminated", "reconciler")]


def test_non_authoritative_absence_stays_blocked() -> None:
    ledger, target = FakeLedger("submitting"), FakeTarget(Lookup(False, None, False))
    decisions = run(ledger, target, "TERMINATED")
    assert decisions[0]["to_state"] == "blocked" and ledger.completed == []


def test_live_lease_is_not_preempted() -> None:
    ledger, target = FakeLedger("submitting", lease_active=True), FakeTarget(Lookup(None))
    decisions = run(ledger, target, "TERMINATED")
    assert decisions[0]["action"] == "skip_lease_active" and target.lookups == 0


def test_repeat_pass_is_a_no_op() -> None:
    ledger, target = FakeLedger("submitting"), FakeTarget(Lookup(True, 7, True))
    run(ledger, target, "TERMINATED")
    assert run(ledger, target, "TERMINATED") == [] and len(ledger.completed) == 1


def test_engine_status_is_queried_by_instance_id_not_mission_id() -> None:
    ledger, target = FakeLedger("intended"), FakeTarget(Lookup(None))
    asked: list[str] = []
    original = reconciler._record
    reconciler._record = lambda _l, _p, d: None  # type: ignore[assignment]
    try:
        reconciler.settle_pass(
            ledger,  # type: ignore[arg-type]
            target,  # type: ignore[arg-type]
            lambda instance: asked.append(instance) or "TERMINATED",
            "org-a",
            "shop",
            "p",
        )
    finally:
        reconciler._record = original
    assert asked == ["org-a__shop__m1"]
