"""Evaluator-side staging for the hosted follow-up, run as its own process.

    python -I followup_stage.py KIND CASES_JSON COMMITTED_SHA256 RUN_DIR

``KIND`` is ``acceptance`` (the reviewed withheld set; the only kind the follow-up driver
uses) or ``control`` (synthetic-control sets in offline tests). It runs the frozen #86
stager unchanged over all four arms in their frozen order and 3 repeats, which rebuilds
the original holdout plan with fresh opaque case and run IDs, the #86 rotation and the
seed bases. It then keeps only the follow-up cells (``followup_shape.restrict``): the
hosted arms in attempts 2 and 3, each with its original ``order``, ``attempt`` and seed
base, in both the evaluator plan and the host schedule. Every case keeps its fixture.

It refuses with exit code 3 and the problems on stdout when the frozen stager refuses or
the kept cells do not have the follow-up shape. The host reads only the schedule.
"""

import json
import os
import shutil
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from p03holdout import followup_shape, paths
    from p03holdout.arms import ARMS

    paths.install()
    from p03acceptance import stage

    kind, cases_path, committed, run_dir = argv[1], argv[2], argv[3], Path(argv[4])
    if kind not in {"acceptance", "control"}:
        print(json.dumps({"problems": ["kind"]}))
        return 3
    os.environ["P03_REPEATS"] = str(followup_shape.ORIGINAL["repeats"])
    code = stage.main(["stage.py", kind, cases_path, committed, str(run_dir), *ARMS])
    if code != 0:
        return code  # The frozen stager printed its problems and wrote nothing.
    plan_path = run_dir / "evaluator" / "plan.json"
    schedule_path = run_dir / "host" / "schedule.json"
    plan = json.loads(plan_path.read_text())
    original = len(plan["runs"])
    plan["runs"] = followup_shape.restrict(plan["runs"])
    plan["derived"] = {
        "label": followup_shape.LABEL,
        "original_runs": original,
        "kept_runs": len(plan["runs"]),
    }
    kept = {r["run_id"] for r in plan["runs"]}
    schedule = [r for r in json.loads(schedule_path.read_text()) if r["run_id"] in kept]
    problems = followup_shape.schedule_problems(schedule)
    if original != followup_shape.ORIGINAL["cases"] * 3 * len(ARMS):
        problems.append("original_runs")
    if problems:
        for name in ("evaluator", "host"):
            shutil.rmtree(run_dir / name, ignore_errors=True)
        print(json.dumps({"problems": problems}))
        return 3
    plan_path.write_text(json.dumps(plan, indent=1) + "\n")
    schedule_path.write_text(json.dumps(schedule, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main(sys.argv))
