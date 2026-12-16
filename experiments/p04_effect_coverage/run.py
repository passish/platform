"""Measure the frozen effect checks against their frozen controls (p04-effect-coverage-1).

Run from the repository root:

    uv run --frozen python -B -m experiments.p04_effect_coverage.run          # print
    uv run --frozen python -B -m experiments.p04_effect_coverage.run --write  # record

The harness evaluates every control at three levels and checks criteria E1-E6 from
``protocol.json``:

- predicate: the template check on the recorder's delivered values and snapshots;
- ``verify``: the frozen #111 verifier with the injected ``EXPECTATIONS`` and, as the
  baseline, with the frozen default mapping;
- ``attest``: the #119 evaluator entry point that ``Pipeline.execute`` calls, with and
  without injection, on the positive controls.

The #121 cancel expectation is evaluated on the H-CAN controls as a reference only.
Nothing here is acceptance evidence.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from experiments.p04_effect_coverage import effects
from experiments.p04_effect_coverage.controls import EffectControl, controls
from experiments.p04_effect_coverage.effects import EFFECT_EXPECTATIONS, EXPECTATIONS, codes
from experiments.p04_promotion.evidence import attest
from experiments.p04_replay.evaluation import expectations as replay_expectations
from experiments.p04_replay.evaluation.verifier import _sent, verify
from experiments.p04_resilient_replay.evaluation.expectations import (
    EXPECTATIONS as RESILIENT_EXPECTATIONS,
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RESULTS = HERE / "evidence" / "results.json"
SYSTEM_PACKAGES = (
    "p04_discovery",
    "p04_learning",
    "p04_replay",
    "p04_promotion",
    "p04_integration",
    "p04_clarification",
    "p04_resilient_replay",
)
FORBIDDEN_FOR_CHECKS = (
    "experiments.p04_discovery",
    "experiments.p04_learning",
    "experiments.p04_promotion",
    "experiments.p04_integration",
    "experiments.p04_clarification",
    "experiments.p04_replay.replay",
    "experiments.p04_replay.repair",
    "experiments.p04_replay.plan",
)


def _imports(path: Path) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            found.append(node.module)
    return found


def boundary() -> dict[str, Any]:
    """E5: the system never imports this package; the checks import no system logic."""
    importers = sorted(
        str(path.relative_to(ROOT))
        for package in SYSTEM_PACKAGES
        for path in (ROOT / "experiments" / package).rglob("*.py")
        if any(m.startswith("experiments.p04_effect_coverage") for m in _imports(path))
    )
    checks_imports = sorted(
        m for m in _imports(Path(effects.__file__)) if m.startswith(FORBIDDEN_FOR_CHECKS)
    )
    return {"system_importers": importers, "forbidden_imports_in_effects": checks_imports}


def evaluate(control: EffectControl) -> dict[str, Any]:
    run = control.run
    acts = [e for e in run.events if e.kind == "act" and not e.raised]
    check = EFFECT_EXPECTATIONS[str(run.claim["goal"])].check
    problems = check(_sent(acts), run.before, run.after)
    injected = verify(run.claim, run.events, run.references, EXPECTATIONS)
    baseline = verify(run.claim, run.events, run.references)
    row: dict[str, Any] = {
        "name": control.name,
        "template": control.template,
        "polarity": control.polarity,
        "source": control.source,
        "expected_codes": list(control.expected_codes),
        "observed_codes": codes(problems),
        "problems": problems,
        "verify_injected": injected.verdict,
        "verify_baseline": baseline.verdict,
        "baseline_problems": list(baseline.problems),
    }
    if control.template == "H-CAN":
        reference = RESILIENT_EXPECTATIONS[effects.CANCEL].check(_sent(acts), run.before, run.after)
        row["reference_121_accepts"] = not reference
    if control.polarity == "positive":
        with_injection = attest(
            run.order, run.claim, run.events, run.seen, run.references, EXPECTATIONS
        )
        without = attest(run.order, run.claim, run.events, run.seen, run.references)
        row["attest_injected"] = str(with_injection.verdict)
        row["attest_baseline"] = str(without.verdict)
        row["attest_injected_failed_checks"] = [n for n, ok in with_injection.checks if not ok]
    return row


def criteria(rows: list[dict[str, Any]], bound: dict[str, Any]) -> dict[str, bool]:
    positives = [r for r in rows if r["polarity"] == "positive"]
    negatives = [r for r in rows if r["polarity"] == "negative"]
    templates = {"H-CAN", "H-REG", "S-ADD"}
    return {
        "E1_positives_accepted": all(
            r["observed_codes"] == [] and r["verify_injected"] == "verified" for r in positives
        )
        and {r["template"] for r in positives} == templates,
        "E2_negatives_rejected_with_declared_codes": all(
            r["observed_codes"] == r["expected_codes"] and r["verify_injected"] == "disputed"
            for r in negatives
        )
        and all(
            {code for r in negatives if r["template"] == t for code in r["expected_codes"]}
            >= {"missing_effect", "wrong_effect", "extra_effect"}
            for t in templates
        ),
        "E3_baseline_gap_and_prior_expectations_preserved": all(
            r["verify_baseline"] == "disputed" for r in positives
        )
        and all(EXPECTATIONS[k] is v for k, v in replay_expectations.EXPECTATIONS.items()),
        "E4_attest_injection_path": all(
            r["attest_injected"] == "verified" and r["attest_baseline"] == "disputed"
            for r in positives
        ),
        "E5_boundary": bound["system_importers"] == []
        and bound["forbidden_imports_in_effects"] == [],
    }


def measure() -> dict[str, Any]:
    rows = [evaluate(c) for c in controls()]
    bound = boundary()
    found = criteria(rows, bound)
    reference = [r for r in rows if "reference_121_accepts" in r]
    return {
        "schema": "p04-effect-coverage-results-1",
        "contract": "p04-effect-coverage-1",
        "note": "offline synthetic measurement; not acceptance or independent evidence",
        "freeze_sha256": hashlib.sha256((HERE / "freeze.json").read_bytes()).hexdigest(),
        "controls": rows,
        "boundary": bound,
        "criteria": found,
        "reference_121_cancel": {
            "agrees_with_polarity": [
                r["name"]
                for r in reference
                if r["reference_121_accepts"] == (r["polarity"] == "positive")
            ],
            "disagrees_with_polarity": [
                r["name"]
                for r in reference
                if r["reference_121_accepts"] != (r["polarity"] == "positive")
            ],
        },
        "counts": {
            "positive": sum(r["polarity"] == "positive" for r in rows),
            "negative": sum(r["polarity"] == "negative" for r in rows),
            "actual": sum(r["source"] == "actual" for r in rows),
            "derived": sum(r["source"] == "derived" for r in rows),
        },
    }


def main(argv: list[str]) -> int:
    first, second = measure(), measure()
    text = json.dumps(first, indent=2, sort_keys=True) + "\n"
    deterministic = text == json.dumps(second, indent=2, sort_keys=True) + "\n"
    first["criteria"]["E6_deterministic"] = deterministic
    text = json.dumps(first, indent=2, sort_keys=True) + "\n"
    if "--write" in argv:
        RESULTS.parent.mkdir(exist_ok=True)
        RESULTS.write_text(text)
    else:
        sys.stdout.write(text)
    return 0 if all(first["criteria"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
