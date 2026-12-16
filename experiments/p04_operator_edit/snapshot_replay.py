"""Planned replay bound to an exact plan snapshot, and its audited gate (#127, version 3).

``SnapshotReplay.bind`` takes a strict ``plan_snapshot`` first, so a plan with
lookalike types is refused before any order is registered. It then binds the order
through the unchanged version 2 ``PlannedReplay`` and stores a ``PlanBinding``: the
order id, the snapshot and its SHA-256. ``SnapshotReplay.execute`` refuses these
before the version 2 entry point, the evaluator or the target is reached:

- an order that was not bound here;
- a plan whose snapshot differs from the bound one in slots, defaults, ordinals,
  constraints, pins, release, demonstration dataset or procedure;
- a request that is not exactly the order's baseline under ``same_typed_request``.

A refusal consumes nothing, so the same order can still run once with the bound
plan. Each run that passes the checks is recorded with its binding.

``SnapshotGate`` sits in front of the version 2 ``PlannedGate``. The original failure
must have run here with a snapshot equal to ``proposal.plan``. Every reproduction
must have run here with a snapshot equal to ``proposal.candidate``. All version 2,
integration, #119 and #111 checks still apply. This module has no target vocabulary.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from experiments.p04_clarification.gate import PreReplay
from experiments.p04_discovery.port import Application
from experiments.p04_integration.gate import IntegratedPromotion
from experiments.p04_integration.pipeline import Held
from experiments.p04_learning.procedures import Procedure
from experiments.p04_operator_edit.edit import Edit
from experiments.p04_operator_edit.planned import PlannedOrder
from experiments.p04_operator_edit.planned_replay import (
    PlannedExecution,
    PlannedGate,
    PlannedReplay,
)
from experiments.p04_operator_edit.snapshot import (
    plan_snapshot,
    same_typed_request,
    snapshot_differences,
    snapshot_digest,
)
from experiments.p04_promotion.authority import Grants
from experiments.p04_promotion.evidence import Ledger
from experiments.p04_promotion.gate import Approval
from experiments.p04_replay.evaluation.recorder import Snapshot
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.repair import Proposal
from experiments.p04_replay.replay import Request, Run

__all__ = ["PlanBinding", "SnapshotGate", "SnapshotReplay", "verified_runs"]


@dataclass(frozen=True, slots=True)
class PlanBinding:
    order: str
    digest: str
    snapshot: str

    def document(self) -> dict[str, object]:
        return {"order": self.order, "plan_snapshot_sha256": self.digest}


@dataclass(slots=True)
class SnapshotReplay:
    """Exact plan snapshots in front of the unchanged version 2 ``PlannedReplay``."""

    planned: PlannedReplay
    _bindings: dict[str, PlanBinding] = field(default_factory=dict)
    _runs: dict[str, PlanBinding] = field(default_factory=dict)

    def bind(self, plan: Plan, request: Request) -> PlannedOrder:
        snapshot = plan_snapshot(plan)
        order = self.planned.bind(plan, request)
        self._bindings[order.id] = PlanBinding(order.id, snapshot_digest(snapshot), snapshot)
        return order

    def binding(self, order: PlannedOrder) -> PlanBinding:
        binding = self._bindings.get(order.id) if type(order) is PlannedOrder else None
        if binding is None:
            raise ValueError("order was not bound with a plan snapshot")
        return binding

    def check(self, order: PlannedOrder, plan: Plan, request: Request) -> PlanBinding:
        """Read-only pre-dispatch checks; raises ``ValueError`` naming fields, not values."""
        binding = self.binding(order)
        stored = self.planned.book.registered(order)
        current = plan_snapshot(plan)
        if current != binding.snapshot:
            fields = snapshot_differences(binding.snapshot, current)
            raise ValueError(f"plan differs from the bound plan snapshot: {fields}")
        if not same_typed_request(request, stored.request()):
            raise ValueError("unattributed difference: the request is not the order baseline")
        return binding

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
        binding = self.check(order, plan, request)
        result = self.planned.execute(order, plan, app, request, read=read, edit=edit, wrap=wrap)
        if isinstance(result, PlannedExecution):
            self._runs[result.record.run] = binding
        return result

    def run_binding(self, run_id: str) -> PlanBinding | None:
        return self._runs.get(run_id)

    def bindings(self) -> tuple[PlanBinding, ...]:
        return tuple(self._bindings.values())


def verified_runs(proposal: Proposal, runs: tuple[Run, ...], replay: SnapshotReplay) -> None:
    """Read-only: every run went through ``SnapshotReplay`` with the proposal's plans."""
    if not isinstance(runs, tuple) or not runs:
        raise ValueError("promotion needs a tuple of reproduction runs")
    checks = [("original failure", proposal.run, proposal.plan)]
    checks += [("reproduction", run, proposal.candidate) for run in runs]
    for role, run, plan in checks:
        binding = replay.run_binding(run.id)
        if binding is None:
            raise ValueError(f"{role} {run.id} did not run through a bound plan snapshot")
        if binding.snapshot != plan_snapshot(plan):
            raise ValueError(f"{role} {run.id} ran with another plan snapshot")


@dataclass(slots=True)
class SnapshotGate:
    """Snapshot audit in front of the version 2 ``PlannedGate``; refusals change nothing."""

    planned: PlannedGate
    replay: SnapshotReplay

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
        verified_runs(proposal, runs, self.replay)
        return self.planned.approve(
            reviewer,
            proposal,
            current,
            runs,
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
        verified_runs(proposal, runs, self.replay)
        return self.planned.promote(proposal, current=current, runs=runs, approval=approval)
