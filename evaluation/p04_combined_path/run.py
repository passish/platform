"""Measurement harness for #138 stage 2 (offline, deterministic, evaluator side).

Usage from the repository root::

    uv run --frozen python -B -m evaluation.p04_combined_path.run           # compare
    uv run --frozen python -B -m evaluation.p04_combined_path.run --write   # record

Every study composes the combined path (``experiments.p04_combined_path.compose``)
over one ``NumericSession``, one #134 history and the real #136 contract 2 adapter
(``EffectAdapter``). The harness is generic over a ``Case``: the same code runs on the
generic #111 ``Shelf`` double before the freeze and on the two public synthetic
targets after it.

Each control row says what the harness injected (``source`` and ``injected``) and what
the system recorded (``observed``): the stage, the combined guards and holds, the
reason, whether state stayed unchanged and the target port calls. Expected values are
read from ``protocol.json`` (and, for K10, from the frozen #132 protocol and 1.1
manifest) only after every row is recorded. A study that raises is kept as a
``nonrun`` with the exception type and message; nothing is retried or substituted.
"""

from __future__ import annotations

import hashlib
import json
import platform
import sys
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from evaluation.p04_combined_path.adapter import EffectAdapter
from evaluation.p04_combined_path.scenario import Case, Journey
from evaluation.p04_effect_integration.faults import ExtraWrite, LostWrite, SignsInAs, SwappedRoles
from experiments.p04_clarification.mapping import requirement_from_slot
from experiments.p04_clarification.model import Rule
from experiments.p04_combined_path.mapping import binding_record, refusal_record
from experiments.p04_combined_path.model import CombinedRefusal
from experiments.p04_combined_path.path import CombinedPath, Dispatched, Withheld, compose
from experiments.p04_combined_path.seam import EVALUATOR_ERROR, Assessment, ObservationCommitment
from experiments.p04_discovery.port import Application, Locator, Observation, Profile
from experiments.p04_governed_replay.history import GovernedDecisions
from experiments.p04_governed_replay.mapping import repin
from experiments.p04_governed_replay.model import Answer, Retained
from experiments.p04_integration.attempts import AttemptRecord
from experiments.p04_integration.pipeline import Executed
from experiments.p04_learning.claims import Kind, Scope
from experiments.p04_numeric_discovery.session import NumericSession
from experiments.p04_operator_edit.edit import Edit, current_value
from experiments.p04_operator_edit.planned import PlannedOrder
from experiments.p04_operator_edit.snapshot_run import mutations
from experiments.p04_promotion.evidence import EvidenceRecord, Verdict
from experiments.p04_refusals.entry import Admitted, Approved, Promoted
from experiments.p04_refusals.mapping import submission_for, submission_to_document
from experiments.p04_refusals.model import StepSpec, Submission
from experiments.p04_refusals.run import (
    altered_assertion,
    moved_locator,
    removed_step,
    reordered_steps,
    two_defects,
)
from experiments.p04_replay.evaluation.recorder import Snapshot, records
from experiments.p04_replay.plan import Plan, SlotKind, digest, parse_locator, plan
from experiments.p04_replay.repair import Proposal, diagnose
from experiments.p04_replay.replay import Request, Run
from experiments.p04_resilient_replay.evaluation.fixtures import Provisioned

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# contract 1.1: the 1.0 protocol, freeze and evidence stay as recorded (see protocol-1.1)
PROTOCOL_FILE = HERE / "protocol-1.1.json"
FREEZE_FILE = HERE / "freeze-1.1.json"
EVIDENCE = HERE / "evidence" / "results-1.1.json"
REFUSALS_PROTOCOL = ROOT / "experiments" / "p04_refusals" / "protocol.json"
REFUSALS_MANIFEST = ROOT / "experiments" / "p04_refusals" / "freeze-1.1.json"
REVIEWER = "reviewer-combined"
OPERATOR = "operator-combined"
UNOBSERVED = "Not the observed label"
# the latest manifest of every layer the composition and the adapter use
MANIFESTS = (
    "experiments/p04_discovery/freeze.json",
    "experiments/p04_numeric_discovery/freeze.json",
    "experiments/p04_replay/freeze-1.1.json",
    "experiments/p04_clarification/freeze-1.1.json",
    "experiments/p04_decision_expiry/freeze-1.1.json",
    "experiments/p04_promotion/freeze-1.1.json",
    "experiments/p04_resilient_replay/freeze.json",
    "experiments/p04_operator_edit/freeze-3.json",
    "experiments/p04_refusals/freeze-1.1.json",
    "experiments/p04_governed_replay/freeze-1.1.json",
    "evaluation/p04_effect_integration/freeze-2.json",
)

Row = dict[str, Any]


def protocol() -> dict[str, Any]:
    return json.loads(PROTOCOL_FILE.read_text())


# evaluator-side injection --------------------------------------------------------------


class Tampering:
    """The real adapter; the harness may replace or withhold what it returns (injected)."""

    def __init__(self, adapter: EffectAdapter) -> None:
        self.adapter = adapter
        self.changes: dict[str, object] = {}
        self.per_run: dict[str, dict[str, object]] = {}
        self.missing = False
        self.uncommitted = False
        self.commit_changes: dict[str, object] = {}

    def instrument(
        self, plan: Plan, request: Request, app: Application, read: Callable[[], Snapshot]
    ) -> Application:
        return self.adapter.instrument(plan, request, app, read)

    def commit(
        self, record: AttemptRecord, evidence: EvidenceRecord
    ) -> ObservationCommitment | None:
        commitment = None if self.uncommitted else self.adapter.commit(record, evidence)
        if commitment is None:
            return None
        return replace(commitment, **self.commit_changes)

    def assess(self, record: AttemptRecord, evidence: EvidenceRecord) -> Assessment | None:
        assessment = self.adapter.assess(record, evidence)
        if self.missing or assessment is None:
            return None
        return replace(assessment, **{**self.changes, **self.per_run.get(record.run.id, {})})

    def clean(self) -> None:
        self.changes, self.per_run, self.missing = {}, {}, False
        self.uncommitted, self.commit_changes = False, {}


class Counting:
    """Counts the calls that reach the target port."""

    def __init__(self, app: Application) -> None:
        self.app = app
        self.calls = 0

    def profile(self) -> Profile:
        return self.app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        self.calls += 1
        return self.app.reset(dataset=dataset, role=role)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        self.calls += 1
        return self.app.act(locator, inputs)


@dataclass(frozen=True, slots=True)
class Stack:
    top: Application
    raw: object
    counting: Counting


# bench ----------------------------------------------------------------------------------


