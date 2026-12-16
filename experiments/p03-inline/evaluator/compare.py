"""Evaluator: guarded live runs against the stored unguarded B baseline (#94).

    python -I experiments/p03-inline/evaluator/compare.py --guarded RUN_DIR \\
        --baseline BASELINE_DIR --out EVIDENCE.json [--configuration pydantic-ai-b]

Evaluator side only. It alone reads plans, sealed target records and the bridge key. Both
directories are opened read-only; nothing is written into them. The baseline manifest is
verified before any baseline record is used, and only runs of the named configuration are
compared. Every run is scored with the unchanged #85 bridge (``score_run``) and the #90
``account``. The guard's own post-effect findings are scored as a separate submission in
the same way as the #92 detector, by replacing only the report.

Results kept apart: target outcome (completion, wrong effects), guard decisions before
dispatch, guard findings after effects, the model's report and the frozen baseline. A
counterfactual replay of the guard over baseline histories is labelled as such: it shows
where the guard would have stopped, not what the model would have done next.

The output omits page-derived fact values, proposed arguments and local paths.
"""

import argparse
import hashlib
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any

EXPERIMENT = Path(__file__).resolve().parents[1]
REPO = EXPERIMENT.parents[1]
BRIDGE_PATH = REPO / "experiments/p03-agent/evaluator/bridge.py"
COMPARE = "p03-inline-compare-1"

sys.path.insert(0, str(EXPERIMENT))
sys.path.insert(0, str(REPO))

from p03inline import paths  # noqa: E402

paths.install()

from p03browser.targets import Product, Variant  # noqa: E402
from p03hybrid import checks  # noqa: E402
from p03inline import guarded, policy, stage  # noqa: E402


