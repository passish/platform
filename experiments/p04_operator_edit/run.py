"""Measurement harness for #127 on the two public synthetic targets (offline, deterministic).

Usage from the repository root::

    uv run --frozen python -m experiments.p04_operator_edit.run           # compare
    uv run --frozen python -m experiments.p04_operator_edit.run --write   # rewrite evidence

Each study reuses the frozen #111 ``Study`` (discovery, approved decision, replayer and
gate) and composes the unchanged #120 ``Clarifications``, #121 ``ResilientReplayer``,
#119 ledger and ``VerifiedGate`` and the integration ``Pipeline`` and
``IntegratedGate``. Edits go only through ``EditedReplay``. Acceptance checks V1-V8 are
defined in protocol.json and were fixed before the first measurement.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from experiments.p04_clarification.ledger import Clarifications
from experiments.p04_discovery.port import Application, Locator, Observation, Profile
from experiments.p04_integration.attempts import AttemptBook, admit
from experiments.p04_integration.gate import IntegratedGate, approve_admitted
from experiments.p04_integration.pipeline import Executed, Pipeline
from experiments.p04_learning.claims import Scope
from experiments.p04_operator_edit.edit import MAX_LENGTH, Edit, Operators, current_value
from experiments.p04_operator_edit.session import EditedExecution, EditedReplay
from experiments.p04_promotion.authority import Grants
from experiments.p04_promotion.evidence import Ledger, record_to_document
from experiments.p04_promotion.gate import Approval, VerifiedGate, approve
from experiments.p04_replay.evaluation.recorder import records
from experiments.p04_replay.plan import Plan, Slot, SlotKind, parse_locator
from experiments.p04_replay.repair import Gate, Proposal, diagnose
from experiments.p04_replay.replay import Request, Run
from experiments.p04_replay.run import Study
from experiments.p04_replay.scenario import HARBOR, SEED
from experiments.p04_replay.scenario import Target as Spec
from experiments.p04_resilient_replay.attempt import Phase
from experiments.p04_resilient_replay.evaluation.faults import Interrupting
from experiments.p04_resilient_replay.resilient import ResilientReplayer

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE / "evidence" / "results.json"
ROOT = HERE.parents[1]
PROTOCOL = "p04-operator-edit-1"
OPERATOR = "operator-{}"
REVIEWER = "reviewer-{}"
MANIFESTS = {
    "p04_replay": "freeze-1.1.json",
    "p04_promotion": "freeze-1.1.json",
    "p04_clarification": "freeze-1.1.json",
    "p04_resilient_replay": "freeze.json",
}


class Counting:
    """Counts port calls, to show a refused edit never reaches the target."""

    def __init__(self, app: Application) -> None:
        self._app = app
        self.calls = 0

    def profile(self) -> Profile:
        self.calls += 1
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        self.calls += 1
        return self._app.reset(dataset=dataset, role=role)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        self.calls += 1
        return self._app.act(locator, inputs)


class Bench:
    """A frozen #111 study composed with #120, #121, #119, the integration and edits."""

    def __init__(self, spec: Spec, label: str) -> None:
        self.spec = spec
        self.study = Study(spec, label)
        knowledge = self.study.session.knowledge
        self.clarifications = Clarifications(knowledge)
        self.layer = ResilientReplayer(self.study.replayer)
        self.ledger, self.book, self.grants = Ledger(), AttemptBook(), Grants()
        self.verified = VerifiedGate(self.study.gate, self.ledger, self.grants)
        self.gate = IntegratedGate(self.verified, self.book, self.clarifications)
        self.pipeline = Pipeline(self.clarifications, self.layer, self.ledger, self.book)
        self.operators = Operators()
        self.edits = EditedReplay(self.pipeline, self.operators)
        self.operator = OPERATOR.format(spec.name.lower())
        self.reviewer = REVIEWER.format(spec.name.lower())
        self.log: list[dict[str, object]] = []

    def relabelled(self) -> Application:
        spec = self.spec
        return self.study.factory(release=spec.relabel_release, labels=dict(spec.relabel))

    def request(self, p: Plan, dataset: str) -> Request:
        return Request(self.spec.scope, p.role, dataset)

    def edit(self, p: Plan, dataset: str, slot: Slot, replacement: str) -> Edit:
        expected = current_value(p, slot, self.request(p, dataset))
        return Edit(
            self.spec.scope, p.procedure.key, p.digest, p.role, dataset, slot.step, slot.name,
            expected, replacement, self.operator,
        )  # fmt: skip

    def plain(self, phase: str, p: Plan, app: Application, dataset: str) -> Executed:
        result = self.pipeline.execute(p, app, self.request(p, dataset), read=lambda: records(app))
        if not isinstance(result, Executed):
            raise RuntimeError(f"{phase}: held by #120: {result.decision}")
        self._log(phase, result, None)
        return result

    def edited(
        self,
        phase: str,
        p: Plan,
        app: Application,
        edit: Edit,
        *,
        wrap: Callable[[Application], Application] | None = None,
    ) -> EditedExecution:
        result = self.edits.execute(
            p, app, self.request(p, edit.dataset), edit, read=lambda: records(app), wrap=wrap
        )
        if not isinstance(result, EditedExecution):
            raise RuntimeError(f"{phase}: held by #120: {result.decision}")
        self._log(phase, result.executed, result.binding.record.id)
        return result

    def _log(self, phase: str, result: Executed, edit: str | None) -> None:
        attempt = result.attempt
        self.log.append(
            {
                "phase": phase,
                "attempt": attempt.id,
                "run": attempt.run.id,
                "procedure": attempt.run.key,
                "revision": attempt.run.revision,
                "dataset": attempt.run.dataset,
                "outcome": str(attempt.outcome),
                "completion": str(attempt.completion),
                "delivery": str(attempt.delivery),
                "cleanup": str(attempt.cleanup),
                "interventions": [[i.actor, i.step, str(i.kind)] for i in attempt.interventions],
                "verdict": str(result.evidence.verdict),
                "edit": edit,
            }
        )

    def state(self) -> tuple[object, ...]:
        return (
            self.ledger.seals(),
            len(self.book),
            len(self.edits.log),
            frozenset(self.study.gate.consumed),
            len(self.study.gate.promotions),
            len(self.verified.promotions),
            len(self.gate.promotions),
            len(self.study.replayer.runs),
            len(self.layer.attempts),
            len(self.layer.journal.entries),
        )

    def refuse_edit(self, p: Plan, request: Request, edit: Edit) -> str:
        """Try an edit that must be refused before dispatch; report the state check."""
        app = Counting(self.relabelled())
        before = self.state()
        try:
            self.edits.execute(p, app, request, edit, read=lambda: records(app))
        except ValueError as error:
            kept = "unchanged" if self.state() == before and app.calls == 0 else "CHANGED"
            return f"refused ({kept}): {error}"
        return "accepted"

    def refuse_promotion(
        self, proposal: Proposal, runs: tuple[Run, ...], approval: Approval
    ) -> dict[str, str]:
        """Both integrated entry points on input that must be refused."""
        current = proposal.plan.procedure
        outcomes: dict[str, str] = {}
        for name in ("approve_admitted", "IntegratedGate.promote"):
            before = self.state()
            try:
                if name == "approve_admitted":
                    approve_admitted(
                        self.reviewer, proposal, current, runs, book=self.book,
                        ledger=self.ledger, grants=self.grants,
                        clarifications=self.clarifications,
                    )  # fmt: skip
                else:
                    self.gate.promote(proposal, current=current, runs=runs, approval=approval)
            except ValueError as error:
                kept = "unchanged" if self.state() == before else "CHANGED"
                outcomes[name] = f"refused ({kept}): {error}"
            else:
                outcomes[name] = "accepted"
        return outcomes

    def verified_alone(self, proposal: Proposal, runs: tuple[Run, ...], approval: Approval) -> str:
        """The #119 gate alone on a throwaway frozen gate (negative control)."""
        throwaway = VerifiedGate(Gate(self.study.session.knowledge), self.ledger, self.grants)
        try:
            throwaway.promote(
                proposal, current=proposal.plan.procedure, runs=runs, approval=approval
            )
        except ValueError as error:
            return f"refused: {error}"
        return "accepted"