class Bench:
    """One learner, one governed history and one composed path for one case."""

    def __init__(
        self,
        case: Case,
        block: int,
        *,
        seam: str = "adapter",
        approved: bool = True,
        expires: int | None = None,
        learner: bool = False,
    ) -> None:
        self.case = case
        self.scope = case.scope
        self.session = NumericSession(case.scope)
        self.session.explore(case.factory(), case.statements if learner else case.demonstrations)
        self.history = GovernedDecisions(self.session.knowledge)
        for actor in (case.owner, case.peer):
            self.history.grant(actor, case.subject)
        self.drafts = {d.key: d for d in self.session.drafts()}
        learned = {key: plan(self.session, d, case.scope) for key, d in self.drafts.items()}
        self.learned = learned
        if approved:
            self.approve(case.approve, expires=expires)
        plans = tuple(repin(p, self.history) for p in learned.values())
        self.adapter = EffectAdapter(case.expectations)
        self.tampering = Tampering(self.adapter) if seam == "tampering" else None
        chosen = None if seam == "none" else (self.tampering or self.adapter)
        self.path: CombinedPath = compose(
            self.session, self.history, plans, expectations=case.expectations, seam=chosen
        )
        self.numbers: Iterator[int] = iter(range(block, block + 1000))
        self.rows: list[Row] = []

    # governance -------------------------------------------------------------------------
    def governed_plan(self) -> Plan:
        action = self.case.governed().action
        return next(p for p in self.learned.values() if p.procedure.steps[-1].action == action)

    def statement(self, rule: Rule | None, text: str) -> Retained:
        p = self.governed_plan()
        requirement = requirement_from_slot(
            self.scope, self.drafts[p.procedure.key], p, self.case.slot,
            source=self.case.source, kind=Kind.INFERRED, text=text, rule=rule,
        )  # fmt: skip
        return self.history.submit(requirement)

    def approve(self, rule: Rule, *, expires: int | None = None) -> None:
        asked = self.statement(rule, self.case.vague)
        if asked.question is None:
            raise RuntimeError("the governed subject opened no question")
        answer = self.history.approve(
            self.case.subject, rule, actor=self.case.owner, read=0,
            seen=asked.question.revision, expires=expires,
        )  # fmt: skip
        if answer.decision is None:
            raise RuntimeError(f"the owner's approval was not recorded: {answer.outcome}")

    def answer_open(self, rule: Rule) -> Answer:
        """The owner answers the subject's open question at the current revision."""
        question = self.history.open_question(self.case.subject)
        if question is None:
            raise RuntimeError("no open question to answer")
        return self.history.approve(
            self.case.subject, rule, actor=self.case.owner,
            read=self.history.revision(self.case.subject), seen=question.revision,
        )  # fmt: skip

    def dispute(self) -> Answer:
        return self.history.dispute(
            self.case.subject, self.case.correction, actor=self.case.peer,
            read=self.history.revision(self.case.subject),
        )  # fmt: skip

    # plans and targets --------------------------------------------------------------------
    def plan(self, journey: Journey) -> Plan:
        """The catalogue's current plan of the journey."""
        learned = next(
            p for p in self.learned.values() if p.procedure.steps[-1].action == journey.action
        )
        current = self.path.catalogue.current(self.scope, learned.procedure.key)
        if current is None:
            raise RuntimeError(f"{journey.name}: no catalogue entry")
        return current

    def dataset(self) -> str:
        return f"fresh-{next(self.numbers)}"

    def stack(
        self,
        journey: Journey,
        *,
        release: bool = True,
        labels: Mapping[str, str] | None = None,
        fault: str = "",
        role: str = "",
        label: str = "",
    ) -> Stack:
        if release:
            raw = self.case.factory(release=self.case.release, labels=labels or self.case.relabel)
        else:
            raw = self.case.factory()
        app: Application = raw  # ty: ignore[invalid-assignment]
        if journey.provision is not None:
            app = Provisioned(app, journey.provision)
        if fault == "signs_in_as":
            app = SignsInAs(app, role)
        elif fault == "swapped_roles":
            app = SwappedRoles(app, self.case.swap)
        elif fault == "lost_write":
            app = LostWrite(app, raw, label)
        elif fault == "extra_write" and journey.extra is not None:
            app = ExtraWrite(app, raw, label, journey.extra)
        counting = Counting(app)
        return Stack(counting, raw, counting)

    def edit_for(self, p: Plan, dataset: str) -> Edit:
        """A permitted single-input operator replacement for the plan's first input."""
        request = Request(self.scope, p.role, dataset)
        numbers = [s for s in p.slots if s.kind is SlotKind.NUMBER]
        slot = numbers[0] if numbers else next(s for s in p.slots if s.kind is SlotKind.TEXT)
        current = current_value(p, slot, request)
        if slot.kind is SlotKind.NUMBER:
            pins = [c for c in p.constraints if c.subject == slot.field]
            replacement = next(
                str(n) for n in range(1, 10)
                if str(n) != current and all(c.allows(n) for c in pins)
            )  # fmt: skip
        else:
            replacement = f"{current} edited"
        self.path.operators.grant(self.scope, p.procedure.key, p.role, OPERATOR)
        return Edit(self.scope, p.procedure.key, p.digest, p.role, dataset, slot.step, slot.name,
                    current, replacement, OPERATOR)  # fmt: skip

    def dispatch(
        self,
        p: Plan,
        journey: Journey,
        *,
        dataset: str = "",
        release: bool = True,
        labels: Mapping[str, str] | None = None,
        fault: str = "",
        overrides: tuple[tuple[str, str], ...] = (),
        edit: bool = False,
    ) -> tuple[Dispatched | Withheld | CombinedRefusal, Counting]:
        dataset = dataset or self.dataset()
        other = next(r for r in self.case.factory().profile().roles if r != p.role)
        label = parse_locator(p.procedure.steps[-1].locator)[1]
        stack = self.stack(journey, release=release, labels=labels, fault=fault, role=other,
                           label=label)  # fmt: skip
        order = self.path.replay.bind(p, Request(self.scope, p.role, dataset, overrides=overrides))
        if isinstance(order, CombinedRefusal):
            return order, stack.counting
        e = self.edit_for(p, dataset) if edit else None
        raw = stack.raw
        result = self.path.replay.dispatch(
            order, p, stack.top, order.request(), read=lambda: records(raw), edit=e
        )
        return result, stack.counting

    def run(self, p: Plan, journey: Journey, **options: Any) -> Run:  # noqa: ANN401
        result, _ = self.dispatch(p, journey, **options)
        if not isinstance(result, Dispatched):
            raise RuntimeError(f"{journey.name}: dispatch did not run: {_kind(result)}")
        return result.execution.executed.attempt.run

    def failure(self, journey: Journey, *, edit: bool = False) -> tuple[Plan, Run]:
        p = self.plan(journey)
        run = self.run(p, journey, edit=edit)
        if str(run.status) != "inconclusive":
            raise RuntimeError(f"{journey.name}: the relabel release gave {run.status}")
        return p, run

    def rediscover(self, p: Plan, failed: Run) -> Proposal:
        self.session.explore(self.case.factory(release=self.case.release, labels=self.case.relabel))
        proposal = diagnose(p, failed, self.session)
        if not isinstance(proposal, Proposal):
            raise RuntimeError(f"no proposal: {proposal}")
        return proposal

    def admitted(self, journey: Journey) -> tuple[Plan, Run, Proposal, Submission, Admitted]:
        p, failed = self.failure(journey)
        proposal = self.rediscover(p, failed)
        twin = submission_for(p, proposal.repair.candidate, failed.id)
        admitted = self.path.desk.admit(twin)
        if not isinstance(admitted, Admitted):
            raise RuntimeError(f"{journey.name}: the twin was not admitted: {_kind(admitted)}")
        return p, failed, proposal, twin, admitted

    def reproductions(
        self, admitted: Admitted, journey: Journey, count: int = 2
    ) -> tuple[Run, ...]:
        candidate = admitted.proposal.candidate
        return tuple(self.run(candidate, journey) for _ in range(count))

    def grant(self, admitted: Admitted) -> None:
        self.path.grants.grant(self.scope, admitted.proposal.candidate.procedure.key, REVIEWER)

    # observation ---------------------------------------------------------------------------
    def observe(
        self,
        check: str,
        control: str,
        action: Callable[[], object],
        *,
        source: str,
        injected: str,
        counting: Counting | None = None,
        extra: Mapping[str, object] | None = None,
    ) -> object:
        """Record one control: what was injected and what the system recorded."""
        desk = self.path.desk
        before = desk.state()
        logged = len(desk.records.refusals)
        row: Row = {"check": check, "control": control, "source": source, "injected": injected}
        if source == "actual" and injected:
            # an actual run injects nothing; the text only says which inputs were chosen
            row["injected"], row["note"] = "", injected
        try:
            result = action()
        except Exception as error:  # noqa: BLE001 - a nonrun is kept, never hidden
            row["observed"] = {"nonrun": f"{type(error).__name__}: {error}"}
            self.rows.append(row)
            return None
        observed = summary(result)
        if isinstance(result, CombinedRefusal):
            observed["unchanged"] = desk.state() == before
            observed["logged"] = (
                len(desk.records.refusals) == logged + 1 and desk.records.refusals[-1] is result
            )
        if isinstance(result, Withheld):
            observed["unchanged"] = desk.state()[:-1] == before[:-1]
        if counting is not None:
            observed["calls"] = counting.calls
        row["observed"] = {**observed, **(extra or {})}
        self.rows.append(row)
        return result

    def assessment(self, run: Run) -> dict[str, object]:
        """The adapter's assessment and the sealed verdict of one run (evaluator view)."""
        try:
            record = self.path.book.get(run.id)
            evidence, _ = self.path.ledger.get(run.id)
        except LookupError:
            return {"sealed": None}
        found = self.adapter.assess(record, evidence)
        if found is None:
            return {"sealed": str(evidence.verdict), "basis": None}
        return {
            "sealed": str(evidence.verdict),
            "role": str(evidence.role),
            "basis": str(found.basis),
            "detail": found.detail,
            "values": [str(found.role), str(found.rejection), str(found.regression),
                       str(found.effect)],
        }  # fmt: skip


