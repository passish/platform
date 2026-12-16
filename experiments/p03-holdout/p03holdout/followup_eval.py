"""Evaluator process for the hosted follow-up, run after every scheduled run has ended.

    python -I followup_eval.py RUN_DIR CASES_JSON COMMITTED_SHA256 KIND

It runs the frozen holdout evaluator unchanged (``evaluator.main``) on the follow-up plan:
the same bridge-1 scoring, audits, integrity rules ``p03-holdout-integrity-2``, pairs and
comparative totals, over the 40 planned runs only. ``KIND`` ``acceptance`` evaluates the
reviewed withheld set (evaluator mode ``holdout``); ``control`` is for synthetic-control
sets in offline tests. The frozen evaluator checks readiness against the holdout shape
(120 runs), so its ``readiness`` is replaced by the follow-up readiness
(``followup_shape.readiness``: rules 2 over exactly 40 runs and 20 hosted pairs), and the
mode is recorded as ``followup``. Every other key is the frozen evaluator's output.

The comparative totals here cover only this follow-up's pairs. No run of holdout-1,
including its unpaired valid run, is read or counted.
"""

import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from p03holdout import evaluator, followup_shape

    run_dir, cases_path, committed, kind = argv[1], argv[2], argv[3], argv[4]
    if kind not in {"acceptance", "control"}:
        sys.stderr.write("kind must be acceptance or control\n")
        return 3
    mode = "holdout" if kind == "acceptance" else "control"
    code = evaluator.main(["evaluator.py", run_dir, cases_path, committed, mode])
    if code != 0:
        return code
    path = Path(run_dir) / "evaluator" / "verdicts.json"
    verdicts = json.loads(path.read_text())
    plan = json.loads((Path(run_dir) / "evaluator" / "plan.json").read_text())
    key_of = {c["case_id"]: c["case_key"] for c in plan["cases"]}
    planned = [
        {
            "run_id": r["run_id"],
            "case_key": key_of[r["case_id"]],
            "attempt": r["attempt"],
            "arm": r["configuration"],
        }
        for r in plan["runs"]
    ]
    verdicts["mode"] = "followup"
    verdicts["followup"] = followup_shape.LABEL
    verdicts["readiness"] = followup_shape.readiness(planned, verdicts["runs"], verdicts["pairs"])
    path.write_text(json.dumps(verdicts, indent=1, sort_keys=True) + "\n")
    path.chmod(0o600)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