def _number_slot(p: Plan) -> Slot:
    return next(s for s in p.slots if s.kind is SlotKind.NUMBER)


def _permitted(p: Plan, slot: Slot, current: str) -> str:
    """The approved bound value, which differs from the demonstrated value here."""
    pinned = next(c for c in p.constraints if c.subject == slot.field)
    value = str(pinned.value)
    if value == current:
        raise RuntimeError("the approved bound equals the current value")
    return value


def _outside(p: Plan, slot: Slot) -> str:
    pinned = next(c for c in p.constraints if c.subject == slot.field)
    assert pinned.value is not None
    return str(pinned.value + 1 if str(pinned.bound) == "max" else pinned.value - 1)


def _prepare(bench: Bench) -> tuple[Plan, Run, Proposal]:
    """Original failure of the numbered procedure on the relabel release, then diagnose."""
    p = next(p for p in bench.study.plans if any(s.kind is SlotKind.NUMBER for s in p.slots))
    original = bench.plain("original", p, bench.relabelled(), "fresh-303").attempt.run
    bench.study.session.explore(bench.relabelled())
    proposal = diagnose(p, original, bench.study.session)
    if not isinstance(proposal, Proposal):
        raise RuntimeError(f"{p.procedure.key}: no proposal: {proposal}")
    return p, original, proposal


