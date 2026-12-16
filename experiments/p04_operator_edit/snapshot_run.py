"""Measurement harness for #127 version 3 (plan snapshots) on the two public targets.

Usage from the repository root::

    uv run --frozen python -m experiments.p04_operator_edit.snapshot_run           # compare
    uv run --frozen python -m experiments.p04_operator_edit.snapshot_run --write   # rewrite

It reuses the frozen version 2 ``PlannedBench`` and adds a ``SnapshotReplay`` and a
``SnapshotGate``. S1 repeats the review probe on the version 2 entry point as a
recorded negative control. Acceptance checks S1-S7 are in protocol-3.json and were
fixed before the first measurement.
"""

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

from experiments.p04_discovery.knowledge import Bound
from experiments.p04_operator_edit.edit import Edit
from experiments.p04_operator_edit.planned import PlannedOrder
from experiments.p04_operator_edit.planned_replay import PlannedExecution
from experiments.p04_operator_edit.planned_run import PlannedBench, _bound, _number, _numbered
from experiments.p04_operator_edit.planned_run import _frozen as frozen_v2
from experiments.p04_operator_edit.run import Counting
from experiments.p04_operator_edit.snapshot_replay import SnapshotGate, SnapshotReplay
from experiments.p04_promotion.gate import approve
from experiments.p04_replay.evaluation.recorder import records
from experiments.p04_replay.plan import Plan, Slot, SlotKind
from experiments.p04_replay.repair import Proposal, diagnose
from experiments.p04_replay.replay import Policy, Request, Run
from experiments.p04_replay.scenario import HARBOR, SEED
from experiments.p04_replay.scenario import Target as Spec

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE / "evidence" / "results-3.json"
ROOT = HERE.parents[1]
PROTOCOL = "p04-operator-edit-3"
UNBOUND = "did not run through a bound plan snapshot"


def _slots(p: Plan, name: str, **changes: object) -> Plan:
    slots = tuple(replace(s, **changes) if s.name == name else s for s in p.slots)  # type: ignore[arg-type]
    return replace(p, slots=slots)


def _pins(p: Plan, **changes: object) -> Plan:
    return replace(p, constraints=tuple(replace(c, **changes) for c in p.constraints))  # type: ignore[arg-type]


def mutations(p: Plan, number: Slot) -> dict[str, Plan]:
    """Plans rebuilt after binding. Only the last case changes the procedure digest."""
    row = next(s for s in p.slots if s.kind is SlotKind.ROW)
    choice = next((s for s in p.slots if s.kind is SlotKind.CHOICE), None)
    pinned = next(c for c in p.constraints if c.subject == number.field)
    assert pinned.value is not None and row.ordinal is not None
    other = Bound.MIN if pinned.bound is Bound.MAX else Bound.MAX
    steps = p.procedure.steps
    cases = {
        "number default changed to the bound": _slots(
            p, number.name, demonstrated=_bound(p, number)
        ),
        "row ordinal changed": _slots(p, row.name, ordinal=row.ordinal + 1),
        "slot kind changed": _slots(p, number.name, kind=SlotKind.TEXT),
        "slot field changed": _slots(p, number.name, field=number.field + "-other"),
        "slot removed": replace(p, slots=tuple(s for s in p.slots if s.name != number.name)),
        "slot added": replace(p, slots=(*p.slots, replace(number, name=number.name + "-extra"))),
        "constraint value changed": _pins(p, value=pinned.value + 1),
        "pin revision changed": _pins(p, revision=pinned.revision + 1),
        "bound flipped": _pins(p, bound=other),
        "constraint removed": replace(p, constraints=()),
        "release changed": replace(p, release=p.release + " b"),
        "demonstration dataset changed": replace(p, demonstration_dataset="other"),
        "boolean row ordinal": _slots(p, row.name, ordinal=bool(row.ordinal)),
        "float row ordinal": _slots(p, row.name, ordinal=float(row.ordinal)),
        "boolean pin revision": _pins(p, revision=True),
        "float constraint value": _pins(p, value=float(pinned.value)),
        "float slot step": _slots(p, number.name, step=float(number.step)),
        "kind as plain text": _slots(p, number.name, kind=str(number.kind)),
        "bound as plain text": _pins(p, bound=str(pinned.bound)),
        "slots as a list": replace(p, slots=list(p.slots)),  # type: ignore[arg-type]
        "step assertion changed (digest changes)": p.with_procedure(
            replace(p.procedure, steps=(*steps[:-1], replace(steps[-1], assertion="x")))
        ),
    }
    if choice is not None and choice.ordinal is not None:
        cases["choice ordinal changed"] = _slots(p, choice.name, ordinal=choice.ordinal + 1)
    return cases