def _kind(result: object) -> str:
    if isinstance(result, CombinedRefusal):
        return f"refused at {result.stage}: {sorted(str(g) for g in result.guards)} {result.reason}"
    return type(result).__name__


def summary(result: object) -> dict[str, object]:
    """Plain data of what the system returned; nothing is inferred from names."""
    if isinstance(result, CombinedRefusal):
        holds = sorted({str(h.reason) for f in result.findings for h in f.holds})
        errors = [f.cause for f in result.findings if f.observed == EVALUATOR_ERROR]
        # a refusal caused by an evaluator exception is kept, but as a nonrun of the
        # control: the scorer never matches a nonrun, so it cannot earn refusal credit
        flagged = {"nonrun": f"evaluator error: {'; '.join(errors)}"} if errors else {}
        return {
            **flagged,
            "result": "refused",
            "stage": str(result.stage),
            "reason": str(result.reason),
            "guards": sorted(str(g) for g in result.guards),
            "holds": holds,
            "typed": None if result.typed is None else str(result.typed.reason),
            "dimensions": sorted(
                {str(d.dimension) for d in (result.typed.differences if result.typed else ())}
                | {str(d.dimension) for d in result.preview}
            ),
            "record": refusal_record(result),
        }
    if isinstance(result, Withheld):
        return {
            "result": "withheld",
            "gate": str(result.binding.clearance.gate),
            "holds": sorted({str(h.reason) for h in result.binding.clearance.holds}),
            "attempts": len(result.binding.attempts),
            "binding": binding_record(result.binding),
        }
    if isinstance(result, Dispatched):
        attempt = result.execution.executed.attempt
        return {
            "result": "dispatched",
            "status": str(attempt.run.status),
            "outcome": str(attempt.outcome),
            "completion": str(attempt.completion),
            "binding": binding_record(result.binding),
        }
    if isinstance(result, Admitted):
        return {"result": "admitted"}
    if isinstance(result, Approved):
        return {"result": "approved"}
    if isinstance(result, Promoted):
        return {"result": "promoted", "revision": result.current.procedure.revision}
    return {"result": type(result).__name__}


def _nonrun(bench: Bench | None, rows: list[Row], check: str, error: Exception) -> list[Row]:
    found = list(bench.rows if bench else rows)
    nonrun = f"{type(error).__name__}: {error}"
    found.append({"check": check, "control": f"{check}-study", "source": "harness",
                  "injected": "", "observed": {"nonrun": nonrun}})  # fmt: skip
    return found


def study(check: str) -> Callable[[Callable[..., list[Row]]], Callable[..., list[Row]]]:
    """Keep every row recorded before a study raised, plus the nonrun itself."""

    def wrap(body: Callable[..., list[Row]]) -> Callable[..., list[Row]]:
        def run(case: Case, *args: Any) -> list[Row]:  # noqa: ANN401
            holder: list[Bench] = []
            try:
                return body(case, holder, *args)
            except Exception as error:  # noqa: BLE001 - kept as a nonrun
                return _nonrun(holder[-1] if holder else None, [], check, error)

        run.__name__ = body.__name__
        return run

    return wrap


def _bench(holder: list[Bench], case: Case, block: int, **options: Any) -> Bench:  # noqa: ANN401
    bench = Bench(case, block, **options)
    if holder:
        bench.rows = holder[-1].rows
    holder.append(bench)
    return bench


# K1 full path ----------------------------------------------------------------------------


@study("K1")
def k1(case: Case, holder: list[Bench], journey: Journey, block: int) -> list[Row]:
    bench = _bench(holder, case, block)
    p, failed, proposal, twin, admitted = bench.admitted(journey)
    runs = bench.reproductions(admitted, journey)
    bench.grant(admitted)
    approved = bench.observe("K1", f"{journey.name}-approve",
                             lambda: bench.path.desk.approve(admitted.id, REVIEWER, runs),
                             source="actual", injected="")  # fmt: skip
    assessments = {r.id: bench.assessment(r) for r in runs}
    if isinstance(approved, Approved):
        before = bench.path.catalogue.current(bench.scope, p.procedure.key)
        promoted = bench.observe("K1", f"{journey.name}-promote",
                                 lambda: bench.path.desk.promote(approved.id, runs),
                                 source="actual", injected="")  # fmt: skip
        after = bench.path.catalogue.current(bench.scope, p.procedure.key)
        advanced = (
            isinstance(promoted, Promoted)
            and before is not None and after is not None
            and after.procedure.revision == before.procedure.revision + 1
            and after.procedure == proposal.repair.candidate
        )  # fmt: skip
    else:
        advanced = False
    bindings = [binding_record(b) for b in bench.path.desk.bindings()]
    bench.rows.append({
        "check": "K1", "control": f"{journey.name}-path", "source": "actual", "injected": "",
        "observed": {
            "journey": journey.name,
            "template": None if journey.template is None else str(journey.template),
            "stages": [b["stage"] for b in bindings],
            "gates": sorted({str(b["clearance"]["gate"]) for b in bindings}),  # type: ignore[index]
            "consistent": all(b["consistent"] for b in bindings),
            "dispatch_digests": all(
                len(str(b["observations_sha256"])) == 64
                for b in bindings if b["stage"] == "dispatch" and b["attempts"]
            ),
            "assessments": list(assessments.values()),
            "advanced": advanced,
            "refusals": len(bench.path.desk.records.refusals),
            "promotions": len(bench.path.gate.promotions),
            "failed_status": str(failed.status),
            "twin_candidate": digest(proposal.repair.candidate) == admitted.candidate,
            "submission": submission_to_document(twin)["procedure"],
        },
    })  # fmt: skip
    return bench.rows


# K2 dispatch holds -------------------------------------------------------------------------


