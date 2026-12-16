"""Export the same control records and reference verdicts for every runner comparison.

Usage: ``python -m evaluation.p03.comparison.export DIRECTORY`` (outside the repository).
Writes ``records.json`` (name, four run records, reference verdict) and
``promptfoo-tests.json`` (one test per record, carrying only the record name).
"""

import json
import sys
from pathlib import Path
from typing import Any

from evaluation.p03.controls import negative_controls, repeated_runs
from evaluation.p03.envelope import digest
from evaluation.p03.evaluator.scoring import load_key, score


def records() -> list[dict[str, Any]]:
    key = load_key()
    named = repeated_runs(key) + negative_controls(key)
    exported = []
    for index, (name, submission) in enumerate(named):
        verdict = json.loads(json.dumps(score(**submission, key=key)))
        exported.append(
            {
                "name": f"{index:03d}:{name}",
                "submission": submission,
                "verdict": verdict,
                "verdict_sha256": digest(verdict),
            }
        )
    return exported


def main(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    exported = records()
    (directory / "records.json").write_text(json.dumps(exported, sort_keys=True) + "\n")
    tests = [{"description": r["name"], "vars": {"record": r["name"]}} for r in exported]
    (directory / "promptfoo-tests.json").write_text(json.dumps(tests, indent=1) + "\n")
    print(json.dumps({"records": len(exported), "directory": directory.name}))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
