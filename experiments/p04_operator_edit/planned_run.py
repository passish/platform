"""Measurement harness for #127 version 2 (planned orders) on the two public targets.

Usage from the repository root::

    uv run --frozen python -m experiments.p04_operator_edit.planned_run           # compare
    uv run --frozen python -m experiments.p04_operator_edit.planned_run --write   # rewrite

It reuses the frozen version 1 ``Bench`` (the #111 ``Study`` with #120, #121, #119
and the integration layers) and adds a ``PlannedReplay`` and ``PlannedGate``. Planned
row and choice values come from an evaluator-side oracle: a separate #111 replayer on
its own target instance. That replay is never recorded in the ledger, the attempt book
or the order book. Acceptance checks E1-E9 are in protocol-2.json and were fixed
before the first measurement.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from experiments.p04_discovery.port import Application
from experiments.p04_integration.gate import admitted
from experiments.p04_integration.pipeline import Executed
from experiments.p04_learning.claims import Scope
from experiments.p04_operator_edit.edit import Edit, current_value
from experiments.p04_operator_edit.planned import PlannedOrder, bind_order
from experiments.p04_operator_edit.planned_replay import (
    PlannedExecution,
    PlannedGate,
    PlannedReplay,
)
from experiments.p04_operator_edit.run import Bench, Counting
from experiments.p04_operator_edit.run import _frozen as frozen_v1
from experiments.p04_promotion.evidence import record_to_document
from experiments.p04_promotion.gate import approve
from experiments.p04_replay.evaluation.recorder import records
from experiments.p04_replay.plan import Plan, Slot, SlotKind, parse_locator
from experiments.p04_replay.repair import Proposal, diagnose
from experiments.p04_replay.replay import Policy, Replayer, Request, Run, Status
from experiments.p04_replay.scenario import HARBOR, SEED
from experiments.p04_replay.scenario import Target as Spec
from experiments.p04_resilient_replay.evaluation.faults import Interrupting

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE / "evidence" / "results-2.json"
ROOT = HERE.parents[1]
PROTOCOL = "p04-operator-edit-2"
ASSISTED = "assisted: operator replace_input"


class PlannedBench:
    """A version 1 bench plus a planned replay, a planned gate and an oracle."""

    def __init__(self, spec: Spec, label: str) -> None:
        self.base = Bench(spec, label)
        self.spec = spec
        self.planned = PlannedReplay(self.base.pipeline, self.base.operators)
        self.gate = PlannedGate(self.base.gate, self.planned.book)
        self.log: list[dict[str, object]] = []

    def oracle(self, p: Plan, dataset: str) -> dict[str, str]:
        """Default bindings from a separate replayer on its own instance (not recorded)."""
        study = self.base.study
        replayer = Replayer(study.session.knowledge, study.replayer.seen)
        run = replayer.run(p, self.base.relabelled(), Request(self.spec.scope, p.role, dataset))
        if run.status is not Status.PASSED:
            raise RuntimeError(f"oracle replay {dataset}: {run.reason}")
        return dict(run.bindings)

    def arguments(self, p: Plan, dataset: str) -> tuple[tuple[str, str], ...]:
        values = self.oracle(p, dataset)
        for slot in p.slots:
            if slot.kind is SlotKind.NUMBER:
                values[slot.name] = _bound(p, slot)
        return tuple(sorted(values.items()))

    def order(
        self, p: Plan, dataset: str, arguments: tuple[tuple[str, str], ...] = ()
    ) -> PlannedOrder:
        return self.planned.bind(
            p, Request(self.spec.scope, p.role, dataset, Policy.DEMONSTRATED, arguments)
        )

    def edit(self, p: Plan, order: PlannedOrder, slot: Slot, replacement: str) -> Edit:
        expected = dict(order.arguments).get(slot.name) or current_value(p, slot, order.request())
        return Edit(
            self.spec.scope, p.procedure.key, p.digest, p.role, order.dataset, slot.step,
            slot.name, expected, replacement, self.base.operator,
        )  # fmt: skip

    def run(
        self,
        phase: str,
        order: PlannedOrder,
        p: Plan,
        *,
        edit: Edit | None = None,
        wrap: Callable[[Application], Application] | None = None,
    ) -> PlannedExecution:
        app = self.base.relabelled()
        result = self.planned.execute(
            order, p, app, order.request(), read=lambda: records(app), edit=edit, wrap=wrap
        )
        if not isinstance(result, PlannedExecution):
            raise RuntimeError(f"{phase}: held by #120: {result.decision}")
        attempt = result.executed.attempt
        self.log.append(
            {
                "phase": phase,
                "order": order.id,
                "attempt": attempt.id,
                "run": attempt.run.id,
                "dataset": order.dataset,
                "arguments": [name for name, _ in order.arguments],
                "outcome": str(attempt.outcome),
                "completion": str(attempt.completion),
                "interventions": [[i.actor, i.step, str(i.kind)] for i in attempt.interventions],
                "verdict": str(result.executed.evidence.verdict),
                "edit": None if result.record.edit is None else result.record.edit.id,
            }
        )
        return result

    def state(self) -> tuple[object, ...]:
        return (*self.base.state(), len(self.planned.book.records()), len(self.planned.log))

    def refuse(self, order: PlannedOrder, p: Plan, request: Request, edit: Edit | None) -> str:
        app = Counting(self.base.relabelled())
        before = self.state()
        try:
            self.planned.execute(order, p, app, request, read=lambda: records(app), edit=edit)
        except ValueError as error:
            kept = "unchanged" if self.state() == before and app.calls == 0 else "CHANGED"
            return f"refused ({kept}): {error}"
        return "accepted"

    def refuse_promotion(self, proposal: Proposal, runs: tuple[Run, ...]) -> dict[str, str]:
        base = self.base
        current = proposal.plan.procedure
        approval = approve(base.reviewer, proposal, current, runs, base.ledger, base.grants)
        outcomes: dict[str, str] = {}
        for name in ("PlannedGate.approve", "PlannedGate.promote"):
            before = self.state()
            try:
                if name == "PlannedGate.approve":
                    self.gate.approve(
                        base.reviewer, proposal, current, runs, ledger=base.ledger,
                        grants=base.grants, clarifications=base.clarifications,
                    )  # fmt: skip
                else:
                    self.gate.promote(proposal, current=current, runs=runs, approval=approval)
            except ValueError as error:
                kept = "unchanged" if self.state() == before else "CHANGED"
                outcomes[name] = f"refused ({kept}): {error}"
            else:
                outcomes[name] = "accepted"
        return outcomes

    def integrated_alone(self, proposal: Proposal, runs: tuple[Run, ...]) -> str:
        """The frozen read-only integrated admission (negative control)."""
        base = self.base
        try:
            admitted(proposal, runs, base.book, base.ledger, base.clarifications)
        except ValueError as error:
            return f"refused: {error}"
        return "accepted"


def _number(p: Plan) -> Slot:
    return next(s for s in p.slots if s.kind is SlotKind.NUMBER)


def _bound(p: Plan, slot: Slot) -> str:
    pinned = next(c for c in p.constraints if c.subject == slot.field)
    return str(pinned.value)


def _outside(p: Plan, slot: Slot) -> str:
    pinned = next(c for c in p.constraints if c.subject == slot.field)
    assert pinned.value is not None
    return str(pinned.value + 1 if str(pinned.bound) == "max" else pinned.value - 1)


def _numbered(bench: PlannedBench) -> Plan:
    return next(
        p for p in bench.base.study.plans if any(s.kind is SlotKind.NUMBER for s in p.slots)
    )


def _proposal(bench: PlannedBench, p: Plan, original: Run) -> Proposal:
    bench.base.study.session.explore(bench.base.relabelled())
    proposal = diagnose(p, original, bench.base.study.session)
    if not isinstance(proposal, Proposal):
        raise RuntimeError(f"{p.procedure.key}: no proposal: {proposal}")
    return proposal


def _refused(outcome: str) -> bool:
    return outcome.startswith("refused (unchanged)")


def study_target(spec: Spec) -> dict[str, Any]:
    bench = PlannedBench(spec, f"{spec.name}-planned")
    base = bench.base
    p = _numbered(bench)
    original = bench.run("original", bench.order(p, "fresh-303"), p).executed.attempt.run
    proposal = _proposal(bench, p, original)
    candidate = proposal.candidate
    key, slot = candidate.procedure.key, _number(candidate)
    base.operators.grant(spec.scope, key, candidate.role, base.operator)
    base.grants.grant(spec.scope, key, base.reviewer)

    # E1 planned baseline ------------------------------------------------------------
    arguments = bench.arguments(candidate, "fresh-311")
    first = bench.run("planned-baseline", bench.order(candidate, "fresh-311", arguments), candidate)
    attempt = first.executed.attempt
    e1 = {
        "arguments": [name for name, _ in arguments],
        "outcome": str(attempt.outcome),
        "completion": str(attempt.completion),
        "bindings_equal_planned": dict(attempt.run.bindings) == dict(arguments),
        "verdict": str(first.executed.evidence.verdict),
        "planned_record_assisted": first.record.assisted,
    }

    # E2 planned edit -------------------------------------------------------------------
    edited_args = bench.arguments(candidate, "fresh-321")
    edited_order = bench.order(candidate, "fresh-321", edited_args)
    replacement = slot.demonstrated
    edited = bench.run(
        "planned-edit", edited_order, candidate,
        edit=bench.edit(candidate, edited_order, slot, replacement),
    )  # fmt: skip
    eattempt, record = edited.executed.attempt, edited.record.edit
    assert record is not None and edited.binding is not None
    document = record.document()
    e2 = {
        "outcome": str(eattempt.outcome),
        "completion": str(eattempt.completion),
        "interventions": [[i.actor, i.step, str(i.kind)] for i in eattempt.interventions],
        "other_planned_values_kept": dict(eattempt.run.bindings)
        == {**dict(edited_args), slot.name: replacement},
        "kind": str(record.kind),
        "dispatched": edited.binding.dispatched,
        "raw_values_absent": _bound(candidate, slot) not in document.values()
        and replacement not in document.values(),
        "order_unchanged": edited_order.arguments == edited_args,
        "verdict": str(edited.executed.evidence.verdict),
        "evidence_fields_equal": sorted(record_to_document(edited.executed.evidence))
        == sorted(record_to_document(first.executed.evidence)),
    }

    # E3 refusals before dispatch ------------------------------------------------------
    d = "fresh-350"
    order = bench.order(candidate, d, bench.arguments(candidate, d))
    baseline = order.request()
    changed = tuple((k, replacement if k == slot.name else v) for k, v in order.arguments)
    row = next(s for s in candidate.slots if s.kind is SlotKind.ROW)
    other_row = tuple((k, v + " X" if k == row.name else v) for k, v in order.arguments)
    forged = replace(order, arguments=changed)
    good = bench.edit(candidate, order, slot, replacement)
    cases: dict[str, tuple[PlannedOrder, Plan, Request, Edit | None]] = {
        "unattributed number change": (
            order, candidate, replace(baseline, overrides=changed), None
        ),
        "unattributed row change": (order, candidate, replace(baseline, overrides=other_row), None),
        "unattributed change with an edit": (
            order, candidate, replace(baseline, overrides=changed), good
        ),
        "reordered arguments": (
            order, candidate, replace(baseline, overrides=tuple(reversed(order.arguments))), None
        ),
        "missing planned argument": (
            order, candidate, replace(baseline, overrides=order.arguments[1:]), None
        ),
        "extra argument on an unplanned order": (
            bench.order(candidate, "fresh-352"), candidate,
            Request(spec.scope, candidate.role, "fresh-352", overrides=((slot.name, replacement),)),
            None,
        ),
        "boundary policy": (order, candidate, replace(baseline, policy=Policy.BOUNDARY), None),
        "another dataset": (order, candidate, replace(baseline, dataset="fresh-351"), None),
        "forged order": (forged, candidate, forged.request(), None),
        "order for the pre-repair revision": (order, p, baseline, None),
        "stale edit (default, not planned)": (
            order, candidate, baseline, replace(good, expected=slot.demonstrated)
        ),
        "kind as plain text": (order, candidate, baseline, replace(good, kind="replace_input")),
        "replacement not text": (order, candidate, baseline, replace(good, replacement=1)),
        "replacement outside bound": (
            order, candidate, baseline, replace(good, replacement=_outside(candidate, slot))
        ),
        "row input": (
            order, candidate, baseline,
            replace(good, step=row.step, slot=row.name, expected=dict(order.arguments)[row.name]),
        ),
        "unknown input": (order, candidate, baseline, replace(good, slot=f"s{slot.step}.unknown")),
        "ungranted actor": (order, candidate, baseline, replace(good, actor="operator-ungranted")),
        "edit for another dataset": (
            order, candidate, baseline, replace(good, dataset="fresh-351")
        ),
    }  # fmt: skip
    choice = next((s for s in candidate.slots if s.kind is SlotKind.CHOICE), None)
    if choice is not None:
        cases["choice input"] = (
            order, candidate, baseline,
            replace(good, slot=choice.name, expected=dict(order.arguments)[choice.name]),
        )  # fmt: skip
    refusals = {name: bench.refuse(*case) for name, case in cases.items()}
    bench.run("baseline-once", order, candidate)
    refusals["order executed twice"] = bench.refuse(order, candidate, baseline, None)

    # E4 bind refusals --------------------------------------------------------------------
    knowledge = base.study.session.knowledge
    req = Request(spec.scope, candidate.role, "fresh-360")
    other_role = next(r for r in base.relabelled().profile().roles if r != candidate.role)
    bind_cases: dict[str, Request] = {
        "unknown input": replace(req, overrides=((f"s{slot.step}.unknown", "1"),)),
        "duplicate input": replace(req, overrides=((slot.name, "1"), (slot.name, "2"))),
        "value not text": replace(req, overrides=((slot.name, 1),)),  # type: ignore[arg-type]
        "invalid number": replace(req, overrides=((slot.name, "1.5"),)),
        "number outside bound": replace(req, overrides=((slot.name, _outside(candidate, slot)),)),
        "another tenant": replace(
            req, scope=Scope(f"{spec.scope.tenant}-other", spec.scope.product)
        ),
        "another role": replace(req, role=other_role),
    }  # fmt: skip
    binds: dict[str, str] = {}
    for name, request in bind_cases.items():
        before = bench.state()
        try:
            bind_order(candidate, request, knowledge=knowledge, order_id="order-probe")
            binds[name] = "accepted"
        except ValueError as error:
            binds[name] = (
                f"refused ({'unchanged' if bench.state() == before else 'CHANGED'}): {error}"
            )
    before_orders = len(bench.planned.book.orders())
    try:
        bench.order(candidate, "fresh-311")
        binds["duplicate revision and dataset"] = "accepted"
    except ValueError as error:
        kept = len(bench.planned.book.orders()) == before_orders
        binds["duplicate revision and dataset"] = (
            f"refused ({'unchanged' if kept else 'CHANGED'}): {error}"
        )

    # E7 interrupted planned edit ------------------------------------------------------
    iorder = bench.order(candidate, "fresh-331", bench.arguments(candidate, "fresh-331"))
    submit = parse_locator(candidate.procedure.steps[slot.step].locator)[1]
    interrupted = bench.run(
        "planned-edit-interrupted", iorder, candidate,
        edit=bench.edit(candidate, iorder, slot, replacement),
        wrap=lambda port: Interrupting(port, submit, delivered=True),
    )  # fmt: skip
    one = first.executed.attempt.run
    e7 = {
        "outcome": str(interrupted.executed.attempt.outcome),
        "delivery": str(interrupted.executed.attempt.delivery),
        "dispatched": interrupted.binding is not None and interrupted.binding.dispatched,
        "planned_record_assisted": interrupted.record.assisted,
        "refusals": bench.refuse_promotion(proposal, (one, interrupted.executed.attempt.run)),
    }

    # E5 promotion ----------------------------------------------------------------------
    lapp = base.relabelled()
    legacy = base.pipeline.execute(
        candidate, lapp,
        Request(spec.scope, candidate.role, "fresh-361", overrides=((slot.name, replacement),)),
        read=lambda: records(lapp),
    )  # fmt: skip
    assert isinstance(legacy, Executed)
    e5: dict[str, Any] = {
        "integrated_alone_legacy_raw_override": bench.integrated_alone(
            proposal, (one, legacy.attempt.run)
        ),
        "edited": bench.refuse_promotion(proposal, (one, eattempt.run)),
        "legacy": bench.refuse_promotion(proposal, (one, legacy.attempt.run)),
    }
    state = bench.state()
    e5["refusals_consumed_nothing"] = not state[3] and state[4:7] == (0, 0, 0)
    second = bench.run(
        "planned-baseline",
        bench.order(candidate, "fresh-313", bench.arguments(candidate, "fresh-313")),
        candidate,
    ).executed.attempt.run  # fmt: skip
    runs = (one, second)
    approval = bench.gate.approve(
        base.reviewer, proposal, proposal.plan.procedure, runs, ledger=base.ledger,
        grants=base.grants, clarifications=base.clarifications,
    )  # fmt: skip
    promoted = bench.gate.promote(
        proposal, current=proposal.plan.procedure, runs=runs, approval=approval
    )
    e5["promoted_once"] = {
        "candidate": promoted.promotion.promotion.procedure == proposal.repair.candidate,
        "failure_kept": promoted.failure == proposal.repair.failure,
        "consumed_planned_baselines_only": base.study.gate.consumed == {one.id, second.id},
        "promotions": len(base.gate.promotions),
    }

    # E6 original failures: legacy and edited, separate studies -------------------------
    e6: dict[str, Any] = {}
    for kind in ("legacy", "edited"):
        other = PlannedBench(spec, f"{spec.name}-planned-{kind}-original")
        op = _numbered(other)
        if kind == "legacy":
            failed = other.base.plain(
                "original", op, other.base.relabelled(), "fresh-303"
            ).attempt.run
        else:
            oslot = _number(op)
            other.base.operators.grant(spec.scope, op.procedure.key, op.role, other.base.operator)
            oorder = other.order(op, "fresh-303", ((oslot.name, _bound(op, oslot)),))
            failed = other.run(
                "original", oorder, op, edit=other.edit(op, oorder, oslot, oslot.demonstrated)
            ).executed.attempt.run
        oproposal = _proposal(other, op, failed)
        ocand = oproposal.candidate
        other.base.grants.grant(spec.scope, ocand.procedure.key, other.base.reviewer)
        oruns = tuple(
            other.run("planned-baseline", other.order(ocand, ds), ocand).executed.attempt.run
            for ds in ("fresh-311", "fresh-312")
        )
        e6[kind] = {
            "integrated_alone": other.integrated_alone(oproposal, oruns),
            "refusals": other.refuse_promotion(oproposal, oruns),
        }
        bench.log += other.log

    checks = {
        "E1": e1["outcome"] == "passed" and e1["completion"] == "autonomous"
        and e1["bindings_equal_planned"] and e1["verdict"] == "verified"
        and not e1["planned_record_assisted"],
        "E2": e2["outcome"] == "passed" and e2["completion"] == "assisted"
        and e2["interventions"] == [[base.operator, slot.step, "approved"]]
        and all(e2[k] for k in ("other_planned_values_kept", "dispatched", "raw_values_absent",
                                "order_unchanged", "evidence_fields_equal"))
        and e2["kind"] == "replace_input" and e2["verdict"] == "verified",
        "E3": all(_refused(o) for o in refusals.values()),
        "E4": all(_refused(o) for o in binds.values()),
        "E5": e5["integrated_alone_legacy_raw_override"] == "accepted"
        and all(_refused(o) and ASSISTED in o for o in e5["edited"].values())
        and all(_refused(o) and "unaudited" in o for o in e5["legacy"].values())
        and e5["refusals_consumed_nothing"]
        and all(e5["promoted_once"][k] for k in ("candidate", "failure_kept",
                                                  "consumed_planned_baselines_only"))
        and e5["promoted_once"]["promotions"] == 1,
        "E6": all(_refused(o) and "unaudited" in o and "original failure" in o
                  for o in e6["legacy"]["refusals"].values())
        and all(_refused(o) and "assisted: operator replace_input" in o
                for o in e6["edited"]["refusals"].values())
        and e6["legacy"]["integrated_alone"] == "accepted",
        "E7": e7["outcome"] == "interrupted" and e7["dispatched"] and e7["planned_record_assisted"]
        and all(_refused(o) and "assisted" in o for o in e7["refusals"].values()),
    }  # fmt: skip
    return {
        "checks": checks,
        "planned_baseline": e1,
        "planned_edit": e2,
        "refusals": refusals,
        "bind_refusals": binds,
        "promotion": e5,
        "original_failures": e6,
        "interrupted_edit": e7,
        "orders": [o.document() for o in bench.planned.book.orders()],
        "planned_records": [r.document() for r in bench.planned.book.records()],
        "runs": bench.log,
    }


def _frozen() -> bool:
    manifest = json.loads((HERE / "freeze-2.json").read_text())
    pins_ok = all(
        hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() == digest
        for relative, digest in manifest["pins"].items()
    )
    return pins_ok and frozen_v1()


def measure_all() -> dict[str, Any]:
    targets = {spec.name: study_target(spec) for spec in (SEED, HARBOR)}
    checks = {
        name: all(bool(t["checks"][name]) for t in targets.values())
        for name in ("E1", "E2", "E3", "E4", "E5", "E6", "E7")
    }
    checks["E8"] = _frozen()
    return {"protocol": PROTOCOL, "checks": checks, "targets": targets}


def main(argv: list[str]) -> int:
    first = measure_all()
    second = measure_all()
    checks = dict(first.pop("checks"))
    second.pop("checks")
    checks["E9"] = json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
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
