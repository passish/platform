"""Replay a parameterized procedure on fresh data through the visible port (#111).

The replayer sees only what the port renders. It binds slots from the visible page,
checks every original step postcondition, and stops at the first deviation. It refuses
before acting when scope, role, dataset freshness or a pinned decision revision is
wrong. ``failed`` is a business result: every locator resolved but a postcondition did
not hold. ``inconclusive`` is an automation problem: a locator or binding did not
resolve. Cleanup resets the dataset the run used. This module has no target vocabulary.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum

from experiments.p04_discovery.knowledge import Knowledge
from experiments.p04_discovery.learner import effect
from experiments.p04_discovery.limits import Budget, BudgetExhausted
from experiments.p04_discovery.port import (
    Application,
    Control,
    Locator,
    LocatorError,
    Observation,
)
from experiments.p04_learning.claims import Scope
from experiments.p04_replay.plan import Plan, Slot, SlotKind, constraint, parse_locator

__all__ = ["Policy", "Replayer", "Request", "Run", "Status", "StepRecord"]

AUTOMATION = "automation"


class Policy(StrEnum):
    """How values are chosen when no explicit override is given.

    ``demonstrated`` reuses the demonstrated number and the demonstrated position of
    rows and options. ``boundary`` sets each constrained number to its approved bound.
    Neither reads hidden data or the demonstrated row label.
    """

    DEMONSTRATED = "demonstrated"
    BOUNDARY = "boundary"


class Status(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"
    REFUSED = "refused"


@dataclass(frozen=True, slots=True)
class Request:
    scope: Scope
    role: str
    dataset: str
    policy: Policy = Policy.DEMONSTRATED
    overrides: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class StepRecord:
    index: int
    action: str
    locator: str
    inputs: tuple[tuple[str, str], ...]
    expected: str
    observed: str


@dataclass(frozen=True, slots=True)
class Run:
    id: str
    key: str
    goal: str
    revision: int
    digest: str
    request: Request
    release: str
    status: Status
    reason: str
    failed_step: int | None
    steps: tuple[StepRecord, ...]
    bindings: tuple[tuple[str, str], ...]
    decisions: tuple[tuple[str, int], ...]
    cleaned: bool = False

    @property
    def dataset(self) -> str:
        return self.request.dataset

    def record(self) -> dict[str, object]:
        """Plain, JSON-compatible run record for the independent evaluator."""
        return {
            "id": self.id,
            "procedure": self.key,
            "goal": self.goal,
            "revision": self.revision,
            "digest": self.digest,
            "role": self.request.role,
            "dataset": self.dataset,
            "policy": str(self.request.policy),
            "release": self.release,
            "status": str(self.status),
            "reason": self.reason,
            "failed_step": self.failed_step,
            "steps": [
                {
                    "index": s.index,
                    "action": s.action,
                    "locator": s.locator,
                    "inputs": [list(pair) for pair in s.inputs],
                    "expected": s.expected,
                    "observed": s.observed,
                }
                for s in self.steps
            ],
            "bindings": dict(self.bindings),
            "decisions": dict(self.decisions),
            "cleaned": self.cleaned,
        }


class _Unbound(LookupError):
    """A slot could not be bound from the visible page."""


class _Refused(ValueError):
    """A request violates scope, role, freshness or a pinned decision."""


@dataclass(slots=True)
class Replayer:
    """Runs plans for one session. ``seen`` lists datasets discovery already used."""

    knowledge: Knowledge
    seen: frozenset[str]
    runs: list[Run] = field(default_factory=list)

    def run(self, plan: Plan, app: Application, request: Request) -> Run:
        bindings: dict[str, str] = {}
        decisions = tuple((c.subject, c.revision) for c in plan.constraints)
        try:
            self._admit(plan, app, request)
        except _Refused as error:
            return self._store(
                plan, request, "", Status.REFUSED, str(error), None, (), {}, decisions
            )
        observation = app.reset(dataset=request.dataset, role=request.role)
        release = observation.release
        if observation.role != request.role:
            return self._store(
                plan,
                request,
                release,
                Status.REFUSED,
                "signed-in role differs",
                None,
                (),
                {},
                decisions,
            )
        budget = Budget(len(plan.procedure.steps))
        records: list[StepRecord] = []
        overrides = dict(request.overrides)
        for index, step in enumerate(plan.procedure.steps):
            try:
                locator = self._locator(plan, index, observation, overrides, bindings)
                inputs = self._inputs(plan, index, observation, overrides, request, bindings)
            except _Unbound as error:
                return self._store(
                    plan, request, release, Status.INCONCLUSIVE, f"{AUTOMATION}: {error}",
                    index, tuple(records), bindings, decisions,
                )  # fmt: skip
            except _Refused as error:
                return self._store(
                    plan, request, release, Status.REFUSED, str(error),
                    index, tuple(records), bindings, decisions,
                )  # fmt: skip
            try:
                budget.spend()
                after = app.act(locator, dict(inputs))
            except (LocatorError, BudgetExhausted) as error:
                return self._store(
                    plan, request, release, Status.INCONCLUSIVE, f"{AUTOMATION}: {error}",
                    index, tuple(records), bindings, decisions,
                )  # fmt: skip
            kind, destination = effect(observation, after)
            observed = f"{kind}|{destination}"
            records.append(
                StepRecord(index, step.action, str(locator), inputs, step.assertion, observed)
            )
            observation = after
            if observed != step.assertion:
                reason = f"step {index}: expected {step.assertion}, observed {observed}"
                return self._store(
                    plan, request, release, Status.FAILED, reason,
                    index, tuple(records), bindings, decisions,
                )  # fmt: skip
        return self._store(
            plan, request, release, Status.PASSED, "", None, tuple(records), bindings, decisions
        )

    def cleanup(self, app: Application, run: Run) -> Run:
        """Reset the dataset this run used; refused runs touched nothing."""
        if run.status is not Status.REFUSED:
            app.reset(dataset=run.dataset, role=run.request.role)
        cleaned = replace(run, cleaned=True)
        self.runs[self.runs.index(run)] = cleaned
        return cleaned

    # admission ------------------------------------------------------------
    def _admit(self, plan: Plan, app: Application, request: Request) -> None:
        profile = app.profile()
        if request.scope != plan.procedure.scope or request.scope != self.knowledge.scope:
            raise _Refused("scope differs from the procedure scope")
        if request.role != plan.role:
            raise _Refused(f"role {request.role!r} is not the demonstrated role")
        if request.role not in profile.roles:
            raise _Refused(f"role {request.role!r} is not registered")
        if request.dataset in profile.datasets or request.dataset in self.seen:
            raise _Refused(f"dataset {request.dataset!r} is not fresh")
        if any(
            r.digest == plan.digest
            and r.dataset == request.dataset
            and r.status is not Status.REFUSED
            for r in self.runs
        ):
            raise _Refused(f"dataset {request.dataset!r} was already used for this revision")
        for pinned in plan.constraints:
            current = constraint(self.knowledge, pinned.subject)
            if current != pinned:
                raise _Refused(
                    f"stale decision {pinned.subject}: read revision {pinned.revision}, "
                    f"current {current.revision}"
                )
        names = {slot.name for slot in plan.slots}
        overrides = dict(request.overrides)
        unknown = sorted(set(overrides) - names)
        if unknown:
            raise _Refused(f"unknown slots {unknown}")
        for slot in plan.slots:
            if slot.kind is SlotKind.NUMBER:
                value = overrides.get(slot.name) or self._number(plan, slot, request)
                self._check_number(plan, slot, value)

    # binding --------------------------------------------------------------
    def _locator(
        self,
        plan: Plan,
        index: int,
        observation: Observation,
        overrides: Mapping[str, str],
        bindings: dict[str, str],
    ) -> Locator:
        control, label = parse_locator(plan.procedure.steps[index].locator)
        rows = [slot for slot in plan.slots_for(index) if slot.kind is SlotKind.ROW]
        if not rows or control is not Control.ROW:
            return Locator(control, label)
        (slot,) = rows
        visible = [e.label for e in observation.elements if e.control is Control.ROW]
        chosen = overrides.get(slot.name)
        if chosen is None:
            if slot.ordinal is None or slot.ordinal >= len(visible):
                raise _Unbound(f"{slot.name}: no visible row at position {slot.ordinal}")
            chosen = visible[slot.ordinal]
        if chosen not in visible:
            raise _Unbound(f"{slot.name}: row {chosen!r} is not visible")
        bindings[slot.name] = chosen
        return Locator(Control.ROW, chosen)

    def _inputs(
        self,
        plan: Plan,
        index: int,
        observation: Observation,
        overrides: Mapping[str, str],
        request: Request,
        bindings: dict[str, str],
    ) -> tuple[tuple[str, str], ...]:
        values: dict[str, str] = {}
        for slot in plan.slots_for(index):
            if slot.kind is SlotKind.ROW:
                continue
            value = overrides.get(slot.name)
            if value is None:
                value = self._default(plan, slot, observation, request)
            if slot.kind is SlotKind.NUMBER:
                self._check_number(plan, slot, value)
            if slot.kind is SlotKind.CHOICE:
                options = self._options(observation, slot)
                if value not in options:
                    raise _Unbound(f"{slot.name}: option {value!r} is not visible")
            bindings[slot.name] = value
            values[slot.name.split(".", 1)[1]] = value
        return tuple(sorted(values.items()))

    def _default(self, plan: Plan, slot: Slot, observation: Observation, request: Request) -> str:
        if slot.kind is SlotKind.CHOICE:
            options = self._options(observation, slot)
            if slot.ordinal is None or slot.ordinal >= len(options):
                raise _Unbound(f"{slot.name}: no visible option at position {slot.ordinal}")
            return options[slot.ordinal]
        if slot.kind is SlotKind.TEXT:
            return f"{slot.demonstrated} {request.dataset}"
        return self._number(plan, slot, request)

    @staticmethod
    def _number(plan: Plan, slot: Slot, request: Request) -> str:
        if request.policy is Policy.BOUNDARY:
            for pinned in plan.constraints:
                if pinned.subject == slot.field and pinned.value is not None:
                    return str(pinned.value)
        return slot.demonstrated

    @staticmethod
    def _options(observation: Observation, slot: Slot) -> tuple[str, ...]:
        name = slot.name.split(".", 1)[1]
        for element in observation.elements:
            if element.control is Control.FIELD and element.name == name:
                return element.options
        raise _Unbound(f"{slot.name}: field is not visible")

    @staticmethod
    def _check_number(plan: Plan, slot: Slot, value: str) -> None:
        if not value.lstrip("-").isdigit():
            raise _Refused(f"{slot.name}: {value!r} is not a number")
        for pinned in plan.constraints:
            if pinned.subject == slot.field and not pinned.allows(int(value)):
                raise _Refused(
                    f"{slot.name}: {value} violates approved {pinned.bound} {pinned.value} "
                    f"(decision revision {pinned.revision})"
                )

    # ledger ---------------------------------------------------------------
    def _store(
        self,
        plan: Plan,
        request: Request,
        release: str,
        status: Status,
        reason: str,
        failed: int | None,
        steps: tuple[StepRecord, ...],
        bindings: Mapping[str, str],
        decisions: tuple[tuple[str, int], ...],
    ) -> Run:
        run = Run(
            id=f"run-{len(self.runs) + 1:04d}",
            key=plan.procedure.key,
            goal=plan.procedure.steps[-1].action,
            revision=plan.procedure.revision,
            digest=plan.digest,
            request=request,
            release=release,
            status=status,
            reason=reason,
            failed_step=failed,
            steps=steps,
            bindings=tuple(sorted(bindings.items())),
            decisions=decisions,
        )
        self.runs.append(run)
        return run
