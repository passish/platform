"""Independent exact-ID accounting; findings are candidate input, never inferred."""

import json
from collections.abc import Iterable
from pathlib import Path


def score(
    case_id: str, revision: str, findings: Iterable[str], *, completed: bool
) -> dict[str, int | str]:
    answers = json.loads((Path(__file__).parent / "answers-v1.json").read_text())
    if revision != answers["revision"] or case_id not in answers["cases"]:
        raise ValueError("unknown case or mismatched revision")
    if type(completed) is not bool:
        raise ValueError("completion must be explicit")
    if isinstance(findings, str):
        raise ValueError("findings must be a collection of defect IDs")
    reported = list(findings)
    if any(not isinstance(item, str) or not item.strip() for item in reported):
        raise ValueError("findings must contain nonempty defect IDs")
    observed = set(reported)
    expected = set(answers["cases"][case_id]["defects"])
    return {
        "status": "complete" if completed else "inconclusive",
        "true_positive": len(expected & observed),
        "false_positive": len(observed - expected),
        "false_negative": len(expected - observed) if completed else 0,
        "unresolved": 0 if completed else len(expected - observed),
        "expected_defects": len(expected),
        "reported_findings": len(observed),
        "completed_cases": int(completed),
        "inconclusive_cases": int(not completed),
    }