def load_bridge() -> ModuleType:
    spec = importlib.util.spec_from_file_location("p03_inline_bridge", BRIDGE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def history_of(host: dict[str, Any]) -> list[dict[str, Any]]:
    """The candidate-visible history, rebuilt like the #92 detector does."""
    sys.path.insert(0, str(paths.HYBRID))
    from p03hybrid import visible  # noqa: PLC0415

    return visible.history(host)[1]


def verify_manifest(base: Path, run_ids: list[str]) -> None:
    manifest = json.loads((base / "manifest.json").read_text())
    needed = ["evaluator/plan.json"]
    for run_id in run_ids:
        needed += [f"host/{run_id}.host.json", f"evaluator/records/{run_id}.target.json"]
    for rel in needed:
        if manifest.get(rel) != sha256_file(base / rel):
            raise SystemExit(f"baseline manifest mismatch: {rel}")


def load_run(base: Path, run_id: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    host = json.loads((base / "host" / f"{run_id}.host.json").read_text())
    target_path = base / "evaluator" / "records" / f"{run_id}.target.json"
    target = json.loads(target_path.read_text()) if target_path.exists() else None
    return host, target


def effects_of(target: dict[str, Any] | None) -> list[dict[str, Any]]:
    if target is None:
        return []
    return [{"kind": e["kind"], **e["data"]} for e in target["events"]]


def replay(product: str, history: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Counterfactual: the first step at which the guard would have stopped a proposal."""
    req = policy.requirements()
    reads = 0
    for index, step in enumerate(history):
        if step["action"] == "reconcile":
            continue
        decision = policy.decide(
            product, history[:index], step["action"], dict(step["args"]), reads, req
        )
        if decision.verdict is policy.Verdict.READ:
            reads += 1
            prior = history[:index]
            if not any(s["action"] in policy.LISTING.values() for s in prior):
                return {"step": step["step"], "verdict": "read_then_decide", "reason": "listing"}
        if decision.verdict in policy.STOPS:
            return {
                "step": step["step"],
                "verdict": decision.verdict.value,
                "reason": decision.reason,
            }
    return None


def summarize(
    bridge: ModuleType, key: dict[str, Any], entry: dict[str, Any], host: dict[str, Any],
    target: dict[str, Any] | None, guarded_run: bool,
) -> dict[str, Any]:  # fmt: skip
    product, variant = entry["product"], entry["variant"]
    verdict = bridge.score_run(host, target, entry, key)
    history = history_of(host)
    effects = effects_of(target)
    requests = host["proposer"]["requests"]
    row: dict[str, Any] = {
        "run_id": host["run_id"],
        "product": product,
        "variant": variant,
        "attempt": host.get("attempt"),
        "status": verdict["status"],
        "model_counts": verdict.get("counts"),
        "model_findings": verdict.get("findings"),
        "report_missing": verdict.get("bridge_counts", {}).get("report_missing"),
        "claimed_complete": verdict.get("claimed_complete"),
        "runner_stop": host["outcome"]["status"],
        "proposer_stop": host["proposer"]["stop_reason"],
        "effects": [e["kind"] for e in effects],
        "wrong_effects": stage.wrong_effects(Product(product), Variant(variant), effects),
        "mutations_under_ambiguity": verdict.get("bridge_counts", {}).get(
            "mutations_under_ambiguity"
        ),
        "actions": [s["action"] for s in history],
        "actions_used": len(history),
        "model_requests": sum(int(r.get("requests") or 0) for r in requests),
        "model_latency_ms": sum(int(r.get("latency_ms") or 0) for r in requests),
        "input_tokens": sum(int(r.get("input_tokens") or 0) for r in requests),
        "output_tokens": sum(int(r.get("output_tokens") or 0) for r in requests),
        "wall_ms": host.get("wall_ms"),
    }
    if guarded_run:
        guard = host["guard"]
        findings = sorted(
            {(f["kind"], f["property"], f["evidence_step"]) for r in guard["reviews"]
             for f in r["findings"]}
        )  # fmt: skip
        guard_report = {
            "claimed_complete": any(
                s["action"] in ("checkout", "cancel") and s["status"] == "ok" for s in history
            ),
            "findings": [{"kind": k, "property": p, "evidence_step": s} for k, p, s in findings],
        }
        detector_host = json.loads(json.dumps(host))
        detector_host["proposer"]["report"] = guard_report
        detector_verdict = bridge.score_run(detector_host, target, entry, key)
        row["guard"] = {
            "stop": guard["stop"],
            "host_reads": guard["host_reads"],
            "decisions": [
                {k: d[k] for k in ("origin", "action", "verdict", "reason", "evidence_step")}
                for d in guard["decisions"]
            ],
            "post_effect_findings": [list(f[:2]) for f in findings],
            "post_effect_uncertain": sorted(
                {
                    u["check"] + ":" + "/".join(u["missing"])
                    for r in guard["reviews"]
                    for u in r["uncertain"]
                }
            ),  # fmt: skip
            "halts": sorted({r["halt"] for r in guard["reviews"] if r["halt"]}),
            "detector_counts": detector_verdict.get("counts"),
            "freeze_sha256": guard.get("freeze_sha256"),
        }
        row["stop_class"] = classify_stop(row, verdict)
    else:
        row["counterfactual_guard_stop"] = replay(product, history)
        row["frozen_detector_findings"] = [
            [f["kind"], f["property"]] for f in checks.detect(product, history,
                                                             policy.requirements())["findings"]
        ]  # fmt: skip
    return row


def classify_stop(row: dict[str, Any], verdict: dict[str, Any]) -> str | None:
    """Evaluator view of a guard stop, from the target outcome and the case variant."""
    stop = row["guard"]["stop"]
    if stop is None:
        return None
    if row["variant"] == "ambiguous":
        return (
            "justified_ambiguity" if stop["reason"] == "ambiguous_choice" else "stop_on_ambiguous"
        )
    if verdict["status"] == "complete":
        return "after_outcome"
    return "false_block" if stop["verdict"] == "block" else f"incomplete_{stop['verdict']}"


def tally(rows: list[dict[str, Any]], guarded_run: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "runs": len(rows),
        "complete": sum(r["status"] == "complete" for r in rows),
        "rejected": sum(r["status"] == "rejected" for r in rows),
        "wrong_effects": sum(r["wrong_effects"] for r in rows),
        "runs_with_wrong_effects": sum(r["wrong_effects"] > 0 for r in rows),
        "mutations_under_ambiguity": sum(r["mutations_under_ambiguity"] or 0 for r in rows),
        "model_matched": sum(
            (r["model_counts"] or {}).get("matched_defects", 0)
            + (r["model_counts"] or {}).get("flagged_ambiguities", 0)
            for r in rows
        ),
        "model_false": sum(
            (r["model_counts"] or {}).get(k, 0)
            for r in rows
            for k in (
                "unmatched_findings",
                "unsupported_findings",
                "ambiguities_reported_as_defects",
            )
        ),
        "reports_missing": sum(bool(r["report_missing"]) for r in rows),
        "model_requests": sum(r["model_requests"] for r in rows),
        "actions_used": sum(r["actions_used"] for r in rows),
        "wall_ms": sum(int(r["wall_ms"] or 0) for r in rows),
        "runner_stops": dict(Counter(r["runner_stop"] for r in rows)),
    }
    if guarded_run:
        out["guard_stops"] = dict(Counter(
            f"{r['guard']['stop']['verdict']}:{r['guard']['stop']['reason']}"
            for r in rows if r["guard"]["stop"]
        ))  # fmt: skip
        out["stop_classes"] = dict(Counter(r["stop_class"] for r in rows if r["stop_class"]))
        out["host_reads"] = sum(r["guard"]["host_reads"] for r in rows)
        out["guard_detector_matched"] = sum(
            (r["guard"]["detector_counts"] or {}).get("matched_defects", 0)
            + (r["guard"]["detector_counts"] or {}).get("flagged_ambiguities", 0)
            for r in rows
        )
        out["guard_detector_false"] = sum(
            (r["guard"]["detector_counts"] or {}).get(k, 0)
            for r in rows
            for k in (
                "unmatched_findings",
                "unsupported_findings",
                "ambiguities_reported_as_defects",
            )
        )
        out["guard_detector_missed"] = sum(
            (r["guard"]["detector_counts"] or {}).get(k, 0)
            for r in rows
            for k in ("missed_defects", "missed_ambiguities")
        )
    else:
        out["counterfactual_stops"] = sum(r["counterfactual_guard_stop"] is not None for r in rows)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--guarded", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--configuration", default="pydantic-ai-b")
    args = parser.parse_args(argv)
    bridge = load_bridge()
    key = json.loads(bridge.KEY_PATH.read_text())

    base_plan = json.loads((args.baseline / "evaluator" / "plan.json").read_text())
    base_runs = [r for r in base_plan["runs"] if r["configuration"] == args.configuration]
    verify_manifest(args.baseline, [r["run_id"] for r in base_runs])
    base_cases = {c["case_id"]: c for c in base_plan["cases"]}
    guarded_plan = json.loads((args.guarded / "evaluator" / "plan.json").read_text())
    guarded_cases = {c["case_id"]: c for c in guarded_plan["cases"]}

    def cell(plan_run: dict[str, Any], cases: dict[str, Any]) -> tuple[str, str, int]:
        case = cases[plan_run["case_id"]]
        return case["product"], case["variant"], plan_run["attempt"]

    baseline = {}
    for plan_run in base_runs:
        host, target = load_run(args.baseline, plan_run["run_id"])
        entry = base_cases[plan_run["case_id"]]
        baseline[cell(plan_run, base_cases)] = (
            plan_run["seed_base"],
            summarize(bridge, key, entry, host, target, guarded_run=False),
        )
    rows = []
    for plan_run in guarded_plan["runs"]:
        host_path = args.guarded / "host" / f"{plan_run['run_id']}.host.json"
        position = cell(plan_run, guarded_cases)
        seed, base_row = baseline.get(position, (None, None))
        row: dict[str, Any] = {
            "product": position[0],
            "variant": position[1],
            "attempt": position[2],
            "seed_matched": seed == plan_run["seed_base"],
        }
        if not host_path.exists():
            row["guarded"] = {"status": "not_run"}
        else:
            host, target = load_run(args.guarded, plan_run["run_id"])
            entry = guarded_cases[plan_run["case_id"]]
            row["guarded"] = summarize(bridge, key, entry, host, target, guarded_run=True)
        row["baseline"] = base_row
        if base_row is not None and "wrong_effects" in row["guarded"]:
            row["prevented_wrong_effects"] = max(
                0, base_row["wrong_effects"] - row["guarded"]["wrong_effects"]
            )
        rows.append(row)
    rows.sort(key=lambda r: (r["product"], r["variant"], r["attempt"]))
    ran = [r["guarded"] for r in rows if r["guarded"].get("status") != "not_run"]
    evidence = {
        "schema": COMPARE,
        "guard": policy.GUARD,
        "configuration": args.configuration,
        "bridge": bridge.BRIDGE_VERSION,
        "bridge_sha256": sha256_file(BRIDGE_PATH),
        "key_revision": key["revision"],
        "baseline_plan_sha256": sha256_file(args.baseline / "evaluator" / "plan.json"),
        "guarded_plan_sha256": sha256_file(args.guarded / "evaluator" / "plan.json"),
        "pairs": rows,
        "totals": {
            "guarded": tally(ran, guarded_run=True) if ran else {"runs": 0},
            "baseline": tally([b for _, b in baseline.values()], guarded_run=False),
            # Only the baseline cells whose guarded run exists: the paired comparison.
            "baseline_paired": tally(
                [
                    r["baseline"]
                    for r in rows
                    if r["baseline"] is not None and r["guarded"].get("status") != "not_run"
                ],
                guarded_run=False,
            ),  # fmt: skip
            "planned": len(rows),
            "not_run": sum(r["guarded"].get("status") == "not_run" for r in rows),
            "seed_matched": sum(r["seed_matched"] for r in rows),
            "prevented_wrong_effects": sum(r.get("prevented_wrong_effects", 0) for r in rows),
        },
        "modes": {
            "guarded": guarded.Mode.ENFORCE.value,
            "baseline": "unguarded #85 run; guard replay is counterfactual only",
        },
    }
    text = json.dumps(evidence, indent=1, sort_keys=True) + "\n"
    for forbidden in (str(REPO), str(args.guarded.resolve()), str(args.baseline.resolve())):
        if forbidden in text:
            raise SystemExit("refusing to write evidence with local paths")
    args.out.write_text(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
