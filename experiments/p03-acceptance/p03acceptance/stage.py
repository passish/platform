"""Evaluator-side staging, run as its own process before any case starts.

    python -I stage.py MODE CASES_JSON COMMITTED_SHA256 RUN_DIR CONFIG_ID...

It alone reads the private case set. Before writing anything it refuses, with exit code 3
and the problems on stdout, when:

- the digest differs from the committed value;
- the schema is wrong for the mode (``withheld`` for acceptance, ``synthetic-control`` for
  controls, so a withheld set cannot be run as a control);
- in acceptance mode, the store fails the location rules or #90 ``withheld_gaps`` is not
  empty (approved review, reviewer independent of the generator).

Otherwise it writes three things:

- ``RUN_DIR/evaluator/plan.json``: opaque case IDs mapped to case keys. Evaluator only.
- ``RUN_DIR/evaluator/fixtures/fx-*.json``: one fixture per case for the target process.
  It holds the category, the data and the faults, but no expectation.
- ``RUN_DIR/host/schedule.json``: what the host may know. Run and case IDs, product,
  opaque fixture reference, attempt, configuration and seed base.

The host process reads only the schedule. It never opens the case set, the plan or the
fixtures.
"""

import hashlib
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from p03acceptance import cases, evaluate
    from p03acceptance.plan import plan_runs

    mode, cases_path, committed, run_dir = argv[1], Path(argv[2]), argv[3], Path(argv[4])
    configs = argv[5:]
    doc = json.loads(cases_path.read_text())
    problems = []
    if hashlib.sha256(canonical(doc)).hexdigest() != committed:
        problems.append("case_set_digest")
    provenance = "withheld" if mode == "acceptance" else "synthetic-control"
    problems += [f"schema:{p}" for p in cases.schema_problems(doc, provenance=provenance)]
    if mode == "acceptance" and not problems:
        problems += [f"store:{p}" for p in cases.location_problems(cases_path.parent)]
        sys.path.insert(1, str(evaluate.REPO))
        manifest = json.loads(
            (Path(__file__).resolve().parents[1] / "freeze/manifest-4fdb062.json").read_text()
        )
        scoring = evaluate.load_frozen(evaluate.SCORING, "p03_acceptance_scoring", manifest)
        problems += [
            f"withheld:{g}"
            for g in scoring.withheld_gaps(
                doc, key_location=cases_path, candidate_root=Path(tempfile.gettempdir())
            )
        ]
    if problems:
        print(json.dumps({"problems": problems}))
        return 3
    evaluator, host = run_dir / "evaluator", run_dir / "host"
    (evaluator / "fixtures").mkdir(parents=True)
    host.mkdir()
    (evaluator / "records").mkdir()
    for directory in (run_dir, evaluator, evaluator / "fixtures", evaluator / "records", host):
        os.chmod(directory, 0o700)
    planned, runs = plan_runs(doc["cases"], configs, int(os.environ.get("P03_REPEATS", "3")))
    by_key = {c["case_key"]: c for c in doc["cases"]}
    refs = {}
    for case in planned:
        ref = "fx-" + secrets.token_hex(8)
        refs[case["case_id"]] = ref
        source = by_key[case["case_key"]]
        fixture = {
            "product": source["product"],
            "revision": doc["fixture_revision"],
            "case": {k: source[k] for k in ("product", "category", "fixture")},
        }
        (evaluator / "fixtures" / f"{ref}.json").write_text(json.dumps(fixture))
    plan = {
        "case_set_sha256": committed,
        "cases": [c | {"fixture_ref": refs[c["case_id"]]} for c in planned],
        "runs": runs,
    }
    (evaluator / "plan.json").write_text(json.dumps(plan, indent=1) + "\n")
    product = {c["case_id"]: c["product"] for c in planned}
    schedule = [
        {
            "run_id": r["run_id"],
            "case_id": r["case_id"],
            "product": product[r["case_id"]],
            "fixture_ref": refs[r["case_id"]],
            "attempt": r["attempt"],
            "configuration": r["configuration"],
            "seed_base": r["seed_base"],
            "order": r["order"],
        }
        for r in runs
    ]
    (host / "schedule.json").write_text(json.dumps(schedule, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