@study("K2")
def k2(case: Case, holder: list[Bench], block: int) -> list[Row]:
    journey = case.governed()
    bench = _bench(holder, case, block, approved=False)

    def held(control: str, p: Plan, injected: str) -> object:
        result, counting = bench.dispatch(p, journey, release=False)
        bench.rows.append({"check": "K2", "control": control, "source": "governance",
                           "injected": injected,
                           "observed": {**summary(result), "calls": counting.calls}})  # fmt: skip
        return result

    unpinned = bench.plan(journey)
    bench.statement(None, case.vague)
    held("ambiguous", unpinned, "a vague statement opened a question")
    bench.answer_open(case.approve)
    held("stale", unpinned, "the owner approved after the plan was pinned")
    current = repin(unpinned, bench.history)
    held("ambiguous-positive", current, "")
    bench.dispute()
    held("dispute", current, "the peer disputed the approved rule")
    bench.answer_open(case.approve)
    held("dispute-positive", current, "")

    expiring = _bench(holder, case, block + 200, expires=30)
    p = expiring.plan(journey)
    expiring.history.advance(30 - expiring.history.now)
    # repinned at the expiry tick, so only the expiry itself can hold it
    result, counting = expiring.dispatch(repin(p, expiring.history), journey, release=False)
    expiring.rows.append({"check": "K2", "control": "expired", "source": "governance",
                          "injected": "the approved decision reached its expiry tick",
                          "observed": {**summary(result), "calls": counting.calls}})  # fmt: skip
    expiring.answer_open(case.approve)
    result, counting = expiring.dispatch(repin(p, expiring.history), journey, release=False)
    expiring.rows.append({"check": "K2", "control": "expired-positive", "source": "governance",
                          "injected": "", "observed": {**summary(result),
                                                       "calls": counting.calls}})  # fmt: skip

    learner = _bench(holder, case, block + 400, approved=False, learner=True)
    lp = repin(learner.governed_plan(), learner.history)
    result, counting = learner.dispatch(lp, journey, release=False)
    learner.rows.append({"check": "K2", "control": "learner", "source": "actual",
                         "injected": "", "note": "learned with numeric statements",
                         "observed": {**summary(result), "calls": counting.calls}})  # fmt: skip
    return learner.rows


# K3 dispatch refusals ------------------------------------------------------------------------


@study("K3")
def k3(case: Case, holder: list[Bench], block: int) -> list[Row]:
    journey = case.governed()
    bench = _bench(holder, case, block)
    replay = bench.path.replay
    p = bench.plan(journey)

    def refuse(control: str, order: object, plan_: object, request: object, injected: str) -> None:
        stack = bench.stack(journey, release=False)
        raw = stack.raw
        bench.observe(
            "K3", control,
            lambda: replay.dispatch(order, plan_, stack.top, request, read=lambda: records(raw)),  # type: ignore[arg-type]
            source="rebuilt", injected=injected, counting=stack.counting,
        )  # fmt: skip

    legacy = replay.snapshots.planned.bind(p, Request(bench.scope, p.role, bench.dataset()))
    refuse("unbound", legacy, p, legacy.request(), "an order bound by the v2 entry point")
    order = replay.bind(p, Request(bench.scope, p.role, bench.dataset()))
    if isinstance(order, CombinedRefusal):
        raise RuntimeError("the order was not bound")
    number = next(s for s in p.slots if s.kind is SlotKind.NUMBER)
    for name, changed in mutations(p, number).items():
        refuse(f"mutation: {name}", order, changed, order.request(), name)
    baseline = order.request()
    lookalikes = {
        "other dataset": replace(baseline, dataset=bench.dataset()),
        "other role": replace(baseline, role=next(r for r in case.factory().profile().roles
                                                    if r != p.role)),
        "policy as plain text": replace(baseline, policy=str(baseline.policy)),  # type: ignore[arg-type]
        "overrides as a list": replace(baseline, overrides=[]),  # type: ignore[arg-type]
    }  # fmt: skip
    for name, request in lookalikes.items():
        refuse(f"request: {name}", order, p, request, name)
    stack = bench.stack(journey, release=False)
    raw = stack.raw
    bench.observe("K3", "positive", lambda: replay.dispatch(order, p, stack.top, baseline,
                                                            read=lambda: records(raw)),
                  source="actual", injected="", counting=stack.counting)  # fmt: skip
    again = bench.stack(journey, release=False)
    bench.observe("K3", "executed order again", lambda: replay.dispatch(
        order, p, again.top, baseline, read=lambda: records(again.raw)),
        source="rebuilt", injected="the executed order dispatched again",
        counting=again.counting)  # fmt: skip

    # edits: pre-bound and bound resubmission of the dispatched replacement
    dataset = bench.dataset()
    edit = bench.edit_for(p, dataset)
    early = replay.bind(p, Request(bench.scope, p.role, bench.dataset(),
                                   overrides=((edit.slot, edit.replacement),)))  # fmt: skip
    stack = bench.stack(journey, release=False)
    edited = replay.bind(p, Request(bench.scope, p.role, dataset))
    if isinstance(edited, CombinedRefusal) or isinstance(early, CombinedRefusal):
        raise RuntimeError("the edit orders were not bound")
    raw = stack.raw
    bench.observe("K3", "edited dispatch", lambda: replay.dispatch(
        edited, p, stack.top, edited.request(), read=lambda: records(raw), edit=edit),
        source="edit", injected="one operator replacement", counting=stack.counting)  # fmt: skip
    pre = bench.stack(journey, release=False)
    bench.observe("K3", "resubmitted edit: pre-bound", lambda: replay.dispatch(
        early, p, pre.top, early.request(), read=lambda: records(pre.raw)),
        source="rebuilt", injected="an order bound before the edit with the edited value",
        counting=pre.counting)  # fmt: skip
    bench.observe("K3", "resubmitted edit: bound", lambda: replay.bind(
        p, Request(bench.scope, p.role, bench.dataset(),
                   overrides=((edit.slot, edit.replacement),))),
        source="rebuilt", injected="the edited value offered as a planned input")  # fmt: skip
    other = next(
        str(n)
        for n in range(1, 10)
        if str(n) not in (edit.replacement, edit.expected)
        and all(c.allows(n) for c in p.constraints if c.subject == number.field)
    )
    bench.observe("K3", "resubmitted edit: positive", lambda: replay.bind(
        p, Request(bench.scope, p.role, bench.dataset(), overrides=((edit.slot, other),))),
        source="actual", injected="")  # fmt: skip
    return bench.rows


# K4 and K5 provenance ------------------------------------------------------------------------


@study("K4")
def k4(case: Case, holder: list[Bench], block: int) -> list[Row]:
    journey = case.governed()
    bench = _bench(holder, case, block)
    desk = bench.path.desk
    p, edited_failure = bench.failure(journey, edit=True)
    proposal = bench.rediscover(p, edited_failure)
    twin = submission_for(p, proposal.repair.candidate, edited_failure.id)
    bench.observe(
        "K4",
        "edited original failure",
        lambda: desk.admit(twin),
        source="edit",
        injected="the original failure ran with an operator edit",
    )
    _, failed = bench.failure(journey)
    clean = submission_for(p, diagnose(p, failed, bench.session).repair.candidate, failed.id)  # type: ignore[union-attr]
    admitted = bench.observe("K4", "unedited original failure positive", lambda: desk.admit(clean),
                             source="actual", injected="")  # fmt: skip
    if not isinstance(admitted, Admitted):
        raise RuntimeError("the unedited failure was not admitted")
    runs = bench.reproductions(admitted, journey)
    bench.grant(admitted)
    edited = bench.run(admitted.proposal.candidate, journey, edit=True)
    bench.observe("K4", "edited reproduction",
                  lambda: desk.approve(admitted.id, REVIEWER, (runs[0], edited)),
                  source="edit", injected="one reproduction ran with an operator edit")  # fmt: skip
    bench.observe(
        "K4",
        "unedited reproduction positive",
        lambda: desk.approve(admitted.id, REVIEWER, runs),
        source="actual",
        injected="",
    )
    return bench.rows


def _raw_run(bench: Bench, p: Plan, journey: Journey) -> Run:
    """A run of the raw integration pipeline, outside every combined guard."""
    stack = bench.stack(journey)
    raw = stack.raw
    result = bench.path.pipeline.execute(
        p, stack.top, Request(bench.scope, p.role, bench.dataset()), read=lambda: records(raw)
    )
    if not isinstance(result, Executed):
        raise RuntimeError("the raw pipeline held the run")
    return result.attempt.run


