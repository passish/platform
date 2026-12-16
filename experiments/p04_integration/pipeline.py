"""One replay through #120, #121 and the #119 evaluator, in that order.

``Pipeline.execute`` first asks the #120 ``PreReplay`` gate. On ``pause`` or ``refuse``
it returns ``Held`` before the evaluator reads any reference data, so the target is
neither reset nor acted on and no attempt, run or evidence is created. On ``proceed``
the evaluator wraps the target in its own ``Observer`` and ``Recorder``, fixes the
#119 ``Order`` from the plan, and only then hands the wrapped port to the #121
``ResilientReplayer``. After the attempt the evaluator attests the run from its own
observations, seals the record in the #119 ``Ledger`` and binds the attempt to it in
the ``AttemptBook``. The replayer never sees the ledger or the book.

This module has no target vocabulary. The caller supplies ``read``, the evaluator's
white-box reader of target records.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from experiments.p04_clarification.gate import Gate, PreReplay, ReplayDecision
from experiments.p04_discovery.port import Application
from experiments.p04_integration.attempts import AttemptBook, AttemptRecord, bind
from experiments.p04_promotion.evidence import EvidenceRecord, Ledger, Observer, attest
from experiments.p04_promotion.gate import order_for
from experiments.p04_replay.evaluation.expectations import EXPECTATIONS, Expectation
from experiments.p04_replay.evaluation.recorder import Recorder, Snapshot
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.replay import Request
from experiments.p04_resilient_replay.attempt import Attempt
from experiments.p04_resilient_replay.hook import Hook
from experiments.p04_resilient_replay.preconditions import Inspector, Requirement
from experiments.p04_resilient_replay.resilient import ResilientReplayer

__all__ = ["Executed", "Held", "Pipeline"]


@dataclass(frozen=True, slots=True)
class Held:
    """#120 paused or refused the plan; nothing reached the target."""

    decision: ReplayDecision


@dataclass(frozen=True, slots=True)
class Executed:
    decision: ReplayDecision
    attempt: Attempt
    evidence: EvidenceRecord
    record: AttemptRecord


@dataclass(slots=True)
class Pipeline:
    """Clarification first, then resilient replay, then sealed evaluator evidence."""

    clarifications: PreReplay
    layer: ResilientReplayer
    ledger: Ledger
    book: AttemptBook
    expectations: Mapping[str, Expectation] = field(default_factory=lambda: EXPECTATIONS)

    def execute(
        self,
        plan: Plan,
        app: Application,
        request: Request,
        *,
        read: Callable[[], Snapshot],
        hook: Hook | None = None,
        requirements: Sequence[Requirement] = (),
        inspector: Inspector | None = None,
        wrap: Callable[[Application], Application] | None = None,
    ) -> Held | Executed:
        """Run one plan, or hold it with no target interaction.

        ``wrap`` places a port wrapper (for example a fault double) between the
        evaluator's recorder and the replayer, as the #121 harness does.
        """
        decision = self.clarifications.decide(plan, request)
        if decision.gate is not Gate.PROCEED:
            return Held(decision)
        observer = Observer(app)
        recorder = Recorder(observer, read)
        references = recorder.references()
        mark, seen = recorder.mark(), observer.mark()
        order = order_for(plan, request.dataset)
        port: Application = wrap(recorder) if wrap else recorder
        attempt = self.layer.run(
            plan, port, request, hook=hook, requirements=requirements, inspector=inspector
        )
        events = recorder.since(mark)
        evidence = attest(
            order,
            attempt.run.record(),
            events,
            observer.since(seen),
            references,
            self.expectations,
        )
        # bind first, so a mismatch raises before anything is stored
        record = bind(attempt, decision, events, evidence, "unsealed")
        record = replace(record, seal=self.ledger.append(evidence))
        self.book.append(record)
        return Executed(decision, attempt, evidence, record)
