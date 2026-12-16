"""Planned replays through sealed orders, and audited admission and promotion (#127, v2).

``PlannedReplay.bind`` registers an evaluator-owned ``PlannedOrder`` in the
``OrderBook`` before replay. ``PlannedReplay.execute`` then accepts exactly that
order's baseline request. Without an edit, the baseline goes through the unchanged
integration ``Pipeline`` with no hook and may be autonomous. With an edit, the
version 2 validation replaces one number or text slot from the baseline. The frozen
version 1 ``edit_hook`` checks the dispatch and records the operator's intervention,
so a passed attempt is assisted. Before dispatch, these are refused and change
nothing:

- an unregistered, altered or reused order, or one bound to another plan;
- a request that is not exactly the order's baseline (an unattributed difference);
- an invalid edit.

``PlannedGate.approve`` and ``PlannedGate.promote`` sit in front of the frozen
``approve_admitted`` and ``IntegratedGate``. The original failure and every
reproduction must have a planned record for exactly that run, with the request the
order produced, and must carry no edit. Legacy attempts with no planned record,
including a raw override sent straight to the pipeline, are refused. This module has
no target vocabulary.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from experiments.p04_clarification.gate import PreReplay
from experiments.p04_discovery.port import Application
from experiments.p04_integration.attempts import fingerprint
from experiments.p04_integration.gate import IntegratedGate, IntegratedPromotion, approve_admitted
from experiments.p04_integration.pipeline import Executed, Held, Pipeline
from experiments.p04_learning.procedures import Procedure
from experiments.p04_operator_edit.edit import Edit, EditRecord, Operators
from experiments.p04_operator_edit.planned import (
    PlannedOrder,
    bind_order,
    check_plan,
    order_seal,
    same_request,
    validate_planned_edit,
)
from experiments.p04_operator_edit.session import EditBinding, EditLog, dispatched, edit_hook
from experiments.p04_promotion.authority import Grants
from experiments.p04_promotion.evidence import Ledger
from experiments.p04_promotion.gate import Approval
from experiments.p04_replay.evaluation.recorder import Snapshot
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.repair import Proposal
from experiments.p04_replay.replay import Request, Run
from experiments.p04_resilient_replay.attempt import Outcome

__all__ = [
    "OrderBook",
    "PlannedExecution",
    "PlannedGate",
    "PlannedRecord",
    "PlannedReplay",
    "audited",
]


@dataclass(frozen=True, slots=True)
class PlannedRecord:
    """What the evaluator knows about one planned run: order, edit and exact run."""

    order: PlannedOrder
    attempt: str
    run: str
    identity: str
    edit: EditRecord | None

    @property
    def assisted(self) -> bool:
        return self.edit is not None

    def document(self) -> dict[str, object]:
        return {
            "order": self.order.id,
            "attempt": self.attempt,
            "run": self.run,
            "edit": None if self.edit is None else self.edit.document(),
        }


@dataclass(slots=True)
class OrderBook:
    """Append-only sealed orders and at most one planned record per order and run."""

    _orders: dict[str, PlannedOrder] = field(default_factory=dict)
    _records: dict[str, PlannedRecord] = field(default_factory=dict)

    def register(self, order: PlannedOrder) -> None:
        if type(order) is not PlannedOrder or order.seal != order_seal(order):
            raise ValueError("order is not a sealed PlannedOrder")
        if order.id in self._orders:
            raise ValueError(f"order {order.id} is already registered")
        if any(
            (o.digest, o.dataset) == (order.digest, order.dataset) for o in self._orders.values()
        ):
            raise ValueError("an order for this revision and dataset is already registered")
        self._orders[order.id] = order

    def registered(self, order: PlannedOrder) -> PlannedOrder:
        stored = self._orders.get(order.id) if type(order) is PlannedOrder else None
        if stored is None or stored != order or order.seal != order_seal(order):
            raise ValueError("order is not the registered sealed order")
        return stored

    def executed(self, order: PlannedOrder) -> bool:
        return any(r.order.id == order.id for r in self._records.values())

    def append(self, record: PlannedRecord) -> None:
        if record.run in self._records or self.executed(record.order):
            raise ValueError("an order or run has at most one planned record")
        self._records[record.run] = record

    def get(self, run_id: str) -> PlannedRecord:
        try:
            return self._records[run_id]
        except KeyError:
            raise LookupError(f"no planned record for {run_id}") from None

    def orders(self) -> tuple[PlannedOrder, ...]:
        return tuple(self._orders.values())

    def records(self) -> tuple[PlannedRecord, ...]:
        return tuple(self._records.values())


@dataclass(frozen=True, slots=True)
class PlannedExecution:
    executed: Executed
    record: PlannedRecord
    binding: EditBinding | None


@dataclass(slots=True)
class PlannedReplay:
    """Sealed planned orders in front of the unchanged integration ``Pipeline``."""

    pipeline: Pipeline
    operators: Operators
    book: OrderBook = field(default_factory=OrderBook)
    log: EditLog = field(default_factory=EditLog)

    def bind(self, plan: Plan, request: Request) -> PlannedOrder:
        order = bind_order(
            plan,
            request,
            knowledge=self.pipeline.layer.replayer.knowledge,
            order_id=f"order-{len(self.book.orders()) + 1:04d}",
        )
        self.book.register(order)
        return order

    def execute(
        self,
        order: PlannedOrder,
        plan: Plan,
        app: Application,
        request: Request,
        *,
        read: Callable[[], Snapshot],
        edit: Edit | None = None,
        wrap: Callable[[Application], Application] | None = None,
    ) -> Held | PlannedExecution:
        """Replay the order's exact baseline, optionally with one validated edit."""
        stored = self.book.registered(order)
        check_plan(stored, plan)
        if self.book.executed(stored):
            raise ValueError(f"order {stored.id} was already executed")
        if not same_request(request, stored.request()):
            raise ValueError("unattributed difference: the request is not the order baseline")
        hook, validated = None, None
        sent = stored.request()
        if edit is not None:
            validated = validate_planned_edit(
                edit,
                stored,
                plan,
                operators=self.operators,
                knowledge=self.pipeline.layer.replayer.knowledge,
                edit_id=f"edit-{len(self.log) + 1:04d}",
            )
            hook, sent = edit_hook(validated), validated.request
        result = self.pipeline.execute(plan, app, sent, read=read, hook=hook, wrap=wrap)
        if isinstance(result, Held):
            return result
        attempt = result.attempt
        binding = None
        if validated is not None:
            binding = EditBinding(
                validated.record,
                attempt.id,
                attempt.run.id,
                attempt.outcome,
                attempt.completion,
                dispatched(validated.record, attempt),
            )
            if attempt.outcome is Outcome.PASSED and not binding.dispatched:
                raise RuntimeError("invariant: a passed edited attempt must carry the edit")
            self.log.append(binding)
        record = PlannedRecord(
            stored,
            attempt.id,
            attempt.run.id,
            fingerprint(attempt.run),
            None if validated is None else validated.record,
        )
        self.book.append(record)
        return PlannedExecution(result, record, binding)