def _valid(bench: Bench, candidate: Plan, slot: Slot, result: EditedExecution) -> dict[str, Any]:
    attempt, binding, record = result.executed.attempt, result.binding, result.binding.record
    request = bench.request(candidate, record.dataset)
    current = current_value(candidate, slot, request)
    replacement = _permitted(candidate, slot, current)
    field = slot.name.split(".", 1)[1]
    sent = [
        dict(d.inputs).get(field)
        for d in attempt.dispatches
        if d.phase is Phase.INTENT and d.step == slot.step
    ]
    document = record.document()
    return {
        "procedure": candidate.procedure.key,
        "slot": slot.name,
        "outcome": str(attempt.outcome),
        "completion": str(attempt.completion),
        "interventions": [[i.actor, i.step, str(i.kind)] for i in attempt.interventions],
        "dispatched_replacement": sent == [replacement]
        and dict(attempt.run.bindings)[slot.name] == replacement,
        "edited_step_actor": [d.actor for d in attempt.dispatches if d.step == slot.step][0],
        "binding_dispatched": binding.dispatched,
        "record": {k: v for k, v in document.items() if k not in ("before", "after")},
        "commitments_differ": record.before != record.after,
        "raw_values_absent": current not in document.values()
        and replacement not in document.values(),
        "verdict": str(result.executed.evidence.verdict),
    }


