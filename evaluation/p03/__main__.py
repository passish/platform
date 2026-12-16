"""Run the deterministic P03 controls offline and print verdict accounting as JSON."""

import argparse
import json

from evaluation.p03.controls import negative_controls, repeated_runs
from evaluation.p03.evaluator.scoring import account, load_key, score

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--verdicts", action="store_true", help="include every per-run verdict")
args = parser.parse_args()
key = load_key()
named = repeated_runs(key) + negative_controls(key)
verdicts = [(name, score(**submission, key=key)) for name, submission in named]
result: dict[str, object] = {
    "repeated": account(v for name, v in verdicts if name.startswith("baseline:")),
    "controls_account": account(v for name, v in verdicts if not name.startswith("baseline:")),
    "controls": {
        name: verdict.get("reason") or verdict["status"]
        for name, verdict in verdicts
        if not name.startswith("baseline:")
    },
}
if args.verdicts:
    result["verdicts"] = [{"control": name, **verdict} for name, verdict in verdicts]
print(json.dumps(result, sort_keys=True, indent=2))
