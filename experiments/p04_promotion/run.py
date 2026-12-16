"""Measurement harness for #119 on the two public synthetic targets (offline, deterministic).

Usage from the repository root::

    uv run --frozen python -m experiments.p04_promotion.run           # compare with evidence
    uv run --frozen python -m experiments.p04_promotion.run --write   # rewrite evidence

Each study reuses the frozen #111 ``Study`` (discovery, approval, replayer and Gate) and
adds an evaluator-owned ledger, a grant registry and the ``VerifiedGate``. Acceptance
checks V1-V10 are defined in protocol.json and were fixed before the first measurement.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple

from experiments.p04_discovery.port import Application
from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Procedure
from experiments.p04_promotion.authority import Grants
from experiments.p04_promotion.evidence import EvidenceRecord, Ledger, Observer, Order, attest
from experiments.p04_promotion.gate import Approval, VerifiedGate, approve, order_for
from experiments.p04_replay.evaluation.faults import DoubleDelivery
from experiments.p04_replay.evaluation.recorder import Recorder, records
from experiments.p04_replay.plan import Plan, parse_locator
from experiments.p04_replay.repair import Gate, Proposal, Review, diagnose
from experiments.p04_replay.replay import Policy, Request, Run
from experiments.p04_replay.run import Study
from experiments.p04_replay.scenario import HARBOR, SEED
from experiments.p04_replay.scenario import Target as Spec

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE / "evidence" / "results.json"
REPLAY = HERE.parent / "p04_replay"
PROTOCOL = "p04-promotion-1"
REVIEWER = "reviewer-{}"


class State(NamedTuple):
    seals: dict[str, str]
    consumed: frozenset[str]
    frozen_promotions: int
    promotions: int


class Bench:
    """A frozen #111 study plus an evaluator ledger, review grants and the verified gate."""

    def __init__(self, spec: Spec, label: str) -> None:
        self.spec = spec
        self.study = Study(spec, label)
        self.ledger = Ledger()
        self.grants = Grants()
        self.gate = VerifiedGate(self.study.gate, self.ledger, self.grants)
        self.log: list[dict[str, object]] = []

    def execute(
        self,
        phase: str,
        p: Plan,
        app: Application,
        dataset: str,
        *,
        policy: Policy = Policy.DEMONSTRATED,
        order: Order | None = None,
        wrap: Callable[[Application], Application] | None = None,
        record: bool = True,
    ) -> tuple[Run, EvidenceRecord]:
        observer = Observer(wrap(app) if wrap else app)
        recorder = Recorder(observer, lambda: records(app))
        references = recorder.references()
        mark, seen = recorder.mark(), observer.mark()
        request = Request(self.spec.scope, p.role, dataset, policy)
        run = self.study.replayer.run(p, recorder, request)
        run = self.study.replayer.cleanup(recorder, run)
        evidence = attest(
            order or order_for(p, dataset),
            run.record(),
            recorder.since(mark),
            observer.since(seen),
            references,
        )
        if record:
            self.ledger.append(evidence)
        self.log.append(
            {
                "phase": phase,
                "run": run.id,
                "procedure": run.key,
                "revision": run.revision,
                "dataset": dataset,
                "status": str(run.status),
                "verdict": str(evidence.verdict),
                "role": evidence.role,
                "release": evidence.release,
                "recorded": record,
                "failed_checks": [name for name, ok in evidence.checks if not ok],
            }
        )
        return run, evidence

    def state(self) -> State:
        return State(
            self.ledger.seals(),
            frozenset(self.study.gate.consumed),
            len(self.study.gate.promotions),
            len(self.gate.promotions),
        )

    def attempt(
        self,
        proposal: Proposal,
        current: Procedure,
        runs: tuple[Run, ...],
        approval: Approval | None,
        gate: VerifiedGate | None = None,
    ) -> str:
        """Try a promotion that must be refused; report whether state stayed unchanged."""
        before = self.state()
        try:
            (gate or self.gate).promote(proposal, current=current, runs=runs, approval=approval)
        except ValueError as error:
            kept = "unchanged" if self.state() == before else "CHANGED"
            return f"refused ({kept}): {error}"
        return "accepted"