def _v2_run(bench: Bench, p: Plan, journey: Journey) -> Run:
    """A run through the #127 v2 planned entry point, outside the v3 and combined binding."""
    planned = bench.path.replay.snapshots.planned
    order = planned.bind(p, Request(bench.scope, p.role, bench.dataset()))
    stack = bench.stack(journey)
    raw = stack.raw
    result = planned.execute(order, p, stack.top, order.request(), read=lambda: records(raw))
    if isinstance(result, Executed) or not hasattr(result, "executed"):
        raise RuntimeError("the v2 entry point held the run")
    return result.executed.attempt.run  # type: ignore[union-attr]


@study("K5")
def k5(case: Case, holder: list[Bench], block: int) -> list[Row]:
    journey = case.governed()
    bench = _bench(holder, case, block)
    desk = bench.path.desk
    p = bench.plan(journey)
    legacy = _raw_run(bench, p, journey)
    proposal = bench.rediscover(p, legacy)
    bench.observe(
        "K5",
        "raw pipeline original failure",
        lambda: desk.admit(submission_for(p, proposal.repair.candidate, legacy.id)),
        source="legacy",
        injected="the original failure ran through the raw pipeline",
    )
    _, failed = bench.failure(journey)
    admitted = bench.observe(
        "K5", "combined original failure positive",
        lambda: desk.admit(submission_for(p, proposal.repair.candidate, failed.id)),
        source="actual", injected="",
    )  # fmt: skip
    if not isinstance(admitted, Admitted):
        raise RuntimeError("the combined failure was not admitted")
    candidate = admitted.proposal.candidate
    runs = bench.reproductions(admitted, journey)
    bench.grant(admitted)
    raw = _raw_run(bench, candidate, journey)
    v2 = _v2_run(bench, candidate, journey)
    bench.observe(
        "K5",
        "raw pipeline reproduction",
        lambda: desk.approve(admitted.id, REVIEWER, (runs[0], raw)),
        source="legacy",
        injected="one reproduction ran through the raw pipeline",
    )
    bench.observe(
        "K5",
        "v2-only reproduction",
        lambda: desk.approve(admitted.id, REVIEWER, (runs[0], v2)),
        source="legacy",
        injected="one reproduction ran through the v2 entry point",
    )
    bench.observe(
        "K5",
        "combined reproduction positive",
        lambda: desk.approve(admitted.id, REVIEWER, runs),
        source="actual",
        injected="",
    )
    return bench.rows


# K6 clearance at admission, approval and promotion ----------------------------------------------


@study("K6")
def k6(case: Case, holder: list[Bench], block: int) -> list[Row]:
    journey = case.governed()
    bench = _bench(holder, case, block)
    desk = bench.path.desk
    p, failed = bench.failure(journey)
    proposal = bench.rediscover(p, failed)
    twin = submission_for(p, proposal.repair.candidate, failed.id)
    bench.dispute()
    bench.observe(
        "K6",
        "dispute at admission",
        lambda: desk.admit(twin),
        source="governance",
        injected="the peer disputed the approved rule",
    )
    bench.answer_open(case.approve)
    admitted = bench.observe(
        "K6",
        "admission positive",
        lambda: desk.admit(twin),
        source="governance",
        injected="the owner confirmed",
    )
    if not isinstance(admitted, Admitted):
        raise RuntimeError("not admitted after confirmation")
    runs = bench.reproductions(admitted, journey)
    bench.grant(admitted)
    bench.dispute()
    bench.observe(
        "K6",
        "dispute at approval",
        lambda: desk.approve(admitted.id, REVIEWER, runs),
        source="governance",
        injected="the peer disputed the approved rule",
    )
    bench.answer_open(case.approve)
    approved = bench.observe(
        "K6",
        "approval positive",
        lambda: desk.approve(admitted.id, REVIEWER, runs),
        source="governance",
        injected="the owner confirmed",
    )
    if not isinstance(approved, Approved):
        raise RuntimeError("not approved after confirmation")
    bench.dispute()
    bench.observe(
        "K6",
        "dispute at promotion",
        lambda: desk.promote(approved.id, runs),
        source="governance",
        injected="the peer disputed the approved rule",
    )
    bench.answer_open(case.approve)
    bench.observe(
        "K6",
        "promotion positive",
        lambda: desk.promote(approved.id, runs),
        source="governance",
        injected="the owner confirmed",
    )

    for offset, stage in enumerate(("admission", "approval", "promotion"), start=1):
        _expiry(case, holder, journey, block + 200 * offset, stage)
    return bench.rows


def _stage_action(bench: Bench, journey: Journey, stage: str) -> tuple[Plan, Callable[[], object]]:
    """Bring a fresh twin up to ``stage`` and return the action that stage performs."""
    desk = bench.path.desk
    p, failed = bench.failure(journey)
    proposal = bench.rediscover(p, failed)
    twin = submission_for(p, proposal.repair.candidate, failed.id)
    if stage == "admission":
        return p, lambda: desk.admit(twin)
    admitted = desk.admit(twin)
    if not isinstance(admitted, Admitted):
        raise RuntimeError("not admitted before expiry")
    runs = bench.reproductions(admitted, journey)
    bench.grant(admitted)
    if stage == "approval":
        return p, lambda: desk.approve(admitted.id, REVIEWER, runs)
    approved = desk.approve(admitted.id, REVIEWER, runs)
    if not isinstance(approved, Approved):
        raise RuntimeError("not approved before expiry")
    return p, lambda: desk.promote(approved.id, runs)


def _expiry(case: Case, holder: list[Bench], journey: Journey, block: int, stage: str) -> None:
    lapsing = _bench(holder, case, block, expires=30)
    p, act = _stage_action(lapsing, journey, stage)
    lapsing.history.advance(30 - lapsing.history.now)
    lapsing.observe("K6", f"expiry at {stage}", act, source="governance",
                    injected="the approved decision reached its expiry tick")  # fmt: skip
    lapsing.answer_open(case.approve)
    lapsing.observe("K6", f"expiry at {stage}: after re-approval", act, source="governance",
                    injected="the owner re-approved; earlier pins are now stale")  # fmt: skip
    stack = lapsing.stack(journey, release=False)
    raw = stack.raw
    order, repinned, request = _bound(lapsing, repin(p, lapsing.history))
    lapsing.observe("K6", f"expiry at {stage}: repinned dispatch positive",
                    lambda: lapsing.path.replay.dispatch(order, repinned, stack.top, request,
                                                         read=lambda: records(raw)),
                    source="governance", injected="", counting=stack.counting)  # fmt: skip


def _bound(bench: Bench, p: Plan) -> tuple[PlannedOrder, Plan, Request]:
    order = bench.path.replay.bind(p, Request(bench.scope, p.role, bench.dataset()))
    if isinstance(order, CombinedRefusal):
        raise RuntimeError("the repinned order was not bound")
    return order, p, order.request()


# K7 and K8 role, rejection and effect ------------------------------------------------------------


FAULTS: tuple[tuple[str, str, str], ...] = (
    ("K7", "signs_in_as", "the target signs in as the other role and reports it"),
    ("K7", "swapped_roles", "the target acts as the swapped role but reports the requested one"),
    ("K8", "rejected", "overrides the target rejects with a visible alert"),
    ("K8", "lost_write", "the final action answers normally and its write is lost"),
    ("K8", "extra_write", "the final action also changes another record"),
)


