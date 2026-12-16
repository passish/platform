"""Revision 1.1 regressions and the v1 remeasurement for #132 (offline, synthetic).

Usage from the repository root::

    uv run --frozen python -m experiments.p04_refusals.regressions           # compare
    uv run --frozen python -m experiments.p04_refusals.regressions --write   # write

Two defects were found in ``p04-refusals-1`` by an independent reproduction on the
public targets:

- admission accepted a failing-step locator other than the exact one the frozen
  diagnosis derived from the rediscovered label change;
- approval and promotion raised ``AttributeError`` or ``TypeError`` on runs rebuilt
  with a ``None`` request or a list id, before any refusal was recorded.

The probes below are fixed in ``freeze-1.1.json`` with their expected stage, reason
and dimensions before any public target is run on 1.1. Each refusal must leave state
unchanged; the untouched twin must then be admitted, approved and promoted once. The
unchanged v1 protocol is also re-run, and its regenerated results must equal the v1
evidence byte for byte.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
from dataclasses import replace
from typing import Any, override

from experiments.p04_refusals.entry import Admitted, Approved
from experiments.p04_refusals.mapping import submission_for
from experiments.p04_refusals.model import Limits, Refusal, StepSpec, Submission
from experiments.p04_refusals.run import (
    EVIDENCE,
    HERE,
    REVIEWER,
    Bench,
    Outcome,
    Setup,
    _promoted,
    altered_assertion,
    limits_from,
    measure,
    moved_locator,
    protocol,
    public_setups,
)
from experiments.p04_replay.plan import parse_locator
from experiments.p04_replay.replay import Run

MANIFEST = HERE / "freeze-1.1.json"
REGRESSIONS = HERE / "evidence" / "regressions-1.1.json"
REMEASUREMENT = HERE / "evidence" / "remeasurement-1.1.json"
UNOBSERVED = "Not the observed label"


def manifest() -> dict[str, Any]:
    return json.loads(MANIFEST.read_text())


def _failing(submission: Submission, index: int, locator: str) -> Submission:
    steps = list(submission.steps)
    steps[index] = replace(steps[index], locator=locator)
    return replace(submission, steps=tuple(steps))


def _other_control(locator: str) -> str:
    control, label = parse_locator(locator)
    other = "link" if str(control) != "link" else "button"
    return f"{other}:{label}"


class RegressionBench(Bench):
    """The v1 bench; a refusal without a readable subject is scored as unbound."""

    @override
    def bound(self, refusal: Refusal, candidate: str) -> bool:
        if not (refusal.tenant and refusal.product and refusal.procedure):
            return False
        return Bench.bound(self, refusal, candidate)


def study(setup: Setup, limits: Limits) -> dict[str, Any]:
    bench = RegressionBench(setup, limits)
    p, failed = bench.failure()
    index = failed.failed_step or 0
    proposal = bench.diagnosed(p, failed)
    twin = submission_for(p, proposal.repair.candidate, failed.id)
    observed = twin.steps[index].locator
    control, _ = parse_locator(observed)
    unobserved = _failing(twin, index, f"{control}:{UNOBSERVED}")
    desk = bench.desk

    def admit(components: object) -> Callable[[], Outcome]:
        return lambda: desk.admit(components)  # type: ignore[arg-type]

    bench.attempt("P01", admit(unobserved))
    bench.attempt("P02", admit(_failing(twin, index, _other_control(observed))))
    bench.attempt("P03", admit(altered_assertion(unobserved, index)))
    bench.attempt("P04", admit(moved_locator(unobserved, index)))
    lookalike = replace(twin, steps=None)  # type: ignore[arg-type]
    bench.attempt("P05", admit(lookalike))
    bench.attempt("P05b", admit(replace(twin, steps=(StepSpec("a", "b", 1),))))  # type: ignore[arg-type]

    admitted = desk.admit(twin)
    if not isinstance(admitted, Admitted):
        raise RuntimeError("the twin was not admitted")
    candidate = admitted.proposal.candidate
    cid, a = admitted.candidate, admitted.id
    one, two = bench.run(candidate, "fresh-611"), bench.run(candidate, "fresh-612")
    other_role = next(r for r in setup.factory().profile().roles if r != p.role)
    no_request = replace(one, request=None)  # type: ignore[arg-type]
    list_id = replace(one, id=[])  # type: ignore[arg-type]
    bool_revision = replace(one, revision=True)
    moved_role = replace(two, request=replace(two.request, role=other_role))
    bench.grants.grant(bench.spec.scope, candidate.procedure.key, REVIEWER)

    def approve(admission: object, runs: object) -> Callable[[], Outcome]:
        return lambda: desk.approve(admission, REVIEWER, runs)  # type: ignore[arg-type]

    bench.attempt("P06", approve(a, (no_request, two)), cid)
    bench.attempt("P07", approve(a, (list_id, two)), cid)
    bench.attempt("P08", approve(a, (bool_revision, two)), cid)
    bench.attempt("P09", approve(a, [one, two]), cid)
    bench.attempt("P10", approve([], (one, two)))
    bench.attempt("P11", approve(a, (no_request, moved_role)), cid)
    approved = desk.approve(a, REVIEWER, (one, two))
    if not isinstance(approved, Approved):
        raise RuntimeError("the twin was not approved")

    def promote(approval: object, runs: object) -> Callable[[], Outcome]:
        return lambda: desk.promote(approval, runs)  # type: ignore[arg-type]

    bench.attempt("P12", promote(approved.id, (no_request, two)), cid)
    bench.attempt("P13", promote(approved.id, (list_id, two)), cid)
    bench.attempt("P14", promote([], (one, two)))
    bench.attempt("P15", promote(approved.id, [one, two]), cid)
    runs: tuple[Run, ...] = (one, two)
    twins = _promoted(bench, admitted, approved, runs, proposal)
    twins["promotions"] = len(bench.gate.promotions)
    return {"observed": bench.observed, "twin": twins}


def score(result: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    observed = result["observed"]
    matches = {}
    for probe, want in expected.items():
        got = observed.get(probe, {})
        dimensions = sorted({d[0] for d in got.get("record", {}).get("differences", [])})
        matches[probe] = (
            got.get("stage") == want["stage"]
            and got.get("reason") == want["reason"]
            and dimensions == sorted(want["dimensions"])
        )
    refusals = [v for v in observed.values() if "reason" in v]
    twin = result["twin"]
    checks = {
        "G1": bool(matches) and all(matches.values()) and set(observed) == set(expected),
        "G2": all(v["unchanged"] and v["logged"] and v["consistent"] for v in refusals),
        "G3": all(
            v["bound"]
            for k, v in observed.items()
            if "reason" in v and expected[k].get("bound", True)
        ),
        "G4": twin.get("promoted") is True
        and twin.get("kept") is True
        and twin.get("promotions") == 1,
    }
    return {"checks": checks, "matches": matches, **result}


def measure_regressions(setups: dict[str, Setup]) -> dict[str, Any]:
    document = manifest()
    limits = limits_from(protocol())
    expected = document["regressions"]["probes"]
    targets = {name: score(study(s, limits), expected) for name, s in setups.items()}
    names = sorted({c for t in targets.values() for c in t["checks"]})
    checks = {n: all(t["checks"][n] for t in targets.values()) for n in names}
    return {"contract": document["contract"], "checks": checks, "targets": targets}


def remeasure_v1(setups: dict[str, Setup]) -> dict[str, Any]:
    """Re-run the unchanged v1 protocol; the regenerated text must equal the v1 bytes."""
    first, second = measure(setups), measure(setups)
    checks = dict(first.pop("checks"))
    second.pop("checks")
    checks["R10"] = first == second
    text = json.dumps({"checks": checks, **first}, indent=1, sort_keys=True) + "\n"
    recorded = EVIDENCE.read_bytes()
    return {
        "protocol": protocol()["contract"],
        "implementation": manifest()["contract"],
        "v1_results_sha256": hashlib.sha256(recorded).hexdigest(),
        "regenerated_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "equal": text.encode() == recorded,
        "checks": checks,
    }


def main(argv: list[str]) -> int:
    setups = public_setups()
    first = measure_regressions(setups)
    second = measure_regressions(setups)
    first["checks"]["G5"] = first["targets"] == second["targets"]
    remeasured = remeasure_v1(setups)
    texts = {
        REGRESSIONS: json.dumps(first, indent=1, sort_keys=True) + "\n",
        REMEASUREMENT: json.dumps(remeasured, indent=1, sort_keys=True) + "\n",
    }
    if "--write" in argv:
        for path, text in texts.items():
            path.write_text(text)
    print(json.dumps({**first["checks"], "v1 equal": remeasured["equal"]}, indent=1))
    if "--write" not in argv and any(
        not path.exists() or path.read_text() != text for path, text in texts.items()
    ):
        print("results differ from the committed evidence", file=sys.stderr)
        return 1
    ok = all(first["checks"].values()) and remeasured["equal"]
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
