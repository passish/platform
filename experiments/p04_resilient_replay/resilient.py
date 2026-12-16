"""Resilient replay: an additive layer over the frozen #111 replayer (#121).

``ResilientReplayer.run`` gives the #111 ``Replayer`` a journaling port, so every
interaction has an intent entry before the target is called. It adds three things
the #111 replayer does not do:

- a pause or an interruption still yields a stored attempt and a #111 run in the
  replayer's own ledger, with outcome, stop reason, actor, delivery and cleanup;
- a scoped hook may pause a step or let a named human approve or perform it, and
  any such intervention makes a passed attempt assisted rather than autonomous;
- registered starting-record requirements are checked on fresh data before any
  interaction, through an evaluator-owned inspector.

Admission, binding, postconditions and freshness are still decided by the unchanged
#111 replayer. This module has no target vocabulary.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from experiments.p04_discovery.port import Application
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.replay import Replayer, Request, Run, Status
from experiments.p04_resilient_replay.attempt import (
    AUTOMATION,
    Attempt,
    Cleanup,
    Delivery,
    Intervention,
    Outcome,
)
from experiments.p04_resilient_replay.hook import Hook
from experiments.p04_resilient_replay.journal import Dispatcher, Journal, Paused, delivery
from experiments.p04_resilient_replay.mapping import step_records, stopped_run
from experiments.p04_resilient_replay.preconditions import Inspector, Requirement, unmet

__all__ = ["ResilientReplayer"]

_OUTCOME = {
    Status.PASSED: Outcome.PASSED,
    Status.FAILED: Outcome.FAILED,
    Status.INCONCLUSIVE: Outcome.INCONCLUSIVE,
    Status.REFUSED: Outcome.REFUSED,
}


@dataclass(slots=True)
class ResilientReplayer:
    """Wraps one #111 replayer; every attempt also appears in its run ledger."""

    replayer: Replayer
    journal: Journal = field(default_factory=Journal)
    attempts: list[Attempt] = field(default_factory=list)

    def run(
        self,
        plan: Plan,
        app: Application,
        request: Request,
        *,
        hook: Hook | None = None,
        requirements: Sequence[Requirement] = (),
        inspector: Inspector | None = None,
        cleanup: bool = True,
    ) -> Attempt:
        attempt = f"attempt-{len(self.attempts) + 1:04d}"
        if hook is not None and (hook.scope != request.scope or hook.key != plan.procedure.key):
            reason = "hook names another scope or procedure"
            return self._stopped(attempt, plan, request, Outcome.REFUSED, reason)
        if requirements and self._fresh(app, request):
            if inspector is None:
                raise ValueError("requirements need an evaluator-owned inspector")
            missing = unmet(requirements, inspector.inspect(request.dataset, request.role))
            if missing:
                return self._stopped(
                    attempt, plan, request, Outcome.PRECONDITION_UNMET, "; ".join(missing), missing
                )
        dispatcher = Dispatcher(app, self.journal, attempt, plan, request, hook)
        try:
            run = self.replayer.run(plan, dispatcher, request)
        except Paused as pause:
            return self._interrupted(
                attempt, plan, request, dispatcher, Outcome.PAUSED, str(pause), app, cleanup
            )
        except Exception as error:  # noqa: BLE001 - any failure becomes a stored record
            reason = f"{type(error).__name__}: {error}"
            return self._interrupted(
                attempt, plan, request, dispatcher, Outcome.INTERRUPTED, reason, app, cleanup
            )
        except BaseException as error:
            reason = f"{type(error).__name__}: {error}"
            self._interrupted(
                attempt, plan, request, dispatcher, Outcome.INTERRUPTED, reason, app, False
            )
            raise
        state = Cleanup.SKIPPED
        if run.status is Status.REFUSED:
            state = Cleanup.NOT_NEEDED
        elif cleanup:
            run, state = self._cleanup(app, run)
        return self._store(
            attempt, run, _OUTCOME[run.status], run.reason, state, dispatcher.interventions
        )

    # helpers ----------------------------------------------------------------
    def _fresh(self, app: Application, request: Request) -> bool:
        """Mirror of the #111 freshness rule; non-fresh data is left to #111 to refuse."""
        return (
            request.dataset not in app.profile().datasets
            and request.dataset not in self.replayer.seen
        )

    def _cleanup(self, app: Application, run: Run) -> tuple[Run, Cleanup]:
        try:
            return self.replayer.cleanup(app, run), Cleanup.CLEANED
        except Exception:  # noqa: BLE001 - recorded as a failed cleanup
            return run, Cleanup.FAILED

    def _interrupted(
        self,
        attempt: str,
        plan: Plan,
        request: Request,
        dispatcher: Dispatcher,
        outcome: Outcome,
        reason: str,
        app: Application,
        cleanup: bool,
    ) -> Attempt:
        entries = self.journal.of(attempt)
        steps = step_records(plan, dispatcher.start, dispatcher.observations, entries)
        run = stopped_run(
            id=self._next_id(),
            plan=plan,
            request=request,
            release=dispatcher.release,
            outcome=outcome,
            reason=reason,
            failed_step=dispatcher.step if dispatcher.start is not None else None,
            steps=steps,
            dispatches=entries,
        )
        self.replayer.runs.append(run)
        state = Cleanup.SKIPPED
        if run.status is Status.REFUSED:
            state = Cleanup.NOT_NEEDED
        elif cleanup:
            run, state = self._cleanup(app, run)
        return self._store(attempt, run, outcome, reason, state, dispatcher.interventions)

    def _stopped(
        self,
        attempt: str,
        plan: Plan,
        request: Request,
        outcome: Outcome,
        reason: str,
        missing: tuple[str, ...] = (),
    ) -> Attempt:
        """Store an attempt stopped before the target was touched."""
        if outcome is Outcome.REFUSED:
            run = Run(
                id=self._next_id(),
                key=plan.procedure.key,
                goal=plan.procedure.steps[-1].action,
                revision=plan.procedure.revision,
                digest=plan.digest,
                request=request,
                release="",
                status=Status.REFUSED,
                reason=reason,
                failed_step=None,
                steps=(),
                bindings=(),
                decisions=tuple((c.subject, c.revision) for c in plan.constraints),
            )
        else:
            run = stopped_run(
                id=self._next_id(),
                plan=plan,
                request=request,
                release="",
                outcome=outcome,
                reason=reason,
                failed_step=None,
                steps=(),
                dispatches=(),
            )
        self.replayer.runs.append(run)
        return self._store(attempt, run, outcome, reason, Cleanup.NOT_NEEDED, (), missing)

    def _next_id(self) -> str:
        """Same id grammar as the #111 ledger, so ids stay unique within it."""
        return f"run-{len(self.replayer.runs) + 1:04d}"

    def _store(
        self,
        attempt: str,
        run: Run,
        outcome: Outcome,
        reason: str,
        cleanup: Cleanup,
        interventions: Sequence[Intervention],
        missing: tuple[str, ...] = (),
    ) -> Attempt:
        entries = self.journal.of(attempt)
        record = Attempt(
            id=attempt,
            run=run,
            outcome=outcome,
            stop_reason=reason,
            actor=AUTOMATION,
            delivery=delivery(entries) if entries else Delivery.NONE,
            cleanup=cleanup,
            dispatches=entries,
            interventions=tuple(interventions),
            unmet=missing,
        )
        self.attempts.append(record)
        return record