def study_target(spec: Spec) -> dict[str, Any]:
    bench = Bench(spec, f"{spec.name}-operator-edit")
    p, _, proposal = _prepare(bench)
    candidate = proposal.candidate
    key = candidate.procedure.key
    slot = _number_slot(candidate)
    app = bench.relabelled()
    plan_before = (candidate.digest, tuple(s.assertion for s in candidate.procedure.steps))
    bench.operators.grant(spec.scope, key, candidate.role, bench.operator)
    bench.grants.grant(spec.scope, key, bench.reviewer)

    def edit_for(at: str, **changes: object) -> Edit:
        current = current_value(candidate, slot, bench.request(candidate, at))
        base = bench.edit(candidate, at, slot, _permitted(candidate, slot, current))
        return replace(base, **changes)  # type: ignore[arg-type]

    # V2 refusals before dispatch ----------------------------------------------------
    refusals: dict[str, str] = {}
    d = "fresh-350"
    req = bench.request(candidate, d)
    other_role = next(r for r in app.profile().roles if r != candidate.role)
    bench.operators.grant(spec.scope, key, other_role, "operator-other-role")
    bench.operators.grant(spec.scope, key, candidate.role, "operator-revoked")
    bench.operators.revoke(spec.scope, key, candidate.role, "operator-revoked")
    row = next(s for s in candidate.slots if s.kind is SlotKind.ROW)
    other_step = next(i for i in range(len(candidate.procedure.steps)) if i != slot.step)
    current = current_value(candidate, slot, req)
    cases: dict[str, tuple[Request, Edit]] = {
        "stale expected value": (req, edit_for(d, expected=_outside(candidate, slot))),
        "unknown input": (req, edit_for(d, slot=f"s{slot.step}.unknown")),
        "input on another step": (req, edit_for(d, step=other_step)),
        "step out of range": (req, edit_for(d, step=len(candidate.procedure.steps))),
        "boolean step": (req, edit_for(d, step=True)),
        "row input": (req, edit_for(d, step=row.step, slot=row.name, expected=row.demonstrated)),
        "kind as plain text": (req, edit_for(d, kind="replace_input")),
        "ungranted actor": (req, edit_for(d, actor="operator-ungranted")),
        "automation identity": (req, edit_for(d, actor="Replayer")),
        "padded actor": (req, edit_for(d, actor=f" {bench.operator}")),
        "grant for another role": (req, edit_for(d, actor="operator-other-role")),
        "revoked grant": (req, edit_for(d, actor="operator-revoked")),
        "another procedure": (req, edit_for(d, procedure="procedure:not-this-one")),
        "stale plan digest": (req, edit_for(d, digest=p.digest)),
        "edit for another tenant": (
            req, edit_for(d, scope=Scope(spec.scope.tenant + "-other", spec.scope.product))
        ),
        "edit for another product": (
            req, edit_for(d, scope=Scope(spec.scope.tenant, spec.scope.product + "-other"))
        ),
        "request in another role": (
            replace(req, role=other_role), edit_for(d, role=other_role)
        ),
        "edit for another dataset": (req, edit_for(d, dataset="fresh-351")),
        "request already overridden": (replace(req, overrides=((slot.name, current),)),
                                       edit_for(d)),
        "replacement equals current": (req, edit_for(d, replacement=current)),
        "replacement outside approved bound": (
            req, edit_for(d, replacement=_outside(candidate, slot))
        ),
        "signed number": (req, edit_for(d, replacement="-1")),
        "leading zero": (req, edit_for(d, replacement="0" + current)),
        "too long": (req, edit_for(d, replacement="1" * (MAX_LENGTH + 1))),
        "not text": (req, edit_for(d, replacement=int(current))),
    }  # fmt: skip
    choice = next((s for s in candidate.slots if s.kind is SlotKind.CHOICE), None)
    if choice is not None:
        cases["choice input"] = (
            req, edit_for(d, slot=choice.name, expected=choice.demonstrated)
        )  # fmt: skip
    for name, (request, edit) in cases.items():
        refusals[name] = bench.refuse_edit(candidate, request, edit)

    # V1 valid edit on the candidate ------------------------------------------------------
    valid = bench.edited("edited", candidate, app, edit_for("fresh-321"))
    v1 = _valid(bench, candidate, slot, valid)
    v1["plan_unchanged"] = plan_before == (
        candidate.digest, tuple(s.assertion for s in candidate.procedure.steps)
    )  # fmt: skip

    # V6 evaluator independence --------------------------------------------------------
    genuine = bench.plain("genuine", candidate, app, "fresh-311")
    edited_doc = record_to_document(valid.executed.evidence)
    plain_doc = record_to_document(genuine.evidence)
    v6 = {
        "evidence_fields_equal": sorted(edited_doc) == sorted(plain_doc),
        "evidence_has_no_edit_field": not any("edit" in k or "operator" in k for k in edited_doc),
        "genuine_run_has_no_edit_binding": bench.edits.log.for_run(genuine.attempt.run.id) is None,
        "edited_run_bound_once": bench.edits.log.for_run(valid.executed.attempt.run.id)
        == valid.binding,
        "edited_attempt_in_book": bench.book.get(valid.executed.attempt.run.id).completion.value,
    }

    # V5 interrupted attempts ------------------------------------------------------------
    submit = parse_locator(candidate.procedure.steps[slot.step].locator)[1]
    earlier = parse_locator(candidate.procedure.steps[slot.step - 1].locator)[1]
    after = bench.edited(
        "interrupted-after-edit", candidate, app, edit_for("fresh-331"),
        wrap=lambda port: Interrupting(port, submit, delivered=True),
    )  # fmt: skip
    before = bench.edited(
        "interrupted-before-edit", candidate, app, edit_for("fresh-332"),
        wrap=lambda port: Interrupting(port, earlier, delivered=False),
    )  # fmt: skip
    genuine_run = genuine.attempt.run
    interrupted: dict[str, Any] = {}
    for name, result in (("after the edited dispatch", after), ("before the edited step", before)):
        attempt = result.executed.attempt
        runs = (genuine_run, attempt.run)
        approval = approve(
            bench.reviewer, proposal, proposal.plan.procedure, runs, bench.ledger, bench.grants
        )
        interrupted[name] = {
            "outcome": str(attempt.outcome),
            "delivery": str(attempt.delivery),
            "completion": str(attempt.completion),
            "interventions": len(attempt.interventions),
            "binding_dispatched": result.binding.dispatched,
            "binding_outcome": str(result.binding.outcome),
            "refusals": bench.refuse_promotion(proposal, runs, approval),
        }

    # V3 integrated path refuses the assisted reproduction ------------------------------
    mixed = (genuine_run, valid.executed.attempt.run)
    approval = approve(
        bench.reviewer, proposal, proposal.plan.procedure, mixed, bench.ledger, bench.grants
    )
    v3: dict[str, Any] = {
        "verified_gate_alone": bench.verified_alone(proposal, mixed, approval),
        "refusals": bench.refuse_promotion(proposal, mixed, approval),
    }
    before_promotion = bench.state()
    v3["refusals_consumed_nothing"] = not before_promotion[3] and before_promotion[4:7] == (0, 0, 0)
    second = bench.plain("genuine", candidate, app, "fresh-313").attempt.run
    runs = (genuine_run, second)
    good = approve_admitted(
        bench.reviewer, proposal, proposal.plan.procedure, runs, book=bench.book,
        ledger=bench.ledger, grants=bench.grants, clarifications=bench.clarifications,
    )  # fmt: skip
    promoted = bench.gate.promote(
        proposal, current=proposal.plan.procedure, runs=runs, approval=good
    )
    v3["promoted_once"] = {
        "revision": [
            proposal.plan.procedure.revision,
            promoted.promotion.promotion.procedure.revision,
        ],
        "candidate": promoted.promotion.promotion.procedure == proposal.repair.candidate,
        "failure_kept": promoted.failure == proposal.repair.failure,
        "consumed_genuine_only": bench.study.gate.consumed == {genuine_run.id, second.id},
        "promotions": len(bench.gate.promotions),
    }  # fmt: skip

    # V4 edited original failure, separate study ---------------------------------------
    other = Bench(spec, f"{spec.name}-edited-original")
    op = next(p for p in other.study.plans if any(s.kind is SlotKind.NUMBER for s in p.slots))
    oslot = _number_slot(op)
    other.operators.grant(spec.scope, op.procedure.key, op.role, other.operator)
    ocurrent = current_value(op, oslot, other.request(op, "fresh-303"))
    oedit = other.edit(op, "fresh-303", oslot, _permitted(op, oslot, ocurrent))
    original = other.edited("edited-original", op, other.relabelled(), oedit)
    other.study.session.explore(other.relabelled())
    oproposal = diagnose(op, original.executed.attempt.run, other.study.session)
    v4: dict[str, Any] = {
        "outcome": str(original.executed.attempt.outcome),
        "interventions": len(original.executed.attempt.interventions),
        "verdict": str(original.executed.evidence.verdict),
    }
    if isinstance(oproposal, Proposal):
        oapp = other.relabelled()
        oruns = tuple(
            other.plain("genuine", oproposal.candidate, oapp, ds).attempt.run
            for ds in ("fresh-311", "fresh-312")
        )
        other.grants.grant(spec.scope, oproposal.candidate.procedure.key, other.reviewer)
        oapproval = approve(
            other.reviewer, oproposal, op.procedure, oruns, other.ledger, other.grants
        )
        v4["verified_gate_alone"] = other.verified_alone(oproposal, oruns, oapproval)
        v4["refusals"] = other.refuse_promotion(oproposal, oruns, oapproval)
    else:
        v4["refusals"] = {"diagnose": f"no proposal: {oproposal}"}

    # observation, not an acceptance check: a raw override bypasses edit attribution ------
    raw = bench.pipeline.execute(
        candidate, app,
        replace(bench.request(candidate, "fresh-361"), overrides=((slot.name, _permitted(
            candidate, slot, current)),)),
        read=lambda: records(app),
    )  # fmt: skip
    gap = "held"
    if isinstance(raw, Executed):
        try:
            admit(raw.record)
            gap = f"admitted as {raw.attempt.completion}"
        except ValueError as error:
            gap = f"refused: {error}"

    def refused(outcome: str) -> bool:
        return outcome.startswith("refused (unchanged)")

    interrupted_ok = all(
        all(refused(o) for o in v["refusals"].values()) and v["completion"] == "incomplete"
        for v in interrupted.values()
    )
    checks = {
        "V1": v1["outcome"] == "passed"
        and v1["completion"] == "assisted"
        and v1["interventions"] == [[bench.operator, slot.step, "approved"]]
        and v1["dispatched_replacement"]
        and v1["edited_step_actor"] == bench.operator
        and v1["binding_dispatched"]
        and v1["commitments_differ"]
        and v1["raw_values_absent"]
        and v1["plan_unchanged"],
        "V2": bool(refusals) and all(refused(o) for o in refusals.values()),
        "V3": v3["verified_gate_alone"] == "accepted"
        and all(refused(o) and "completion assisted" in o for o in v3["refusals"].values())
        and v3["refusals_consumed_nothing"]
        and all(v3["promoted_once"][k] for k in ("candidate", "failure_kept",
                                                  "consumed_genuine_only"))
        and v3["promoted_once"]["promotions"] == 1,
        "V4": v4["interventions"] == 1
        and v4.get("verified_gate_alone") == "accepted"
        and all(refused(o) and "assisted" in o for o in v4["refusals"].values()),
        "V5": interrupted_ok
        and interrupted["after the edited dispatch"]["binding_dispatched"]
        and interrupted["after the edited dispatch"]["delivery"] == "unconfirmed"
        and not interrupted["before the edited step"]["binding_dispatched"]
        and interrupted["before the edited step"]["interventions"] == 0,
        "V6": all(v6[k] for k in ("evidence_fields_equal", "evidence_has_no_edit_field",
                                  "genuine_run_has_no_edit_binding", "edited_run_bound_once"))
        and v6["edited_attempt_in_book"] == "assisted"
        and v1["verdict"] == "verified",
    }  # fmt: skip
    return {
        "checks": checks,
        "valid_edit": v1,
        "refusals": refusals,
        "integrated_path": v3,
        "edited_original_failure": v4,
        "interrupted": interrupted,
        "independence": v6,
        "observed_gap_raw_override": gap,
        "edit_log": [b.document() for b in bench.edits.log.bindings()]
        + [b.document() for b in other.edits.log.bindings()],
        "runs": bench.log + other.log,
    }