class SnapBench:
    """A frozen version 2 bench with a snapshot replay and gate on top."""

    def __init__(self, spec: Spec, label: str) -> None:
        self.spec = spec
        self.pb = PlannedBench(spec, label)
        self.base = self.pb.base
        self.replay = SnapshotReplay(self.pb.planned)
        self.gate = SnapshotGate(self.pb.gate, self.replay)
        self.log: list[dict[str, object]] = []

    def order(
        self, p: Plan, dataset: str, arguments: tuple[tuple[str, str], ...] = ()
    ) -> PlannedOrder:
        request = Request(self.spec.scope, p.role, dataset, Policy.DEMONSTRATED, arguments)
        return self.replay.bind(p, request)

    def run(
        self, phase: str, order: PlannedOrder, p: Plan, *, edit: Edit | None = None
    ) -> PlannedExecution:
        app = self.base.relabelled()
        result = self.replay.execute(
            order, p, app, order.request(), read=lambda: records(app), edit=edit
        )
        if not isinstance(result, PlannedExecution):
            raise RuntimeError(f"{phase}: held by #120: {result.decision}")
        self._log(phase, order, result, snapshot=True)
        return result

    def _log(
        self, phase: str, order: PlannedOrder, result: PlannedExecution, *, snapshot: bool
    ) -> None:
        attempt = result.executed.attempt
        binding = self.replay.run_binding(attempt.run.id)
        self.log.append(
            {
                "phase": phase,
                "order": order.id,
                "run": attempt.run.id,
                "dataset": order.dataset,
                "outcome": str(attempt.outcome),
                "completion": str(attempt.completion),
                "verdict": str(result.executed.evidence.verdict),
                "edit": None if result.record.edit is None else result.record.edit.id,
                "snapshot_path": snapshot,
                "plan_snapshot_sha256": None if binding is None else binding.digest,
            }
        )

    def state(self) -> tuple[object, ...]:
        return (*self.pb.state(), len(self.replay.bindings()))

    def refuse(self, order: PlannedOrder, p: Plan, request: Request) -> str:
        app = Counting(self.base.relabelled())
        before = self.state()
        try:
            self.replay.execute(order, p, app, request, read=lambda: records(app))
        except ValueError as error:
            kept = "unchanged" if self.state() == before and app.calls == 0 else "CHANGED"
            return f"refused ({kept}): {error}"
        return "accepted"

    def refuse_promotion(self, proposal: Proposal, runs: tuple[Run, ...]) -> dict[str, str]:
        base, current = self.base, proposal.plan.procedure
        approval = approve(base.reviewer, proposal, current, runs, base.ledger, base.grants)
        outcomes: dict[str, str] = {}
        for name in ("SnapshotGate.approve", "SnapshotGate.promote"):
            before = self.state()
            try:
                if name == "SnapshotGate.approve":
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

    def planned_gate_alone(self, proposal: Proposal, runs: tuple[Run, ...]) -> str:
        """The frozen version 2 gate's read-only approval path (negative control)."""
        base = self.base
        try:
            self.pb.gate.approve(
                base.reviewer, proposal, proposal.plan.procedure, runs, ledger=base.ledger,
                grants=base.grants, clarifications=base.clarifications,
            )  # fmt: skip
        except ValueError as error:
            return f"refused: {error}"
        return "accepted"