@study("K7")
def k78(case: Case, holder: list[Bench], journey: Journey, block: int) -> list[Row]:
    bench = _bench(holder, case, block)
    desk = bench.path.desk
    _, _, _, _, admitted = bench.admitted(journey)
    runs = bench.reproductions(admitted, journey)
    bench.grant(admitted)
    candidate = admitted.proposal.candidate
    for check, fault, injected in FAULTS:
        if fault == "rejected" and journey.rejected is None:
            continue
        if fault == "extra_write" and (journey.extra is None or journey.template is None):
            # #136 defines unexpected_write for templates only; the recorded #111 path
            # sees only what the injected expectation checks (protocol limit)
            continue
        options: dict[str, Any] = {}
        if fault == "rejected":
            options["overrides"] = journey.rejected
        else:
            options["fault"] = fault
        result, counting = bench.dispatch(candidate, journey, **options)
        if isinstance(result, CombinedRefusal):
            # refused before contact (for example a malformed planned argument)
            observed = {**summary(result), "calls": counting.calls}
            bench.rows.append({"check": check, "control": f"{journey.name}-{fault}",
                               "source": "fault", "injected": injected,
                               "observed": observed})  # fmt: skip
            continue
        if not isinstance(result, Dispatched):
            bench.rows.append({"check": check, "control": f"{journey.name}-{fault}",
                               "source": "fault", "injected": injected,
                               "observed": {"nonrun": f"dispatch: {_kind(result)}"}})  # fmt: skip
            continue
        faulty = result.execution.executed.attempt.run
        bench.observe(check, f"{journey.name}-{fault}",
                      lambda f=faulty: desk.approve(admitted.id, REVIEWER, (runs[0], f)),
                      source="fault", injected=injected,
                      extra={"faulty": bench.assessment(faulty)})  # fmt: skip
    approved = bench.observe("K7", f"{journey.name}-positive-approve",
                             lambda: desk.approve(admitted.id, REVIEWER, runs),
                             source="actual", injected="")  # fmt: skip
    if isinstance(approved, Approved):
        bench.observe(
            "K7",
            f"{journey.name}-positive-promote",
            lambda: desk.promote(approved.id, runs),
            source="actual",
            injected="",
        )
    return bench.rows


# K9 evidence binding and disconnection ----------------------------------------


@study("K9")
def k9(case: Case, holder: list[Bench], journey: Journey, block: int) -> list[Row]:
    off = _bench(holder, case, block, seam="none")
    _, _, _, _, oadmitted = off.admitted(journey)
    oruns = off.reproductions(oadmitted, journey)
    off.grant(oadmitted)
    off.observe("K9", f"{journey.name}-no seam",
                lambda: off.path.desk.approve(oadmitted.id, REVIEWER, oruns),
                source="tamper", injected="no evaluator seam connected")  # fmt: skip

    bench = _bench(holder, case, block + 300, seam="tampering")
    seam = bench.tampering
    assert seam is not None
    desk = bench.path.desk
    _, _, _, _, admitted = bench.admitted(journey)
    bench.grant(admitted)
    # dispatch-time commitments that do not bind: new reproductions each time
    commitments: dict[str, tuple[bool, dict[str, object]]] = {
        "no commitment": (True, {}),
        "other run": (False, {"run": "run-other"}),
        "other seal": (False, {"seal": "0" * 64}),
        "other plan": (False, {"plan": "1" * 64}),
        "other initial": (False, {"initial": "2" * 16}),
        "malformed digest": (False, {"observations": "F" * 64}),
    }
    for name, (uncommitted, changes) in commitments.items():
        seam.uncommitted, seam.commit_changes = uncommitted, changes
        tampered = bench.reproductions(admitted, journey)
        seam.clean()
        bindings = [bench.path.replay.dispatched(r.id) for r in tampered]
        bench.observe(
            "K9", f"{journey.name}-commitment: {name}",
            lambda t=tampered: desk.approve(admitted.id, REVIEWER, t),
            source="tamper", injected=f"dispatch commitment: {name}",
            extra={"bound_digests": [b.observations if b else None for b in bindings]},
        )  # fmt: skip
    runs = bench.reproductions(admitted, journey)
    digests = {}
    for run in runs:
        binding = bench.path.replay.dispatched(run.id)
        digests[run.id] = "" if binding is None else binding.observations
    a, b = (run.id for run in runs)
    approval: dict[str, tuple[bool, dict[str, object], dict[str, dict[str, object]]]] = {
        "missing assessment": (True, {}, {}),
        "stale seal": (False, {"seal": "0" * 64}, {}),
        "other run": (False, {"run": "run-other"}, {}),
        "other plan": (False, {"plan": "1" * 64}, {}),
        "other initial": (False, {"initial": "2" * 16}, {}),
        "no observation digest": (False, {"observations": ""}, {}),
        "verdict not verified": (False, {"verdict": Verdict.DISPUTED}, {}),
        "unknown effect": (False, {"effect": _member("Confirmation", "UNKNOWN")}, {}),
        "effect as plain text": (False, {"effect": "confirmed"}, {}),
        "substitution": (False, {"observations": "f" * 64}, {}),
        "borrowed digest": (False, {}, {b: {"observations": digests[a]}}),
        "swapped digests": (False, {}, {a: {"observations": digests[b]},
                                        b: {"observations": digests[a]}}),
        "other run's whole assessment": (False, {}, {b: {"run": a, "observations": digests[a]}}),
    }  # fmt: skip
    for name, (missing, changes, per_run) in approval.items():
        seam.missing, seam.changes, seam.per_run = missing, changes, per_run
        bench.observe("K9", f"{journey.name}-approval: {name}",
                      lambda: desk.approve(admitted.id, REVIEWER, runs),
                      source="tamper", injected=f"assessment: {name}")  # fmt: skip
        seam.clean()
    approved = bench.observe("K9", f"{journey.name}-approval positive",
                             lambda: desk.approve(admitted.id, REVIEWER, runs),
                             source="actual", injected="")  # fmt: skip
    if not isinstance(approved, Approved):
        raise RuntimeError("the untouched assessment was not approved")
    promotion: dict[str, tuple[dict[str, object], dict[str, dict[str, object]]]] = {
        "substitution": ({"observations": "e" * 64}, {}),
        "borrowed digest": ({}, {b: {"observations": digests[a]}}),
        "swapped digests": ({}, {a: {"observations": digests[b]}, b: {"observations": digests[a]}}),
        "other run's whole assessment": ({}, {b: {"run": a, "observations": digests[a]}}),
        "effect not confirmed": ({"effect": _member("Confirmation", "NOT_CONFIRMED")}, {}),
    }
    for name, (changes, per_run) in promotion.items():
        seam.changes, seam.per_run = changes, per_run
        bench.observe("K9", f"{journey.name}-promotion: {name}",
                      lambda: desk.promote(approved.id, runs),
                      source="tamper", injected=f"assessment: {name}")  # fmt: skip
        seam.clean()
    bench.observe(
        "K9",
        f"{journey.name}-promotion positive",
        lambda: desk.promote(approved.id, runs),
        source="actual",
        injected="",
    )
    return bench.rows


def _member(enum: str, name: str) -> object:
    from experiments.p04_combined_path import seam

    return getattr(getattr(seam, enum), name)


# K10 #132 controls and probes through the combined desk --------------------


def _relabelled_elsewhere(case: Case, journey: Journey) -> dict[str, str]:
    """The same release with the repaired label moved again: the candidate cannot act."""
    return {**case.relabel, journey.label: f"{journey.relabelled} elsewhere"}


