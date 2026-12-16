"""Curate one trial directory into a committed evidence file. Run after the evaluator.

    python -m p03agent.summarize RUN_DIR OUT_JSON

Keeps per-run outcomes, verdict counts, bridge counts, proposer stop reasons, calls,
tokens, latency, invalid-output categories and digests. Drops page-derived facts and
excerpts of model output, which stay in the private run directory.
"""

import hashlib
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def stats(values: list[int]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {
        "n": len(values),
        "min": ordered[0],
        "median": statistics.median(ordered),
        "max": ordered[-1],
        "sum": sum(ordered),
    }


def main(argv: list[str]) -> int:
    run_dir, out = Path(argv[1]), Path(argv[2])
    trial = json.loads((run_dir / "trial.json").read_text())
    evaluated = json.loads((run_dir / "evaluator/verdicts.json").read_text())
    plan = json.loads((run_dir / "evaluator/plan.json").read_text())
    cases = {c["case_id"]: c for c in plan["cases"]}
    order = {r["run_id"]: r for r in plan["runs"]}
    rows: list[dict[str, Any]] = []
    per_config: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    invalid: dict[str, Counter[str]] = defaultdict(Counter)
    for verdict in evaluated["verdicts"]:
        run_id = verdict["run_id"]
        hostfile = run_dir / "host" / f"{run_id}.host.json"
        record = json.loads(hostfile.read_text())
        requests = record["proposer"]["requests"]
        config = record["configuration"]
        model_requests = [r for r in requests if r.get("requests")]
        for r in model_requests:
            per_config[config]["latency_ms"].append(r.get("latency_ms", 0))
            if isinstance(r.get("input_tokens"), int):
                per_config[config]["input_tokens"].append(r["input_tokens"])
            if isinstance(r.get("output_tokens"), int):
                per_config[config]["output_tokens"].append(r["output_tokens"])
        per_config[config]["case_wall_ms"].append(record["wall_ms"])
        per_config[config]["requests_per_case"].append(sum(r.get("requests", 0) for r in requests))
        per_config[config]["actions_per_case"].append(
            sum(1 for e in record["runner_output"] if e["kind"] == "action")
        )
        if record["proposer"].get("invalid_output"):
            invalid[config][record["proposer"]["invalid_output"]["category"]] += 1
        case = cases[verdict["case_id"]] if verdict.get("case_id") in cases else {}
        rows.append(
            {
                "order": order[run_id]["order"],
                "run_id": run_id,
                "case_id": verdict.get("case_id"),
                "product": case.get("product"),
                "variant": case.get("variant"),
                "attempt": verdict.get("attempt"),
                "configuration": config,
                "status": verdict["status"],
                "reason": verdict.get("reason"),
                "claimed_complete": verdict.get("claimed_complete"),
                "claim_mismatch": verdict.get("claim_mismatch"),
                "findings": verdict.get("findings"),
                "counts": verdict.get("counts"),
                "bridge_counts": verdict.get("bridge_counts"),
                "runner_stop": record["outcome"],
                "proposer_stop": record["proposer"]["stop_reason"],
                "actions": [
                    e["payload"]["action"] for e in record["runner_output"] if e["kind"] == "action"
                ],
                "observation_statuses": [
                    e["payload"]["status"] for e in record["runner_input"][1:]
                ],
                "browser_failures": record["browser"]["failures"],
                "model_requests": len(model_requests),
                "input_tokens": sum(r.get("input_tokens") or 0 for r in model_requests),
                "output_tokens": sum(r.get("output_tokens") or 0 for r in model_requests),
                "wall_ms": record["wall_ms"],
                "contract_check": record["contract_check"],
                "telemetry": {
                    k: record["telemetry"].get(k)
                    for k in ("converted", "spans", "envelopes", "raw_values_exported")
                },
                "host_record_sha256": hashlib.sha256(hostfile.read_bytes()).hexdigest(),
                "target_seal_sha256": record["target_seal_sha256"],
            }
        )
    rows.sort(key=lambda r: r["order"])
    summary = {
        "schema": "p03-agent-evidence/1",
        "trial": trial,
        "bridge": {
            k: evaluated[k] for k in ("bridge", "bridge_sha256", "key_revision", "key_sha256")
        },
        "accounting": evaluated["accounting"],
        "measurements": {
            c: {k: stats(v) for k, v in sorted(m.items())} for c, m in sorted(per_config.items())
        },
        "invalid_output_categories": {c: dict(v) for c, v in sorted(invalid.items())},
        "cost": "unknown: local inference, no metering; energy not measured",
        "runs": rows,
    }
    out.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
