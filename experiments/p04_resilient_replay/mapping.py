"""Explicit mappers between attempts, #111 runs and plain records (#121).

``stopped_run`` builds a #111 ``Run`` for an attempt the #111 replayer could not
store: a pause, an interruption or an unmet precondition. Status mapping is fixed:
nothing dispatched maps to ``refused``; anything dispatched maps to ``inconclusive``
with a reason prefix that #111 ``diagnose`` never treats as an automation failure.
``record`` adds a ``resilience`` object to the unchanged #111 record, and
``parse_resilience`` validates that object back into typed values.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from experiments.p04_discovery.learner import effect
from experiments.p04_discovery.port import Observation
from experiments.p04_replay.plan import Plan, SlotKind
from experiments.p04_replay.replay import Request, Run, Status, StepRecord
from experiments.p04_resilient_replay.attempt import (
    Attempt,
    Cleanup,
    Completion,
    Delivery,
    Dispatch,
    Intervention,
    InterventionKind,
    Outcome,
    Phase,
)

__all__ = [
    "Resilience",
    "parse_resilience",
    "record",
    "run_status",
    "step_records",
    "stopped_run",
]


def run_status(outcome: Outcome, dispatched: bool) -> Status:
    """The #111 status that represents an outcome #111 cannot name."""
    match outcome:
        case Outcome.PASSED:
            return Status.PASSED
        case Outcome.FAILED:
            return Status.FAILED
        case Outcome.REFUSED | Outcome.PRECONDITION_UNMET:
            return Status.REFUSED
        case Outcome.INCONCLUSIVE:
            return Status.INCONCLUSIVE
        case Outcome.PAUSED | Outcome.INTERRUPTED:
            return Status.INCONCLUSIVE if dispatched else Status.REFUSED


def step_records(
    plan: Plan,
    start: Observation | None,
    observations: Sequence[Observation],
    dispatches: Sequence[Dispatch],
) -> tuple[StepRecord, ...]:
    """#111 step records for the dispatches that returned, in step order."""
    returned = [d for d in dispatches if d.phase is Phase.RETURNED]
    if start is None or len(returned) != len(observations):
        raise ValueError("returned dispatches and observations differ")
    steps: list[StepRecord] = []
    before = start
    for entry, after in zip(returned, observations, strict=True):
        kind, destination = effect(before, after)
        expected = plan.procedure.steps[entry.step].assertion
        steps.append(
            StepRecord(
                entry.step,
                entry.action,
                entry.locator,
                entry.inputs,
                expected,
                f"{kind}|{destination}",
            )
        )
        before = after
    return tuple(steps)


def _bindings(plan: Plan, dispatches: Sequence[Dispatch]) -> tuple[tuple[str, str], ...]:
    found: dict[str, str] = {}
    for entry in dispatches:
        if entry.phase is not Phase.INTENT:
            continue
        inputs = dict(entry.inputs)
        for slot in plan.slots_for(entry.step):
            if slot.kind is SlotKind.ROW:
                found[slot.name] = entry.locator.partition(":")[2]
            elif (value := inputs.get(slot.name.split(".", 1)[1])) is not None:
                found[slot.name] = value
    return tuple(sorted(found.items()))


def stopped_run(
    *,
    id: str,
    plan: Plan,
    request: Request,
    release: str,
    outcome: Outcome,
    reason: str,
    failed_step: int | None,
    steps: tuple[StepRecord, ...],
    dispatches: Sequence[Dispatch],
) -> Run:
    if outcome in (Outcome.PASSED, Outcome.FAILED, Outcome.INCONCLUSIVE, Outcome.REFUSED):
        raise ValueError(f"{outcome} runs are stored by the #111 replayer")
    dispatched = any(d.phase is Phase.INTENT for d in dispatches)
    return Run(
        id=id,
        key=plan.procedure.key,
        goal=plan.procedure.steps[-1].action,
        revision=plan.procedure.revision,
        digest=plan.digest,
        request=request,
        release=release,
        status=run_status(outcome, dispatched),
        reason=f"{outcome}: {reason}",
        failed_step=failed_step,
        steps=steps,
        bindings=_bindings(plan, dispatches),
        decisions=tuple((c.subject, c.revision) for c in plan.constraints),
    )


def record(attempt: Attempt) -> dict[str, object]:
    """The unchanged #111 run record plus an explicit ``resilience`` object."""
    body = attempt.run.record()
    body["resilience"] = {
        "attempt": attempt.id,
        "outcome": str(attempt.outcome),
        "stop_reason": attempt.stop_reason,
        "actor": attempt.actor,
        "delivery": str(attempt.delivery),
        "cleanup": str(attempt.cleanup),
        "completion": str(attempt.completion),
        "unmet": list(attempt.unmet),
        "interventions": [
            {"actor": i.actor, "step": i.step, "kind": str(i.kind), "reason": i.reason}
            for i in attempt.interventions
        ],
        "dispatches": [
            {
                "sequence": d.sequence,
                "phase": str(d.phase),
                "step": d.step,
                "locator": d.locator,
                "actor": d.actor,
                "detail": d.detail,
            }
            for d in attempt.dispatches
        ],
    }
    return body


@dataclass(frozen=True, slots=True)
class Resilience:
    attempt: str
    outcome: Outcome
    stop_reason: str
    actor: str
    delivery: Delivery
    cleanup: Cleanup
    completion: Completion
    unmet: tuple[str, ...]
    interventions: tuple[Intervention, ...]
    phases: tuple[tuple[int, Phase], ...]


def _str(data: Mapping[str, object], name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    return value


def _int(data: Mapping[str, object], name: str) -> int:
    value = data.get(name)
    if type(value) is not int:
        raise ValueError(f"{name} must be an integer")
    return value


def _objects(data: Mapping[str, object], name: str) -> list[Mapping[str, object]]:
    value = data.get(name)
    if not isinstance(value, list) or not all(isinstance(item, Mapping) for item in value):
        raise ValueError(f"{name} must be a list of objects")
    return list(value)


def parse_resilience(data: Mapping[str, object]) -> Resilience:
    """Validate a record's ``resilience`` object; raises ``ValueError`` when malformed."""
    unmet = data.get("unmet")
    if not isinstance(unmet, list) or not all(isinstance(item, str) for item in unmet):
        raise ValueError("unmet must be a list of strings")
    parsed = Resilience(
        attempt=_str(data, "attempt"),
        outcome=Outcome(_str(data, "outcome")),
        stop_reason=_str(data, "stop_reason"),
        actor=_str(data, "actor"),
        delivery=Delivery(_str(data, "delivery")),
        cleanup=Cleanup(_str(data, "cleanup")),
        completion=Completion(_str(data, "completion")),
        unmet=tuple(unmet),
        interventions=tuple(
            Intervention(
                _str(item, "actor"),
                _int(item, "step"),
                InterventionKind(_str(item, "kind")),
                _str(item, "reason"),
            )
            for item in _objects(data, "interventions")
        ),
        phases=tuple(
            (_int(item, "sequence"), Phase(_str(item, "phase")))
            for item in _objects(data, "dispatches")
        ),
    )
    expected = (
        Completion.INCOMPLETE
        if parsed.outcome is not Outcome.PASSED
        else Completion.ASSISTED
        if parsed.interventions
        else Completion.AUTONOMOUS
    )
    if parsed.completion is not expected:
        raise ValueError(f"completion {parsed.completion} contradicts the interventions")
    return parsed