@study("K10")
def k10_structure(case: Case, holder: list[Bench], block: int) -> list[Row]:
    journey = case.governed()
    bench = _bench(holder, case, block)
    desk = bench.path.desk
    p, failed = bench.failure(journey)
    index = failed.failed_step or 0
    other_role = next(r for r in case.factory().profile().roles if r != p.role)
    control, _ = parse_locator(p.procedure.steps[index].locator)
    early = replace(
        submission_for(p, p.procedure, failed.id),
        revision=p.procedure.revision + 1,
        steps=tuple(
            StepSpec(s.action, f"{control}:{journey.relabelled}", s.assertion)
            if i == index else StepSpec(s.action, s.locator, s.assertion)
            for i, s in enumerate(p.procedure.steps)
        ),
    )  # fmt: skip
    bench.observe(
        "K10",
        "C08",
        lambda: desk.admit(early),
        source="rebuilt",
        injected="valid twin submitted before rediscovery",
    )
    proposal = bench.rediscover(p, failed)
    twin = submission_for(p, proposal.repair.candidate, failed.id)
    tampered = {
        "C01": altered_assertion(twin, index),
        "C02": removed_step(twin, index),
        "C03": reordered_steps(twin, index),
        "C04": moved_locator(twin, index),
        "C05": replace(twin, role=other_role),
        "C06": two_defects(twin, index),
    }
    for name, components in tampered.items():
        bench.observe("K10", name, lambda c=components: desk.admit(c), source="rebuilt",
                      injected="#132 tamper " + name)  # fmt: skip
    malformed = submission_to_document(twin) | {"revision": True}
    bench.observe(
        "K10",
        "C07",
        lambda: desk.admit(malformed),
        source="rebuilt",
        injected="document revision given as true",
    )
    _twin(bench, journey, twin, "K10", "structure twin")
    return bench.rows


def _twin(bench: Bench, journey: Journey, twin: Submission, check: str, name: str) -> None:
    desk = bench.path.desk
    admitted = bench.observe(check, f"{name}: admit", lambda: desk.admit(twin), source="actual",
                             injected="")  # fmt: skip
    if not isinstance(admitted, Admitted):
        return
    runs = bench.reproductions(admitted, journey)
    bench.grant(admitted)
    approved = bench.observe(check, f"{name}: approve",
                             lambda: desk.approve(admitted.id, REVIEWER, runs), source="actual",
                             injected="")  # fmt: skip
    if isinstance(approved, Approved):
        bench.observe(
            check,
            f"{name}: promote",
            lambda: desk.promote(approved.id, runs),
            source="actual",
            injected="",
        )


@study("K10")
def k10_evidence(case: Case, holder: list[Bench], block: int) -> list[Row]:
    journey = case.governed()
    bench = _bench(holder, case, block)
    desk = bench.path.desk
    p, failed = bench.failure(journey)
    proposal = bench.rediscover(p, failed)
    twin = submission_for(p, proposal.repair.candidate, failed.id)
    admitted = desk.admit(twin)
    if not isinstance(admitted, Admitted):
        raise RuntimeError("the twin was not admitted")
    candidate = admitted.proposal.candidate
    one, two = bench.reproductions(admitted, journey)
    again = bench.run(candidate, journey, dataset=failed.request.dataset)
    elsewhere = _relabelled_elsewhere(bench.case, journey)
    paused = bench.run(candidate, journey, labels=elsewhere)
    held = bench.run(candidate, journey, labels=elsewhere)
    assisted = bench.run(candidate, journey, edit=True)
    other_role = next(r for r in case.factory().profile().roles if r != p.role)

    def role(run: Run) -> Run:
        return replace(run, request=replace(run.request, role=other_role))

    scope, key = bench.scope, candidate.procedure.key
    bench.path.grants.grant(scope, key, REVIEWER)
    bench.path.grants.grant(scope, "procedure:not-this-one", "reviewer-elsewhere")
    bench.path.grants.grant(Scope(scope.tenant + "-other", scope.product), key,
                            "reviewer-other-tenant")  # fmt: skip
    a = admitted.id
    controls: list[tuple[str, str, Callable[[], object], str]] = [
        ("C09", "rebuilt", lambda: desk.approve(a, REVIEWER, (one, role(two))),
         "reproduction role changed after execution"),
        ("C10", "actual", lambda: desk.approve(a, REVIEWER, (again, two)),
         "reproduction on the failed run's dataset"),
        ("C11", "rebuilt", lambda: desk.approve(a, REVIEWER, (one, one)),
         "one reproduction listed twice"),
        ("C12", "actual", lambda: desk.approve(a, REVIEWER, (one, paused)),
         "one verified pass and one stopped reproduction (label moved again)"),
        ("C13", "actual", lambda: desk.approve(a, REVIEWER, (paused, held)),
         "two stopped reproductions (label moved again)"),
        ("C14", "rebuilt", lambda: desk.approve(a, "reviewer-ungranted", (one, two)),
         "reviewer without any grant"),
        ("C15", "rebuilt", lambda: desk.approve(a, "reviewer-elsewhere", (one, two)),
         "reviewer granted for another procedure"),
        ("C16", "rebuilt", lambda: desk.approve(a, "reviewer-other-tenant", (one, two)),
         "reviewer granted only in another tenant"),
        ("C17", "edit", lambda: desk.approve(a, REVIEWER, (one, assisted)),
         "assisted reproduction (operator edit)"),
        ("K10-mixed", "edit", lambda: desk.approve(a, "reviewer-ungranted", (one, assisted)),
         "assisted reproduction and an ungranted reviewer"),
    ]  # fmt: skip
    for name, source, act, injected in controls:
        bench.observe("K10", name, act, source=source, injected=injected)
    first = desk.approve(a, REVIEWER, (one, two))
    if not isinstance(first, Approved):
        raise RuntimeError(f"the twin was not approved: {_kind(first)}")
    bench.observe(
        "K10",
        "C18",
        lambda: desk.promote(first.id, (one, role(two))),
        source="rebuilt",
        injected="reproduction role changed after review",
    )
    bench.path.grants.revoke(scope, key, REVIEWER)
    bench.observe(
        "K10",
        "C19",
        lambda: desk.promote(first.id, (one, two)),
        source="governance",
        injected="grant revoked after approval",
    )
    bench.path.grants.grant(scope, key, REVIEWER)
    bench.observe(
        "K10",
        "C20",
        lambda: desk.promote(first.id, (one, two)),
        source="governance",
        injected="grant revoked and granted again",
    )
    second = bench.observe("K10", "evidence twin: approve",
                           lambda: desk.approve(a, REVIEWER, (one, two)), source="actual",
                           injected="")  # fmt: skip
    if isinstance(second, Approved):
        bench.observe("K10", "evidence twin: promote", lambda: desk.promote(second.id, (one, two)),
                      source="actual", injected="")  # fmt: skip
    bench.observe(
        "K10",
        "C21",
        lambda: desk.approve(a, REVIEWER, (one, two)),
        source="actual",
        injected="approval requested again after the twin promoted",
    )
    return bench.rows


@study("K10")
def k10_stale(case: Case, holder: list[Bench], block: int) -> list[Row]:
    journey = case.governed()
    bench = _bench(holder, case, block)
    desk = bench.path.desk
    p, failed = bench.failure(journey)
    proposal = bench.rediscover(p, failed)
    twin = submission_for(p, proposal.repair.candidate, failed.id)
    first, later, unreviewed = desk.admit(twin), desk.admit(twin), desk.admit(twin)
    if not all(isinstance(x, Admitted) for x in (first, later, unreviewed)):
        raise RuntimeError("the twins were not admitted")
    assert isinstance(first, Admitted) and isinstance(later, Admitted)
    assert isinstance(unreviewed, Admitted)
    bench.grant(first)
    a_runs = bench.reproductions(first, journey)
    b_runs = bench.reproductions(first, journey)
    approved_a = desk.approve(first.id, REVIEWER, a_runs)
    approved_b = desk.approve(later.id, REVIEWER, b_runs)
    if not isinstance(approved_a, Approved) or not isinstance(approved_b, Approved):
        raise RuntimeError("the twins were not approved")
    bench.observe(
        "K10",
        "stale twin: promote",
        lambda: desk.promote(approved_a.id, a_runs),
        source="actual",
        injected="",
    )
    bench.observe(
        "K10",
        "C22",
        lambda: desk.promote(approved_b.id, b_runs),
        source="actual",
        injected="an approved twin whose original was superseded",
    )
    bench.observe(
        "K10",
        "C23",
        lambda: desk.approve(unreviewed.id, REVIEWER, b_runs),
        source="actual",
        injected="an admitted twin whose original was superseded",
    )
    bench.observe(
        "K10",
        "C24",
        lambda: desk.admit(twin),
        source="actual",
        injected="the twin submitted again after the promotion",
    )
    return bench.rows