def _legacy(bench: Bench, proposal: Proposal, runs: tuple[Run, ...], reviewer: str) -> str:
    """The frozen 1.1 gate on a throwaway instance, with caller-supplied flags."""
    gate = Gate(bench.study.session.knowledge)
    review = Review(reviewer, proposal.candidate.digest, tuple(r.id for r in runs), True)
    try:
        gate.promote(
            proposal,
            current=proposal.plan.procedure,
            runs=runs,
            verified={r.id: True for r in runs},
            review=review,
        )
    except ValueError as error:
        return f"refused: {error}"
    return "accepted"


def _prepare(bench: Bench) -> list[tuple[Plan, Run, Proposal]]:
    """Original failures on the relabel release, rediscovery and locator-only proposals."""
    spec = bench.spec
    relabelled = bench.study.factory(release=spec.relabel_release, labels=dict(spec.relabel))
    failed = []
    for p in bench.study.plans:
        run, _ = bench.execute("original", p, relabelled, "fresh-303")
        if str(run.status) != "passed":
            failed.append((p, run))
    bench.study.session.explore(relabelled)
    found = []
    for p, run in failed:
        proposal = diagnose(p, run, bench.study.session)
        if not isinstance(proposal, Proposal):
            raise RuntimeError(f"{p.procedure.key}: no proposal: {proposal}")
        found.append((p, run, proposal))
    return found


def _relabelled(bench: Bench) -> Application:
    spec = bench.spec
    return bench.study.factory(release=spec.relabel_release, labels=dict(spec.relabel))


def _positive(
    bench: Bench, proposal: Proposal, approval: Approval, runs: tuple[Run, ...]
) -> dict[str, Any]:
    current = proposal.plan.procedure
    result = bench.gate.promote(proposal, current=current, runs=runs, approval=approval)
    original = proposal.plan.procedure
    kept = (
        result.promotion.procedure == proposal.repair.candidate
        and result.promotion.procedure.revision == original.revision + 1
        and result.original == original
        and result.failure == proposal.repair.failure
        and result.failure.procedure == original
        and result.failure.reason == proposal.run.reason
        and result.promotion.failed_run == proposal.run
        and result.assertions == tuple(s.assertion for s in original.steps)
        and tuple(s.assertion for s in result.promotion.procedure.steps) == result.assertions
        and all(str(r.verdict) == "verified" for r in result.records)
        and len(result.records) == 2
    )
    return {
        "procedure": original.key,
        "revision": [original.revision, result.promotion.procedure.revision],
        "failed_step": result.failure.index,
        "failure_kept": result.failure.reason,
        "reviewer": approval.reviewer,
        "grant_revision": result.grant.revision,
        "runs": [r.run for r in result.records],
        "verdicts": [str(r.verdict) for r in result.records],
        "roles": [r.role for r in result.records],
        "kept": kept,
    }


