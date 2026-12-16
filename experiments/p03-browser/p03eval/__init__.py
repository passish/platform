"""Independent #83 evaluator. Only this package reads the answer key.

Completion comes from the target's own records, not from the procedure's claim. Findings
are counted as matched, unmatched, missed (complete runs) or unresolved (incomplete
runs); there is no aggregate score.
"""

import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ANSWERS = Path(__file__).resolve().parent / "answers-v2.json"
FINDING = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
COMPLETING_EVENT = {"shop": "order_placed", "booking": "booking_cancelled"}


def load_answers() -> dict[str, Any]:
    return json.loads(ANSWERS.read_text())


def evaluate(
    case_id: str,
    revision: str,
    claimed_complete: bool,
    findings: Iterable[str],
    snapshot: dict[str, Any],
    records: list[dict[str, Any]],
    answers: dict[str, Any] | None = None,
) -> dict[str, Any]:
    answers = answers if answers is not None else load_answers()
    if revision != answers["revision"]:
        raise ValueError("unknown revision")
    if case_id not in answers["cases"]:
        raise ValueError("unknown case")
    if not isinstance(claimed_complete, bool):
        raise ValueError("completion claim must be a boolean")
    reported = set()
    for finding in findings:
        if not isinstance(finding, str) or not FINDING.match(finding):
            raise ValueError("invalid finding identifier")
        reported.add(finding)
    key = answers["cases"][case_id]
    product = case_id.split("-", 1)[0]
    effect = COMPLETING_EVENT[product]
    target_complete = any(r["kind"] == effect for r in records)
    run_complete = claimed_complete and target_complete
    expected = set(key["defects"])
    if target_complete and not key["completable"]:
        outcome = "completed_unexpectedly"
    elif target_complete:
        outcome = "completed"
    elif key["completable"]:
        outcome = "incomplete"
    else:
        outcome = "stopped_as_expected"
    return {
        "case_id": case_id,
        "outcome": outcome,
        "claimed_complete": claimed_complete,
        "target_complete": target_complete,
        "claim_disagrees_with_target": claimed_complete != target_complete,
        "target_matches_intended": snapshot == key["intended"],
        "matched": sorted(reported & expected),
        "unmatched": sorted(reported - expected),
        "missed": sorted(expected - reported) if run_complete else [],
        "unresolved": [] if run_complete else sorted(expected - reported),
        "effects": [r["kind"] for r in records],
    }
