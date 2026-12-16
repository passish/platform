"""Compare a runner's per-record verdict digests and accounting with the reference.

Usage: ``python -m evaluation.p03.comparison.compare RECORDS RUNNER_RESULTS`` where
RUNNER_RESULTS maps each record name to the full verdict that runner produced, or is
a Promptfoo ``-o results.json`` file whose assertion reasons carry the verdicts.
"""

import json
import sys
from pathlib import Path
from typing import Any

from evaluation.p03.envelope import digest
from evaluation.p03.evaluator.scoring import account


def compare(records: list[dict[str, Any]], produced: dict[str, Any]) -> dict[str, Any]:
    reference = {r["name"]: r["verdict"] for r in records}
    missing = sorted(set(reference) - set(produced))
    unexpected = sorted(set(produced) - set(reference))
    differing = sorted(
        name
        for name in set(reference) & set(produced)
        if digest(produced[name]) != digest(reference[name])
    )
    ordered = sorted(reference)
    same_accounting = digest(account(reference[n] for n in ordered)) == digest(
        account(produced[n] for n in ordered if n in produced)
    )
    return {
        "records": len(reference),
        "produced": len(produced),
        "missing": missing,
        "unexpected": unexpected,
        "differing": differing,
        "equal_verdicts": not (missing or unexpected or differing),
        "equal_accounting": same_accounting,
    }


def from_promptfoo(output: dict[str, Any]) -> dict[str, Any]:
    produced = {}
    for result in output["results"]["results"]:
        (component,) = result["gradingResult"]["componentResults"]
        produced[result["vars"]["record"]] = json.loads(component["reason"])
    return produced


if __name__ == "__main__":
    loaded = json.loads(Path(sys.argv[1]).read_text())
    runner = json.loads(Path(sys.argv[2]).read_text())
    if "evalId" in runner:
        runner = from_promptfoo(runner)
    print(json.dumps(compare(loaded, runner), sort_keys=True, indent=2))
