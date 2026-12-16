"""Acceptance evaluator process, run after every case has ended.

    python -I evaluator.py RUN_DIR CASES_JSON COMMITTED_SHA256 MODE

It alone, after staging, reads the private case set and the evaluator plan. Each run
gets three separate entries:

- ``bridge``: the frozen bridge-1 verdict and its counts, unchanged (see ``evaluate``).
- ``audit``: the acceptance-side observation support, ambiguity writes and reference
  alignment.
- ``reconciliation_audit``.

Accounting is per configuration and per (configuration, product, category), using the
frozen #90 ``account``, plus the paired listing. Output goes to the evaluator directory
only.
"""

import hashlib
import json
import sys
from pathlib import Path
from typing import Any


def run_audits(
    audit: Any,  # noqa: ANN401
    host: dict[str, Any],
    target: dict[str, Any] | None,
    case: dict[str, Any],
    revision: str,
) -> dict[str, Any]:
    """Acceptance audits for one run. A failure is recorded for that run only."""
    try:
        return {
            "observation_support": audit.observation_support(host, case["product"]),
            "ambiguity_writes": None
            if target is None
            else audit.ambiguity_writes(target, case["category"], case["requested"]),
            "reference_alignment": audit.reference_alignment(host, case, revision),
        }
    except Exception as error:  # noqa: BLE001 - one malformed record must not stop the rest.
        return {"audit_error": type(error).__name__}


def main(argv: list[str]) -> int:
    package = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(package))
    from p03acceptance import audit, cases, evaluate

    sys.path.insert(1, str(evaluate.REPO))  # scoring.py imports evaluation.p03.*
    run_dir, cases_path, committed, mode = Path(argv[1]), Path(argv[2]), argv[3], argv[4]
    manifest = json.loads((package / "freeze/manifest-4fdb062.json").read_text())
    doc = json.loads(cases_path.read_text())
    if cases.digest(doc) != committed:
        sys.stderr.write("case set digest differs from the commitment\n")
        return 3
    provenance = "withheld" if mode == "acceptance" else "synthetic-control"
    problems = cases.schema_problems(doc, provenance=provenance)
    if problems:
        sys.stderr.write("case set schema: " + ",".join(problems) + "\n")
        return 3
    bridge = evaluate.load_frozen(evaluate.BRIDGE, "p03_acceptance_bridge", manifest)
    scoring = evaluate.load_frozen(evaluate.SCORING, "p03_acceptance_scoring", manifest)
    evaluator = run_dir / "evaluator"
    plan = json.loads((evaluator / "plan.json").read_text())
    if plan["case_set_sha256"] != committed:
        sys.stderr.write("plan was staged from another case set\n")
        return 3
    by_key = {c["case_key"]: c for c in doc["cases"]}
    case_of = {c["case_id"]: by_key[c["case_key"]] for c in plan["cases"]}
    verdicts, entries = [], []
    for run in plan["runs"]:
        case = case_of[run["case_id"]]
        host_path = run_dir / "host" / f"{run['run_id']}.host.json"
        target_path = evaluator / "records" / f"{run['run_id']}.target.json"
        if not host_path.exists():
            verdict = {"run_id": run["run_id"], "status": "rejected", "reason": "host_missing"}
            verdicts.append(verdict)
            entries.append({"run_id": run["run_id"], "bridge": verdict})
            continue
        host = json.loads(host_path.read_text())
        target = json.loads(target_path.read_text()) if target_path.exists() else None
        verdict = evaluate.score(bridge, doc, case, run["case_id"], host, target)
        reconciliation = verdict.pop("reconciliation_audit", None)
        verdicts.append(verdict)
        entries.append(
            {
                "run_id": run["run_id"],
                "case_key": case["case_key"],
                "product": case["product"],
                "category": case["category"],
                "configuration": run["configuration"],
                "attempt": run["attempt"],
                "bridge": verdict,
                "audit": run_audits(audit, host, target, case, doc["fixture_revision"]),
                "reconciliation_audit": reconciliation,
                "runner_stop": host["outcome"]["status"],
                "proposer_stop": host["proposer"]["stop_reason"],
            }
        )
    out = {
        "mode": mode,
        "case_set_sha256": committed,
        "bridge_sha256": hashlib.sha256(evaluate.BRIDGE.read_bytes()).hexdigest(),
        "runs": entries,
        "accounting": evaluate.accounting(scoring, verdicts),
    }
    path = evaluator / "verdicts.json"
    path.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    path.chmod(0o600)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