def _controls(
    bench: Bench,
    p: Plan,
    failed: Run,
    proposal: Proposal,
    runs: tuple[Run, Run],
    approval: Approval,
    controls: dict[str, dict[str, str]],
    legacy: dict[str, str],
) -> Approval:
    """Run the refusal controls on the first proposal; return a fresh valid approval."""
    spec, app = bench.spec, _relabelled(bench)
    candidate = proposal.candidate
    key = candidate.procedure.key
    reviewer = approval.reviewer
    one, two = runs
    current = p.procedure
    other_role = next(r for r in app.profile().roles if r != p.role)
    other_tenant = Scope(spec.scope.tenant + "-other", spec.scope.product)
    other_product = Scope(spec.scope.tenant, spec.scope.product + "-other")
    c = controls
    refuse = bench.attempt

    # extra evidence for controls
    _, submit = parse_locator(candidate.procedure.steps[-1].locator)
    double, _ = bench.execute(
        "control", candidate, app, "fresh-611", wrap=lambda a: DoubleDelivery(a, submit)
    )
    foreign = replace(order_for(candidate, "fresh-612"), scope=other_tenant)
    elsewhere, _ = bench.execute("control", candidate, app, "fresh-612", order=foreign)
    missing, _ = bench.execute("control", candidate, app, "fresh-613", record=False)
    wrong_role = replace(order_for(candidate, "fresh-614"), role=other_role)
    misordered, _ = bench.execute("control", candidate, app, "fresh-614", order=wrong_role)
    before_repair = tuple(
        bench.execute("pre-repair", p, bench.study.factory(), d)[0]
        for d in ("fresh-101", "fresh-102")
    )

    def shown(selected: tuple[Run, ...], base: Approval = approval) -> Approval:
        seals = bench.ledger.seals()
        return replace(base, evidence=tuple((r.id, seals.get(r.id, "0")) for r in selected))

    def role(run: Run, name: str = other_role) -> Run:
        return replace(run, request=replace(run.request, role=name))

    # V2 altered evidence role
    c["V2"]["role altered on one run"] = refuse(proposal, current, (one, role(two)), approval)
    c["V2"]["role altered on both runs"] = refuse(
        proposal, current, (role(one), role(two)), approval
    )
    c["V2"]["order bound to another role"] = refuse(
        proposal, current, (one, misordered), shown((one, misordered))
    )
    edited = Ledger()
    # Fault injection: copy the stored documents and edit one role in place.
    edited._documents = dict(bench.ledger._documents)
    edited._seals = dict(bench.ledger._seals)
    edited._documents[two.id] = edited._documents[two.id].replace(
        f'"role":"{proposal.plan.role}"', f'"role":"{other_role}"'
    )
    c["V2"]["evidence document role edited"] = refuse(
        proposal, current, runs, approval,
        gate=VerifiedGate(bench.study.gate, edited, bench.grants),
    )  # fmt: skip
    legacy["role altered on one run"] = _legacy(bench, proposal, (one, role(two)), reviewer)

    # V3 unauthorized reviewer
    bench.grants.grant(spec.scope, "procedure:not-this-one", "reviewer-elsewhere")
    c["V3"]["no grant"] = refuse(
        proposal, current, runs, replace(approval, reviewer="reviewer-ungranted")
    )
    c["V3"]["grant for another procedure"] = refuse(
        proposal, current, runs, replace(approval, reviewer="reviewer-elsewhere")
    )
    c["V3"]["automation identity"] = refuse(
        proposal, current, runs, replace(approval, reviewer="Replayer")
    )
    c["V3"]["padded reviewer name"] = refuse(
        proposal, current, runs, replace(approval, reviewer=f" {reviewer} ")
    )
    try:
        approve("reviewer-ungranted", proposal, current, runs, bench.ledger, bench.grants)
        c["V3"]["approve without grant"] = "accepted"
    except ValueError as error:
        c["V3"]["approve without grant"] = f"refused (unchanged): {error}"
    legacy["no grant"] = _legacy(bench, proposal, runs, "reviewer-ungranted")

    # V4 cross-scope
    bench.grants.grant(other_tenant, key, "reviewer-other-tenant")
    bench.grants.grant(other_product, key, "reviewer-other-product")
    c["V4"]["grant only in another tenant"] = refuse(
        proposal, current, runs, replace(approval, reviewer="reviewer-other-tenant")
    )
    c["V4"]["grant only in another product"] = refuse(
        proposal, current, runs, replace(approval, reviewer="reviewer-other-product")
    )
    moved = replace(two, request=replace(two.request, scope=other_tenant))
    c["V4"]["run scope altered"] = refuse(proposal, current, (one, moved), approval)
    c["V4"]["evidence ordered for another scope"] = refuse(
        proposal, current, (one, elsewhere), shown((one, elsewhere))
    )
    c["V4"]["approval names another scope"] = refuse(
        proposal, current, runs, replace(approval, scope=other_product)
    )

    # V5 evidence integrity
    c["V5"]["run without evaluator record"] = refuse(
        proposal, current, (one, missing), shown((one, missing))
    )
    c["V5"]["approval seal differs from record"] = refuse(
        proposal, current, runs,
        replace(approval, evidence=((one.id, approval.evidence[0][1]), (two.id, "0"))),
    )  # fmt: skip
    c["V5"]["disputed record (double delivery)"] = refuse(
        proposal, current, (one, double), shown((one, double))
    )
    c["V5"]["dataset claim altered"] = refuse(
        proposal, current,
        (one, replace(two, request=replace(two.request, dataset="fresh-999"))), approval,
    )  # fmt: skip
    c["V5"]["release claim altered"] = refuse(
        proposal, current, (one, replace(two, release="other 9.9")), approval
    )
    unrecorded = replace(proposal, run=replace(proposal.run, id="run-9999"))
    c["V5"]["original failure without evaluator record"] = refuse(
        unrecorded, current, runs, approval
    )

    # V7 prior gate checks
    c["V7"]["no approval"] = refuse(proposal, current, runs, None)
    c["V7"]["non-approving review"] = refuse(
        proposal, current, runs, replace(approval, approved=False)
    )
    c["V7"]["review of another revision"] = refuse(
        proposal, current, runs, replace(approval, candidate=p.digest)
    )
    c["V7"]["one reproduction"] = refuse(proposal, current, (one,), shown((one,)))
    c["V7"]["pre-repair evidence"] = refuse(proposal, current, before_repair, shown(before_repair))
    original_id = replace(two, id=failed.id)
    c["V7"]["original failure id as evidence"] = refuse(
        proposal, current, (one, original_id), shown((one, original_id))
    )
    c["V7"]["duplicate run ids"] = refuse(
        proposal, current, (one, replace(two, id=one.id)),
        replace(approval, evidence=(approval.evidence[0], approval.evidence[0])),
    )  # fmt: skip

    # V6 stale approvals (before promotion)
    c["V6"]["base revision changed"] = refuse(
        proposal, current, runs, replace(approval, base=candidate.digest)
    )
    bench.grants.revoke(spec.scope, key, reviewer)
    c["V6"]["grant revoked after approval"] = refuse(proposal, current, runs, approval)
    bench.grants.grant(spec.scope, key, reviewer)
    c["V6"]["grant revoked and granted again"] = refuse(proposal, current, runs, approval)
    return approve(reviewer, proposal, current, runs, bench.ledger, bench.grants)


