"""Promptfoo Python assertion delegating to the evaluator-only P03 scorer.

The echo provider returns the record name; this assertion loads that record from
``P03_RECORDS`` and returns the full verdict as the reason, so nothing is re-derived
by Promptfoo itself.
"""

import json
import os
import sys
from functools import cache
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from evaluation.p03.evaluator.scoring import load_key, score  # noqa: E402


@cache
def records() -> dict[str, Any]:
    loaded = json.loads(Path(os.environ["P03_RECORDS"]).read_text())
    return {record["name"]: record["submission"] for record in loaded}


def get_assert(output: str, context: dict[str, Any]) -> dict[str, Any]:
    name = context["vars"]["record"]
    if output.strip() != name:
        return {"pass": False, "score": 0, "reason": json.dumps({"error": "echo_mismatch"})}
    verdict = json.loads(json.dumps(score(**records()[name], key=load_key())))
    return {
        "pass": verdict["status"] != "rejected",
        "score": 1 if verdict["status"] != "rejected" else 0,
        "reason": json.dumps(verdict, sort_keys=True),
    }