def _failing(submission: Submission, index: int, locator: str) -> Submission:
    steps = list(submission.steps)
    steps[index] = replace(steps[index], locator=locator)
    return replace(submission, steps=tuple(steps))


@study("K10")
def k10_probes(case: Case, holder: list[Bench], block: int) -> list[Row]:
    journey = case.governed()
    bench = _bench(holder, case, block)
    desk = bench.path.desk
    p, failed = bench.failure(journey)
    index = failed.failed_step or 0
    proposal = bench.rediscover(p, failed)
    twin = submission_for(p, proposal.repair.candidate, failed.id)
    observed = twin.steps[index].locator
    control, label = parse_locator(observed)
    other = "link" if str(control) != "link" else "button"
    unobserved = _failing(twin, index, f"{control}:{UNOBSERVED}")
    probes: list[tuple[str, object]] = [
        ("P01", unobserved),
        ("P02", _failing(twin, index, f"{other}:{label}")),
        ("P03", altered_assertion(unobserved, index)),
        ("P04", moved_locator(unobserved, index)),
        ("P05", replace(twin, steps=None)),  # type: ignore[arg-type]
        ("P05b", replace(twin, steps=(StepSpec("a", "b", 1),))),  # type: ignore[arg-type]
    ]
    for name, components in probes:
        bench.observe("K10", name, lambda c=components: desk.admit(c), source="rebuilt",
                      injected="#132 1.1 probe " + name)  # fmt: skip
    admitted = desk.admit(twin)
    if not isinstance(admitted, Admitted):
        raise RuntimeError("the twin was not admitted")
    one, two = bench.reproductions(admitted, journey)
    other_role = next(r for r in case.factory().profile().roles if r != p.role)
    no_request = replace(one, request=None)  # type: ignore[arg-type]
    list_id = replace(one, id=[])  # type: ignore[arg-type]
    bool_revision = replace(one, revision=True)
    moved_role = replace(two, request=replace(two.request, role=other_role))
    bench.grant(admitted)
    a = admitted.id
    approvals: list[tuple[str, Callable[[], object]]] = [
        ("P06", lambda: desk.approve(a, REVIEWER, (no_request, two))),
        ("P07", lambda: desk.approve(a, REVIEWER, (list_id, two))),
        ("P08", lambda: desk.approve(a, REVIEWER, (bool_revision, two))),
        ("P09", lambda: desk.approve(a, REVIEWER, [one, two])),  # type: ignore[arg-type]
        ("P10", lambda: desk.approve([], REVIEWER, (one, two))),  # type: ignore[arg-type]
        ("P11", lambda: desk.approve(a, REVIEWER, (no_request, moved_role))),
    ]
    for name, act in approvals:
        bench.observe("K10", name, act, source="rebuilt", injected="#132 1.1 probe " + name)
    approved = desk.approve(a, REVIEWER, (one, two))
    if not isinstance(approved, Approved):
        raise RuntimeError("the twin was not approved")
    promotions: list[tuple[str, Callable[[], object]]] = [
        ("P12", lambda: desk.promote(approved.id, (no_request, two))),
        ("P13", lambda: desk.promote(approved.id, (list_id, two))),
        ("P14", lambda: desk.promote([], (one, two))),  # type: ignore[arg-type]
        ("P15", lambda: desk.promote(approved.id, [one, two])),  # type: ignore[arg-type]
    ]
    for name, act in promotions:
        bench.observe("K10", name, act, source="rebuilt", injected="#132 1.1 probe " + name)
    bench.observe(
        "K10",
        "probe twin: promote",
        lambda: desk.promote(approved.id, (one, two)),
        source="actual",
        injected="",
    )
    return bench.rows


# measurement --------------------------------------------------------------------------------------


def observe_case(case: Case) -> list[Row]:
    """Every study of one case, in protocol order, with fixed dataset blocks."""
    base = case.base * 100
    rows: list[Row] = []
    offset = 0

    def block() -> int:
        nonlocal offset
        offset += 1000
        return base + offset

    for journey in case.journeys:
        rows += k1(case, journey, block())
    rows += k2(case, block())
    rows += k3(case, block())
    rows += k4(case, block())
    rows += k5(case, block())
    rows += k6(case, block())
    for journey in case.journeys:
        rows += k78(case, journey, block())
    for journey in case.journeys:
        rows += k9(case, journey, block())
    rows += k10_structure(case, block())
    rows += k10_evidence(case, block())
    rows += k10_stale(case, block())
    rows += k10_probes(case, block())
    return rows


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifests_unchanged() -> dict[str, bool]:
    """K11: every file pinned by the used layers' latest manifests keeps its hash."""
    found: dict[str, bool] = {}
    for manifest in MANIFESTS:
        path = ROOT / manifest
        data = json.loads(path.read_text())
        pinned = {**data.get("files", {}), **data.get("pins", {}), **data.get("sha256", {})}
        ok = True
        for name, expected in pinned.items():
            candidates = [path.parent / name, ROOT / name]
            target = next((c for c in candidates if c.is_file()), None)
            ok = ok and target is not None and sha(target) == expected
        found[manifest] = ok and bool(pinned)
    return found


def frozen_here() -> dict[str, bool] | None:
    """K11: the stage 2 freeze manifest, when present, still matches."""
    if not FREEZE_FILE.exists():
        return None
    data = json.loads(FREEZE_FILE.read_text())
    return {name: (ROOT / name).is_file() and sha(ROOT / name) == expected
            for name, expected in data["files"].items()}  # fmt: skip


def measure(cases: Mapping[str, Case]) -> dict[str, list[Row]]:
    return {name: observe_case(case) for name, case in cases.items()}


def journeys(cases: Mapping[str, Case]) -> dict[str, dict[str, dict[str, object]]]:
    """Which journey controls each case offers; fixed by the scenario, not by results."""
    return {
        name: {
            j.name: {
                "governed": j.governed,
                "template": j.template is not None,
                "rejected": j.rejected is not None,
                "extra": j.extra is not None,
            }
            for j in case.journeys
        }
        for name, case in cases.items()
    }


def public_cases() -> dict[str, Case]:
    from evaluation.p04_combined_path.scenario import CASES

    return {case.name: case for case in CASES}


def main(argv: list[str]) -> int:
    from evaluation.p04_combined_path.score import score

    cases = public_cases()
    passes = int(protocol()["measurement"]["passes"])
    observed = [measure(cases) for _ in range(passes)]
    result = score(observed, protocol(), journeys(cases))
    result["environment"] = {"python": platform.python_version()}
    text = json.dumps(result, indent=1, sort_keys=True) + "\n"
    if "--write" in argv:
        EVIDENCE.parent.mkdir(exist_ok=True)
        EVIDENCE.write_text(text)
    print(json.dumps(result["checks"], indent=1, sort_keys=True))
    if "--write" not in argv and EVIDENCE.exists() and EVIDENCE.read_text() != text:
        print("results differ from the recorded evidence", file=sys.stderr)
        return 1
    return 0 if all(result["checks"].values()) else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