def _refused(outcome: str) -> bool:
    return outcome.startswith("refused (unchanged)")


def study_target(spec: Spec) -> dict[str, Any]:
    bench = SnapBench(spec, f"{spec.name}-snapshot")
    base = bench.base
    p = _numbered(bench.pb)
    original = bench.run("original", bench.order(p, "fresh-303"), p).executed.attempt.run
    base.study.session.explore(base.relabelled())
    proposal = diagnose(p, original, base.study.session)
    if not isinstance(proposal, Proposal):
        raise RuntimeError(f"{p.procedure.key}: no proposal: {proposal}")
    candidate = proposal.candidate
    slot = _number(candidate)
    key = candidate.procedure.key
    base.operators.grant(spec.scope, key, candidate.role, base.operator)
    base.grants.grant(spec.scope, key, base.reviewer)
    changed = mutations(candidate, slot)["number default changed to the bound"]

    # S1 the review probe on the version 2 entry point (negative control) -------------
    gap_order = bench.pb.order(candidate, "fresh-843301")
    gap = bench.pb.run("version-2-probe", gap_order, changed)
    bench._log("version-2-probe", gap_order, gap, snapshot=False)
    gattempt = gap.executed.attempt
    s1 = {
        "digest_unchanged": changed.digest == candidate.digest,
        "outcome": str(gattempt.outcome),
        "completion": str(gattempt.completion),
        "dispatched_bound": dict(gattempt.run.bindings)[slot.name] == _bound(candidate, slot),
        "edit_record": gap.record.edit is not None,
    }

    # S2 the same probe through the snapshot path, then valid reuse ------------------
    order = bench.order(candidate, "fresh-843302")
    s2: dict[str, Any] = {"refusal": bench.refuse(order, changed, order.request())}
    reuse = bench.run("snapshot-baseline", order, candidate).executed.attempt
    s2["reuse"] = {
        "outcome": str(reuse.outcome),
        "completion": str(reuse.completion),
        "dispatched_default": dict(reuse.run.bindings)[slot.name] == slot.demonstrated,
    }

    # S3 mutation catalogue and request lookalikes, then valid reuse -------------------
    corder = bench.order(candidate, "fresh-843303")
    catalogue = {
        name: bench.refuse(corder, plan, corder.request())
        for name, plan in mutations(candidate, slot).items()
    }
    baseline = corder.request()
    catalogue["request policy as plain text"] = bench.refuse(
        corder,
        candidate,
        replace(baseline, policy=str(baseline.policy)),  # type: ignore[arg-type]
    )
    catalogue["request overrides as a list"] = bench.refuse(
        corder,
        candidate,
        replace(baseline, overrides=[]),  # type: ignore[arg-type]
    )
    creuse = bench.run("snapshot-baseline", corder, candidate).executed.attempt
    s3 = {
        "refusals": catalogue,
        "reuse": {"outcome": str(creuse.outcome), "completion": str(creuse.completion)},
    }

    # S4 an edit through the snapshot path ---------------------------------------------
    eorder = bench.order(candidate, "fresh-843321", ((slot.name, _bound(candidate, slot)),))
    edited = bench.run(
        "snapshot-edit", eorder, candidate,
        edit=bench.pb.edit(candidate, eorder, slot, slot.demonstrated),
    )  # fmt: skip
    s4 = {
        "outcome": str(edited.executed.attempt.outcome),
        "completion": str(edited.executed.attempt.completion),
        "kind": None if edited.record.edit is None else str(edited.record.edit.kind),
        "dispatched": edited.binding is not None and edited.binding.dispatched,
    }

    # S5 promotion -----------------------------------------------------------------------
    one = bench.run(
        "snapshot-baseline", bench.order(candidate, "fresh-843311"), candidate
    ).executed.attempt.run
    probe = gattempt.run
    vorder = bench.order(changed, "fresh-843312")
    variant = bench.run("snapshot-variant", vorder, changed).executed.attempt.run
    s5: dict[str, Any] = {
        "planned_gate_alone_probe": bench.planned_gate_alone(proposal, (one, probe)),
        "probe": bench.refuse_promotion(proposal, (one, probe)),
        "variant": bench.refuse_promotion(proposal, (one, variant)),
    }
    state = bench.state()
    s5["refusals_consumed_nothing"] = not state[3] and state[4:7] == (0, 0, 0)
    two = bench.run(
        "snapshot-baseline", bench.order(candidate, "fresh-843313"), candidate
    ).executed.attempt.run
    runs = (one, two)
    approval = bench.gate.approve(
        base.reviewer, proposal, proposal.plan.procedure, runs, ledger=base.ledger,
        grants=base.grants, clarifications=base.clarifications,
    )  # fmt: skip
    promoted = bench.gate.promote(
        proposal, current=proposal.plan.procedure, runs=runs, approval=approval
    )
    s5["promoted_once"] = {
        "candidate": promoted.promotion.promotion.procedure == proposal.repair.candidate,
        "failure_kept": promoted.failure == proposal.repair.failure,
        "consumed_snapshot_runs_only": base.study.gate.consumed == {one.id, two.id},
        "promotions": len(base.gate.promotions),
    }

    checks = {
        "S1": s1["digest_unchanged"] and s1["outcome"] == "passed"
        and s1["completion"] == "autonomous" and s1["dispatched_bound"] and not s1["edit_record"],
        "S2": _refused(s2["refusal"]) and "['slots']" in s2["refusal"]
        and s2["reuse"] == {"outcome": "passed", "completion": "autonomous",
                            "dispatched_default": True},
        "S3": all(_refused(o) for o in catalogue.values())
        and s3["reuse"] == {"outcome": "passed", "completion": "autonomous"},
        "S4": s4 == {"outcome": "passed", "completion": "assisted", "kind": "replace_input",
                     "dispatched": True},
        "S5": s5["planned_gate_alone_probe"] == "accepted"
        and all(_refused(o) and UNBOUND in o for o in s5["probe"].values())
        and all(_refused(o) and "another plan snapshot" in o for o in s5["variant"].values())
        and s5["refusals_consumed_nothing"]
        and all(s5["promoted_once"][k] for k in ("candidate", "failure_kept",
                                                  "consumed_snapshot_runs_only"))
        and s5["promoted_once"]["promotions"] == 1,
    }  # fmt: skip
    return {
        "checks": checks,
        "version_2_probe": s1,
        "snapshot_probe": s2,
        "mutations": s3,
        "snapshot_edit": s4,
        "promotion": s5,
        "plan_bindings": [b.document() for b in bench.replay.bindings()],
        "runs": bench.log,
    }


def _frozen() -> bool:
    manifest = json.loads((HERE / "freeze-3.json").read_text())
    pins_ok = all(
        hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() == digest
        for relative, digest in manifest["pins"].items()
    )
    return pins_ok and frozen_v2()


def measure_all() -> dict[str, Any]:
    targets = {spec.name: study_target(spec) for spec in (SEED, HARBOR)}
    checks = {
        name: all(bool(t["checks"][name]) for t in targets.values())
        for name in ("S1", "S2", "S3", "S4", "S5")
    }
    checks["S6"] = _frozen()
    return {"protocol": PROTOCOL, "checks": checks, "targets": targets}


def main(argv: list[str]) -> int:
    first = measure_all()
    second = measure_all()
    checks = dict(first.pop("checks"))
    second.pop("checks")
    checks["S7"] = json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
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