def study_target(spec: Spec) -> dict[str, Any]:
    bench = Bench(spec, f"{spec.name}-promotion")
    proposals = _prepare(bench)
    app = _relabelled(bench)
    reviewer = REVIEWER.format(spec.name.lower())
    controls: dict[str, dict[str, str]] = {f"V{i}": {} for i in range(2, 8)}
    legacy: dict[str, str] = {}
    promoted: dict[str, dict[str, Any]] = {}
    first_state: dict[str, bool] = {}

    for index, (p, failed, proposal) in enumerate(proposals):
        candidate = proposal.candidate
        key = candidate.procedure.key
        one, _ = bench.execute("candidate", candidate, app, "fresh-404")
        two, _ = bench.execute("candidate", candidate, app, "fresh-505", policy=Policy.BOUNDARY)
        runs = (one, two)
        bench.grants.grant(spec.scope, key, reviewer)
        approval = approve(reviewer, proposal, p.procedure, runs, bench.ledger, bench.grants)
        current = p.procedure
        if index == 0:
            approval = _controls(bench, p, failed, proposal, runs, approval, controls, legacy)
            before = bench.state()
            first_state["controls consumed and promoted nothing"] = (
                not before.consumed and before.frozen_promotions == 0 and before.promotions == 0
            )
        result = _positive(bench, proposal, approval, runs)
        promoted[key] = result

        if index == 0:
            after = bench.state()
            first_state["consumed exactly the two runs"] = after.consumed == {one.id, two.id}
            first_state["one promotion in each gate"] = (
                after.frozen_promotions == 1 and after.promotions == 1
            )
            controls["V6"]["evidence reused after promotion"] = bench.attempt(
                proposal, current, runs, approval
            )
            controls["V6"]["stale current revision"] = bench.attempt(
                proposal, proposal.repair.candidate, runs, approval
            )

    # stale decision: separate study, delegated refusal ------------------------
    stale = Bench(spec, f"{spec.name}-stale-decision")
    numbered = [(p, f, pr) for p, f, pr in _prepare(stale) if pr.candidate.constraints]
    if numbered:
        p, _, proposal = numbered[0]
        sapp = _relabelled(stale)
        one, _ = stale.execute("candidate", proposal.candidate, sapp, "fresh-404")
        two, _ = stale.execute(
            "candidate", proposal.candidate, sapp, "fresh-505", policy=Policy.BOUNDARY
        )
        stale.grants.grant(spec.scope, p.procedure.key, reviewer)
        approval = approve(reviewer, proposal, p.procedure, (one, two), stale.ledger, stale.grants)
        knowledge = stale.study.session.knowledge
        question = knowledge.question(f"question:{spec.subject}")
        knowledge.answer(
            question.key, stale.study.explanation(spec.correction), actor=spec.owner, read=1
        )
        controls["V6"]["decision corrected after the runs"] = stale.attempt(
            proposal, p.procedure, (one, two), approval
        )
    else:
        controls["V6"]["decision corrected after the runs"] = "no constrained proposal"

    refusals = [o for group in controls.values() for o in group.values()]
    checks = {
        "V1": bool(promoted) and all(r["kept"] for r in promoted.values()),
        "V2": _all_refused(controls["V2"]) and legacy["role altered on one run"] == "accepted",
        "V3": _all_refused(controls["V3"]) and legacy["no grant"] == "accepted",
        "V4": _all_refused(controls["V4"]),
        "V5": _all_refused(controls["V5"]),
        "V6": _all_refused(controls["V6"]),
        "V7": _all_refused(controls["V7"]),
        "V8": all("(unchanged)" in o for o in refusals) and all(first_state.values()),
    }
    return {
        "checks": checks,
        "controls": controls,
        "legacy_gate": legacy,
        "rollback": first_state,
        "promotions": promoted,
        "runs": bench.log + stale.log,
    }


def _all_refused(group: dict[str, str]) -> bool:
    return bool(group) and all(o.startswith("refused (unchanged)") for o in group.values())


def _frozen_replay() -> bool:
    manifest = json.loads((REPLAY / "freeze-1.1.json").read_text())
    pinned = {**manifest["files"], **manifest["pins"]}
    return all(
        hashlib.sha256((REPLAY / name).read_bytes()).hexdigest() == expected
        for name, expected in pinned.items()
    )


def measure_all() -> dict[str, Any]:
    targets = {spec.name: study_target(spec) for spec in (SEED, HARBOR)}
    checks = {
        name: all(bool(t["checks"][name]) for t in targets.values())
        for name in ("V1", "V2", "V3", "V4", "V5", "V6", "V7", "V8")
    }
    checks["V9"] = _frozen_replay()
    return {"protocol": PROTOCOL, "checks": checks, "targets": targets}


def main(argv: list[str]) -> int:
    first = measure_all()
    second = measure_all()
    checks = dict(first.pop("checks"))
    second.pop("checks")
    checks["V10"] = first == second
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
