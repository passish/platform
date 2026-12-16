"""Measure the classifier on learned-replay controls (p04-effect-integration-2, #136).

Run from the repository root:

    uv run --frozen python -B -m evaluation.p04_effect_integration.run          # print
    uv run --frozen python -B -m evaluation.p04_effect_integration.run --write  # record

The package lives under ``evaluation/`` (the evaluator side), outside ``experiments/``.

Every actual control executes a learned plan through ``Pipeline.execute``. For each
control the harness reports the independent classification, the frozen #119 verdict
with the #112 injection (as the pipeline sealed it, and recomputed from the evaluator's
copies), the verdict with the frozen #111 default mapping, roles, delivered values,
precondition, visible response and the full records before and after. Criteria I1-I7
come from ``protocol.json`` and I8-I9 from ``protocol-2.json``. Contract 2 writes
``evidence/results-2.json`` and names ``freeze-2.json``; the contract 1 manifest,
protocol and results stay as recorded. Nothing here is acceptance or independent
evidence.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from evaluation.p04_effect_integration import classify as classifier
from evaluation.p04_effect_integration import observe
from evaluation.p04_effect_integration.classify import Outcome, Template, classify, promotion_ready
from evaluation.p04_effect_integration.controls import (
    Control_,
    Integrity,
    Polarity,
    Source,
    controls,
)
from experiments.p04_promotion.evidence import Verdict

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RESULTS = HERE / "evidence" / "results-2.json"
ORIGINAL_RESULTS = HERE / "evidence" / "results.json"
FREEZE = HERE / "freeze-2.json"
# Every system and experiment source tree: none may import this evaluator package.
SYSTEM_TREES = ("experiments", "apps", "packages")
FORBIDDEN_FOR_EVALUATOR = (
    "experiments.p04_discovery.learner",
    "experiments.p04_discovery.targets",
    "experiments.p04_learning",
    "experiments.p04_replay.plan",
    "experiments.p04_replay.replay",
    "experiments.p04_replay.repair",
    "experiments.p04_promotion.gate",
    "experiments.p04_integration",
    "experiments.p04_clarification",
    "experiments.p04_resilient_replay",
    "evaluation.p04_effect_integration.controls",
    "evaluation.p04_effect_integration.faults",
)
TEMPLATES = {str(t) for t in Template}


def _imports(path: Path) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            found.append(node.module)
    return found


def system_importers() -> list[str]:
    """Every system or experiment module that imports this evaluator package."""
    return sorted(
        str(path.relative_to(ROOT))
        for tree in SYSTEM_TREES
        for path in (ROOT / tree).rglob("*.py")
        if any(m.startswith("evaluation.p04_effect_integration") for m in _imports(path))
    )


def boundary() -> dict[str, Any]:
    """I6: no system package imports this one; the classifier imports no system logic."""
    forbidden = sorted(
        f"{Path(module.__file__).name}: {m}"
        for module in (classifier, observe)
        for m in _imports(Path(module.__file__))
        if m.startswith(FORBIDDEN_FOR_EVALUATOR)
    )
    return {"system_importers": system_importers(), "forbidden_imports_in_evaluator": forbidden}


def evaluate(control: Control_) -> dict[str, Any]:
    run = control.run
    o = run.observed
    found = classify(o)
    frozen = run.frozen()
    ready = promotion_ready(found.outcome, frozen)
    events = [e for e in o.events if e.dataset == o.dataset]
    resets = [e for e in events if e.kind == "reset"]
    acts = [e for e in events if e.kind == "act"]
    before = resets[0].after if resets else None
    after = acts[-1].after if acts else before
    sent = found.delivered
    row: dict[str, Any] = {
        "name": control.name,
        "template": str(control.template),
        "polarity": str(control.polarity),
        "source": str(control.source),
        "change": control.change,
        "contract": control.contract,
        "study": str(run.study),
        "fault": str(run.fault),
        "plan": {
            "key": run.plan_key,
            "digest": run.plan_digest,
            "locators": list(run.plan_locators),
            "demonstration": run.demonstration,
        },
        "dataset": o.dataset,
        "claimed_status": str(run.claim.get("status")),
        "expected_outcome": str(control.expected),
        "outcome": str(found.outcome),
        "reasons": list(found.reasons),
        "roles": {
            "template": found.roles.template,
            "plan": found.roles.plan,
            "requested": found.roles.requested,
            "observed": found.roles.observed,
        },
        "dispatched": found.dispatched,
        "delivered": None
        if sent is None
        else {"rows": list(sent.rows), "inputs": dict(sorted(sent.inputs.items()))},
        "precondition": str(found.precondition),
        "response": {"route": found.route, "alerts": list(found.alerts)},
        "problems": list(found.problems),
        "diagnostics": list(found.diagnostics),
        "frozen_verdict": str(frozen),
        "baseline_verdict": str(run.baseline()),
        "promotion_ready": ready,
        "records": {"before": before, "after": after},
        "acts": len(acts),
    }
    if control.source is Source.ACTUAL:
        row["pipeline_verdict"] = str(run.pipeline_verdict)
        row["sealed_verdict"] = str(run.sealed_verdict)
    return row


def _templates(rows: list[dict[str, Any]], **match: object) -> set[str]:
    return {r["template"] for r in rows if all(r.get(k) == v for k, v in match.items())}


def _original() -> dict[str, str]:
    """Classifications recorded by contract 1, read from its unchanged results."""
    recorded = json.loads(ORIGINAL_RESULTS.read_text())
    return {r["name"]: r["outcome"] for r in recorded["controls"]}


def criteria(rows: list[dict[str, Any]], bound: dict[str, Any]) -> dict[str, bool]:
    added = [r for r in rows if r["contract"] == 2]
    original = _original()
    positives = [r for r in rows if r["polarity"] == Polarity.POSITIVE]
    others = [r for r in rows if r["polarity"] != Polarity.POSITIVE]
    actual = [r for r in rows if r["source"] == Source.ACTUAL]
    diagnostic = [r for r in rows if r["polarity"] == Polarity.DIAGNOSTIC]
    unauthorized = [
        r
        for r in rows
        if r["source"] == Source.ACTUAL and r["outcome"] == Outcome.ROLE_UNAUTHORIZED
    ]
    a = Source.ACTUAL
    return {
        "I1_learned_positives_confirmed": all(
            r["outcome"] == Outcome.EFFECT_CONFIRMED
            and r["frozen_verdict"] == Verdict.VERIFIED
            and r["promotion_ready"]
            and r["source"] == a
            and r["diagnostics"] == []
            for r in positives
        )
        and all(sum(r["template"] == t for r in positives) >= 2 for t in TEMPLATES),
        "I2_controls_classified_as_declared_and_never_ready": all(
            r["outcome"] == r["expected_outcome"] for r in rows
        )
        and not any(r["promotion_ready"] for r in others),
        "I3_required_negatives_per_template": all(
            _templates(rows, source=a, outcome=o) == TEMPLATES
            for o in (
                Outcome.ROLE_UNAUTHORIZED,
                Outcome.ROLE_REFUSED,
                Outcome.EFFECT_MISSING,
                Outcome.UNEXPECTED_WRITE,
                Outcome.NOT_DISPATCHED,
            )
        )
        and all(
            _templates(rows, source=Source.DERIVED, outcome=o) == TEMPLATES
            for o in (Outcome.EVIDENCE_MISSING, Outcome.EVIDENCE_CONTRADICTORY)
        )
        and _templates(rows, source=a, outcome=Outcome.INPUT_REJECTED) == {"H-REG", "S-ADD"}
        and all(
            r["roles"]["plan"] == r["roles"]["observed"] != r["roles"]["template"]
            and r["frozen_verdict"] == Verdict.VERIFIED
            for r in unauthorized
        )
        and all(
            r["response"]["alerts"] == []
            for r in rows
            if r["source"] == a and r["outcome"] == Outcome.EFFECT_MISSING
        ),
        "I4_frozen_verdict_preserved": all(
            r["pipeline_verdict"] == r["sealed_verdict"] == r["frozen_verdict"] for r in actual
        )
        and all(not r["promotion_ready"] for r in rows if r["frozen_verdict"] != Verdict.VERIFIED),
        "I5_h_reg_registered_rule_separate_from_diagnostics": len(diagnostic) == 3
        and all(
            r["template"] == "H-REG"
            and r["outcome"] == Outcome.EFFECT_CONFIRMED
            and r["diagnostics"] != []
            and r["frozen_verdict"] == Verdict.DISPUTED
            and not r["promotion_ready"]
            for r in diagnostic
        ),
        "I8_no_confirmation_from_broken_record_chains": len(added) == 30
        and {(r["template"], r["change"]) for r in added}
        == {(t, str(k)) for t in TEMPLATES for k in Integrity}
        and all(
            r["outcome"] == r["expected_outcome"]
            and r["outcome"] != Outcome.EFFECT_CONFIRMED
            and not r["promotion_ready"]
            for r in added
        ),
        "I9_original_classifications_preserved": {
            r["name"]: r["outcome"] for r in rows if r["contract"] == 1
        }
        == original,
        "I6_boundary": bound["system_importers"] == []
        and bound["forbidden_imports_in_evaluator"] == [],
    }


def _disagreements(rows: list[dict[str, Any]]) -> list[list[str]]:
    """Controls where the frozen verdict and the classification name different results."""
    agree = {
        (str(Verdict.VERIFIED), str(Outcome.EFFECT_CONFIRMED)),
        (str(Verdict.REGRESSION), str(Outcome.EFFECT_MISSING)),
    }
    return [
        [r["name"], r["frozen_verdict"], r["outcome"]]
        for r in rows
        if (r["frozen_verdict"], r["outcome"]) not in agree
        and not (
            r["frozen_verdict"] == Verdict.DISPUTED and r["outcome"] != Outcome.EFFECT_CONFIRMED
        )
    ]


def _freeze() -> str:
    path = FREEZE
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "unfrozen"


def measure() -> dict[str, Any]:
    rows = [evaluate(c) for c in controls()]
    bound = boundary()
    return {
        "schema": "p04-effect-integration-results-2",
        "contract": "p04-effect-integration-2",
        "supersedes": "p04-effect-integration-1 (results.json, kept unchanged)",
        "note": "offline synthetic measurement; not acceptance or independent evidence",
        "freeze_sha256": _freeze(),
        "controls": rows,
        "boundary": bound,
        "criteria": criteria(rows, bound),
        "frozen_and_independent_differ": _disagreements(rows),
        "counts": {
            "total": len(rows),
            "positive": sum(r["polarity"] == Polarity.POSITIVE for r in rows),
            "negative": sum(r["polarity"] == Polarity.NEGATIVE for r in rows),
            "diagnostic": sum(r["polarity"] == Polarity.DIAGNOSTIC for r in rows),
            "actual": sum(r["source"] == Source.ACTUAL for r in rows),
            "derived": sum(r["source"] == Source.DERIVED for r in rows),
            "contract_1": sum(r["contract"] == 1 for r in rows),
            "contract_2": sum(r["contract"] == 2 for r in rows),
        },
    }


def main(argv: list[str]) -> int:
    first, second = measure(), measure()
    text = json.dumps(first, indent=2, sort_keys=True) + "\n"
    deterministic = text == json.dumps(second, indent=2, sort_keys=True) + "\n"
    first["criteria"]["I7_deterministic"] = deterministic
    text = json.dumps(first, indent=2, sort_keys=True) + "\n"
    if "--write" in argv:
        if first["freeze_sha256"] == "unfrozen":
            raise SystemExit("commit freeze-2.json before recording the measurement")
        RESULTS.parent.mkdir(exist_ok=True)
        RESULTS.write_text(text)
    else:
        sys.stdout.write(text)
    return 0 if all(first["criteria"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
