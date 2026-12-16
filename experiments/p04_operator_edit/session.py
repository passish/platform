"""One attributed operator edit applied to one replay through the #121/#119 pipeline (#127).

``EditedReplay.execute`` validates the edit first. A refusal raises ``ValueError``
before the #120 decision, the evaluator, the replayer or the target is touched, so
nothing changes. A validated edit only adds one override to the request. It is
dispatched through the unchanged ``Pipeline`` with a #121 ``Hook`` scoped to the
edited step. Before that step is sent the hook checks that the pending input carries
exactly the validated replacement and the expected revision digest, otherwise it
pauses. When it matches, the hook records the operator's attributable approval, so a
passed attempt is ``assisted`` and the frozen integrated ``admit`` and
``original_failure`` guards refuse it.

The ``EditLog`` binds each edit record to its attempt, run, outcome and whether the
edited step reached the dispatcher. It is separate from the #119 ledger and the
integration ``AttemptBook``; the evaluator's evidence is attested exactly as for an
unedited replay. The frozen #121 ``InterventionKind`` has no edit member, so the
attempt shows ``approved`` with the edit id in the reason; the typed kind
``replace_input`` lives in the edit record. This module has no target vocabulary.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from experiments.p04_discovery.port import Application
from experiments.p04_integration.pipeline import Executed, Held, Pipeline
from experiments.p04_operator_edit.edit import Edit, EditRecord, Operators, Validated, validate
from experiments.p04_replay.evaluation.recorder import Snapshot
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.replay import Request
from experiments.p04_resilient_replay.attempt import (
    Attempt,
    Completion,
    InterventionKind,
    Outcome,
)
from experiments.p04_resilient_replay.hook import Decision, Hook, Pending, Verdict

__all__ = ["EditBinding", "EditLog", "EditedExecution", "EditedReplay", "dispatched", "edit_hook"]


def edit_hook(validated: Validated) -> Hook:
    """A hook on the edited step only: approve as the operator, or pause on mismatch."""
    record = validated.record

    def decide(pending: Pending) -> Decision:
        sent = dict(pending.inputs)
        if pending.digest != record.digest or sent.get(validated.field) != validated.replacement:
            return Decision(Verdict.PAUSE, reason="edited input not dispatched as validated")
        return Decision(
            Verdict.ALLOW,
            record.actor,
            f"operator edit {record.id} ({record.kind})",
            InterventionKind.APPROVED,
        )

    return Hook(record.scope, record.procedure, frozenset({record.step}), decide)


def dispatched(record: EditRecord, attempt: Attempt) -> bool:
    """True when the attempt holds this edit's intervention at the edited step."""
    marker = f"operator edit {record.id} "
    return any(
        i.actor == record.actor and i.step == record.step and i.reason.startswith(marker)
        for i in attempt.interventions
    )


@dataclass(frozen=True, slots=True)
class EditBinding:
    record: EditRecord
    attempt: str
    run: str
    outcome: Outcome
    completion: Completion
    dispatched: bool

    def document(self) -> dict[str, object]:
        return {
            "edit": self.record.document(),
            "attempt": self.attempt,
            "run": self.run,
            "outcome": str(self.outcome),
            "completion": str(self.completion),
            "dispatched": self.dispatched,
        }


@dataclass(slots=True)
class EditLog:
    """Append-only; at most one binding per edit id, attempt id and run id."""

    _bindings: list[EditBinding] = field(default_factory=list)

    def append(self, binding: EditBinding) -> None:
        for existing in self._bindings:
            if binding.record.id == existing.record.id:
                raise ValueError(f"edit {binding.record.id} is already recorded")
            if binding.attempt == existing.attempt or binding.run == existing.run:
                raise ValueError("an attempt carries at most one operator edit")
        self._bindings.append(binding)

    def for_run(self, run_id: str) -> EditBinding | None:
        return next((b for b in self._bindings if b.run == run_id), None)

    def bindings(self) -> tuple[EditBinding, ...]:
        return tuple(self._bindings)

    def __len__(self) -> int:
        return len(self._bindings)


@dataclass(frozen=True, slots=True)
class EditedExecution:
    executed: Executed
    binding: EditBinding


@dataclass(slots=True)
class EditedReplay:
    """Validation of one edit in front of the unchanged integration ``Pipeline``."""

    pipeline: Pipeline
    operators: Operators
    log: EditLog = field(default_factory=EditLog)

    def execute(
        self,
        plan: Plan,
        app: Application,
        request: Request,
        edit: Edit,
        *,
        read: Callable[[], Snapshot],
        wrap: Callable[[Application], Application] | None = None,
    ) -> Held | EditedExecution:
        """Validate, then replay with the edit; a refusal raises and changes nothing."""
        validated = validate(
            edit,
            plan,
            request,
            operators=self.operators,
            knowledge=self.pipeline.layer.replayer.knowledge,
            edit_id=f"edit-{len(self.log) + 1:04d}",
        )
        result = self.pipeline.execute(
            plan, app, validated.request, read=read, hook=edit_hook(validated), wrap=wrap
        )
        if isinstance(result, Held):
            return result
        attempt = result.attempt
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
        return EditedExecution(result, binding)