def _frozen() -> bool:
    for package, name in MANIFESTS.items():
        folder = ROOT / "experiments" / package
        manifest = json.loads((folder / name).read_text())
        pinned = {**manifest["files"], **manifest.get("pins", {})}
        for relative, expected in pinned.items():
            if hashlib.sha256((folder / relative).read_bytes()).hexdigest() != expected:
                return False
    combined = json.loads((ROOT / "experiments/p04_acceptance_next/freeze-1.json").read_text())
    return all(
        hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() == expected
        for relative, expected in combined["sha256"].items()
        if relative.startswith("experiments/p04_integration/")
    )


def measure_all() -> dict[str, Any]:
    targets = {spec.name: study_target(spec) for spec in (SEED, HARBOR)}
    checks = {
        name: all(bool(t["checks"][name]) for t in targets.values())
        for name in ("V1", "V2", "V3", "V4", "V5", "V6")
    }
    checks["V7"] = _frozen()
    return {"protocol": PROTOCOL, "checks": checks, "targets": targets}


def main(argv: list[str]) -> int:
    first = measure_all()
    second = measure_all()
    checks = dict(first.pop("checks"))
    second.pop("checks")
    checks["V8"] = json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    result = {"checks": checks, **first}
    text = json.dumps(result, indent=1, sort_keys=True) + "\n"
    if "--write" in argv:
        EVIDENCE.parent.mkdir(exist_ok=True)
        EVIDENCE.write_text(text)
    print(json.dumps(checks, indent=1, sort_keys=True))
    if "--write" not in argv and EVIDENCE.exists() and EVIDENCE.read_text() != text:
        print("results differ from the committed evidence", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
