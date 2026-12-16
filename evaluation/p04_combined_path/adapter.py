"""Evaluator-owned ``EffectEvidence`` adapter for the combined path (#138).

The combined path injects this adapter through its seam and never imports it. At
dispatch, ``instrument`` places the evaluator's own ``Observer``, ``Recorder`` and the
#136 ``Witness`` below the pipeline's recorder, exactly as the #136 contract 2 harness
does. The replayer and the learner never see them.

``assess`` reads only the evaluator's records of one run:

- for a #136 template action (H-CAN, H-REG, S-ADD), the #136 contract 2 ``classify``
  over the adapter's own observations; only ``effect_confirmed`` confirms;
- for any other action that the injected expectations cover, the evaluator's own
  recorded #111 verification (sealed verdict ``verified``, status passed and every
  check true) and its own role observation (every target-reported role equals the
  requested and the plan role);
- for an uncovered action, nothing is confirmed (``Basis.NONE``).

The assessment is bound to the run id, the attempt's seal, the plan snapshot digest
fixed at dispatch, the fingerprint of the first records the adapter observed and a
SHA-256 over all its observations. ``commit`` gives that same digest once, when
dispatch completes, so the system can bind it before any assessment is requested.
The observations themselves stay in this adapter. No case answer, expected outcome or caller flag is
read. This package is evaluator-side; no system module imports it.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from evaluation.p04_effect_integration.classify import RULES, Observed, Outcome, Template, classify
from evaluation.p04_effect_integration.observe import Response, Witness
from experiments.p04_combined_path.seam import (
    Assessment,
    Basis,
    Confirmation,
    ObservationCommitment,
    Regression,
    Rejection,
    RoleMatch,
)
from experiments.p04_discovery.port import Application
from experiments.p04_integration.attempts import AttemptRecord
from experiments.p04_operator_edit.snapshot import plan_snapshot, snapshot_digest
from experiments.p04_promotion.evidence import EvidenceRecord, Observer, Seen, Verdict
from experiments.p04_promotion.gate import Order, order_for
from experiments.p04_replay.evaluation.expectations import Expectation
from experiments.p04_replay.evaluation.recorder import Event, Recorder, Snapshot, fingerprint
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.replay import Request

__all__ = ["OUTCOMES", "EffectAdapter"]

Values = tuple[RoleMatch, Rejection, Regression, Confirmation]

# #136 contract 2 outcome -> (role, rejection, regression, effect); complete by check below
OUTCOMES: Mapping[Outcome, Values] = {
    Outcome.EFFECT_CONFIRMED: (
        RoleMatch.MATCHED, Rejection.NONE, Regression.NONE, Confirmation.CONFIRMED),
    Outcome.ROLE_REFUSED: (
        RoleMatch.OTHER_ROLE, Rejection.NONE, Regression.NONE, Confirmation.NOT_CONFIRMED),
    Outcome.ROLE_UNAUTHORIZED: (
        RoleMatch.OTHER_ROLE, Rejection.NONE, Regression.UNKNOWN, Confirmation.NOT_CONFIRMED),
    Outcome.INPUT_REJECTED: (
        RoleMatch.MATCHED, Rejection.VISIBLE, Regression.NONE, Confirmation.NOT_CONFIRMED),
    Outcome.NOT_DISPATCHED: (
        RoleMatch.MATCHED, Rejection.UNKNOWN, Regression.NONE, Confirmation.NOT_CONFIRMED),
    Outcome.EFFECT_MISSING: (
        RoleMatch.MATCHED, Rejection.SILENT, Regression.NONE, Confirmation.NOT_CONFIRMED),
    Outcome.EFFECT_WRONG: (
        RoleMatch.MATCHED, Rejection.NONE, Regression.OBSERVED, Confirmation.NOT_CONFIRMED),
    Outcome.UNEXPECTED_WRITE: (
        RoleMatch.MATCHED, Rejection.NONE, Regression.OBSERVED, Confirmation.NOT_CONFIRMED),
    Outcome.EVIDENCE_MISSING: (
        RoleMatch.UNKNOWN, Rejection.UNKNOWN, Regression.UNKNOWN, Confirmation.UNKNOWN),
    Outcome.EVIDENCE_CONTRADICTORY: (
        RoleMatch.UNKNOWN, Rejection.UNKNOWN, Regression.UNKNOWN, Confirmation.UNKNOWN),
}  # fmt: skip
if set(OUTCOMES) != set(Outcome):  # pragma: no cover - import-time completeness check
    raise RuntimeError("every #136 outcome needs a seam mapping")

_TEMPLATES: Mapping[str, Template] = {rule.action: t for t, rule in RULES.items()}


@dataclass(frozen=True, slots=True)
class _Instruments:
    plan: str
    order: Order
    final_locator: str
    requested_role: str
    witness: Witness
    recorder: Recorder
    observer: Observer


@dataclass(frozen=True, slots=True)
class _Observed:
    held: _Instruments
    events: tuple[Event, ...]
    seen: tuple[Seen, ...]
    responses: tuple[Response, ...]
    initial: str
    digest: str


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


class EffectAdapter:
    """Implements ``EffectEvidence`` from evaluator-owned observations only."""

    def __init__(self, expectations: Mapping[str, Expectation]) -> None:
        self._expectations = expectations
        self._runs: dict[tuple[str, str], _Instruments] = {}

    def instrument(
        self, plan: Plan, request: Request, app: Application, read: Callable[[], Snapshot]
    ) -> Application:
        witness = Witness(app)
        recorder = Recorder(witness, read)
        observer = Observer(recorder)
        key = (plan.digest, request.dataset)
        held = self._runs.get(key)
        if held is not None and (held.recorder.events or held.witness.responses):
            # instruments that observed a run are never replaced; a second dispatch of the
            # same revision and dataset is observed on throwaway instruments only
            return observer
        self._runs[key] = _Instruments(
            snapshot_digest(plan_snapshot(plan)),
            order_for(plan, request.dataset),
            plan.procedure.steps[-1].locator,
            request.role,
            witness,
            recorder,
            observer,
        )
        return observer

    def _observed(self, evidence: EvidenceRecord) -> _Observed | None:
        held = self._runs.get((evidence.digest, evidence.dataset))
        if held is None:
            return None
        dataset = evidence.dataset
        events = tuple(e for e in held.recorder.events if e.dataset == dataset)
        seen = tuple(s for s in held.observer.seen if s.dataset == dataset)
        responses = held.witness.of(dataset)
        resets = [e for e in events if e.kind == "reset"]
        digest = _digest(
            [[dataclasses.asdict(item) for item in group] for group in (events, seen, responses)]
        )
        initial = fingerprint(resets[0].after) if resets else ""
        return _Observed(held, events, seen, responses, initial, digest)

    def commit(
        self, record: AttemptRecord, evidence: EvidenceRecord
    ) -> ObservationCommitment | None:
        """The digest of this run's observations, taken when dispatch completes."""
        observed = self._observed(evidence)
        if observed is None:
            return None
        return ObservationCommitment(
            run=record.run.id,
            seal=record.seal,
            plan=observed.held.plan,
            initial=observed.initial,
            observations=observed.digest,
        )

    def assess(self, record: AttemptRecord, evidence: EvidenceRecord) -> Assessment | None:
        observed = self._observed(evidence)
        if observed is None:
            return None
        held, dataset = observed.held, evidence.dataset
        events, seen, responses = observed.events, observed.seen, observed.responses
        goal = record.run.goal
        template = _TEMPLATES.get(goal)
        detail = ""
        if template is not None:
            # the #136 classifier input is kept apart from this adapter's own observations,
            # whose initial fingerprint and digest the assessment carries (1.1 fix)
            facts = Observed(template, held.requested_role, held.order.role, dataset,
                             held.final_locator, events, seen, responses)  # fmt: skip
            outcome = classify(facts).outcome
            basis, values, detail = Basis.TEMPLATE, OUTCOMES[outcome], str(outcome)
        elif goal in self._expectations:
            basis, values = Basis.RECORDED, self._recorded(held, seen, evidence)
        else:
            basis = Basis.NONE
            values = (RoleMatch.UNKNOWN, Rejection.UNKNOWN, Regression.UNKNOWN,
                      Confirmation.UNKNOWN)  # fmt: skip
        role, rejection, regression, effect = values
        return Assessment(
            run=record.run.id,
            seal=record.seal,
            plan=held.plan,
            initial=observed.initial,
            observations=observed.digest,
            verdict=evidence.verdict,
            basis=basis,
            role=role,
            rejection=rejection,
            regression=regression,
            effect=effect,
            detail=detail,
        )

    @staticmethod
    def _recorded(held: _Instruments, seen: tuple[object, ...], evidence: EvidenceRecord) -> Values:
        roles = {getattr(s, "role", None) for s in seen}
        if not roles:
            role = RoleMatch.UNKNOWN
        elif roles == {held.requested_role} and held.requested_role == held.order.role:
            role = RoleMatch.MATCHED
        else:
            role = RoleMatch.OTHER_ROLE
        confirmed = (
            evidence.verdict is Verdict.VERIFIED
            and evidence.status == "passed"
            and bool(evidence.checks)
            and all(ok for _, ok in evidence.checks)
        )
        effect = Confirmation.CONFIRMED if confirmed else Confirmation.NOT_CONFIRMED
        rejection = Rejection.NONE if confirmed else Rejection.UNKNOWN
        regression = Regression.NONE if evidence.check("single_write") else Regression.OBSERVED
        return role, rejection, regression, effect