def _audit(book: OrderBook, run: Run, role: str) -> PlannedRecord:
    try:
        record = book.get(run.id)
    except LookupError as error:
        raise ValueError(f"{role} {run.id} has no planned record (unaudited attempt)") from error
    if type(run) is not Run or fingerprint(run) != record.identity:
        raise ValueError(f"{role} {run.id} is not the run its planned record names")
    expected = record.order.request()
    if record.edit is None and not same_request(run.request, expected):
        raise ValueError(f"{role} {run.id} request differs from its order baseline")
    return record


def audited(
    proposal: Proposal, runs: tuple[Run, ...], book: OrderBook
) -> tuple[PlannedRecord, tuple[PlannedRecord, ...]]:
    """Read-only: the original failure and reproductions must be planned and unedited."""
    if not isinstance(runs, tuple) or not runs:
        raise ValueError("promotion needs a tuple of reproduction runs")
    original = _audit(book, proposal.run, "original failure")
    if original.assisted:
        raise ValueError(f"original failure {proposal.run.id} is assisted: operator replace_input")
    records = []
    for run in runs:
        record = _audit(book, run, "reproduction")
        if record.assisted:
            raise ValueError(f"reproduction {run.id} is assisted: operator replace_input")
        records.append(record)
    return original, tuple(records)


@dataclass(slots=True)
class PlannedGate:
    """Planned audit in front of the frozen ``IntegratedGate``; refusals change nothing."""

    integrated: IntegratedGate
    orders: OrderBook

    def approve(
        self,
        reviewer: str,
        proposal: Proposal,
        current: Procedure,
        runs: tuple[Run, ...],
        *,
        ledger: Ledger,
        grants: Grants,
        clarifications: PreReplay,
    ) -> Approval:
        audited(proposal, runs, self.orders)
        return approve_admitted(
            reviewer,
            proposal,
            current,
            runs,
            book=self.integrated.book,
            ledger=ledger,
            grants=grants,
            clarifications=clarifications,
        )

    def promote(
        self,
        proposal: Proposal,
        *,
        current: Procedure,
        runs: tuple[Run, ...],
        approval: Approval | None,
    ) -> IntegratedPromotion:
        audited(proposal, runs, self.orders)
        return self.integrated.promote(proposal, current=current, runs=runs, approval=approval)
