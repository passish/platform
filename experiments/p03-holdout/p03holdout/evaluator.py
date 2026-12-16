"""Holdout evaluator process, run after every scheduled run of every arm has ended.

    python -I evaluator.py RUN_DIR CASES_JSON COMMITTED_SHA256 MODE

It alone reads the case set, the evaluator plan, the target records and the ledgers. Each
run keeps separate entries that never feed each other:

- ``bridge``: the frozen bridge-1 verdict, through the unchanged #86 mapping
  (``evaluate.score``). Its ``configuration`` is the candidate configuration, identical in
  both arms; the arm is recorded beside it.
- ``acceptance_audit``: the #86 observation support, ambiguity writes and reference
  alignment, unchanged.
- ``effect_audit``: writes and effects bound to operation, actor and requested object.
- ``reservation_audit``: confirmation from the target record, and separately whether the
  candidate observed it; a returned page is never confirmation.
- ``support``: findings by source (guard review, model report).

Pairs (``pairs``): within one provider, the guard-off and guard-enforce runs of the same
case and attempt (local arms share request seeds; the hosted path has none), audited by
``audit.prevention``: journey-level reduction apart from demonstrated individual
prevention, and stops classed separately. A pair with a nonrun, a rejected run, an audit
error, incomplete evidence, a different task or an unbound write is ``comparable: false``
with its reason; ``comparative_totals`` count only comparable pairs, per provider and per
product and category, and list exclusions by reason. Every run record is kept. Providers
are compared only afterwards, as a listing of which cells ran (``across_providers``);
nothing is ranked.

Integrity (``integrity`` per run, ``readiness`` overall): trial validity apart from target
completion and claims (``audit.integrity``). An invalid run is kept with its reasons and
excludes its pair as ``integrity:``. ``readiness`` checks the planned shape of the mode,
then needs exactly the planned runs and pairs, each once, valid and comparable; target
completion is counted beside it.

Hosted calls (``hosted``): per run, the relay ledger's attempts, outcome categories,
latency and reported token counts. No text is in the ledger. Cost stays unknown.

Accounting: frozen #90 ``account`` per arm and per (arm, product, category), on copies of
the bridge verdicts relabelled by arm. The stored verdicts stay unchanged.
"""

import hashlib
import json
import sys
from pathlib import Path
from typing import Any


def _groups(pairs: list[dict[str, Any]]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    out: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for pair in pairs:
        out.setdefault((pair["product"], pair["category"]), []).append(pair)
    return out


def main(argv: list[str]) -> int:
    holdout = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(holdout))
    from p03holdout import audit as holdout_audit
    from p03holdout import paths
    from p03holdout.arms import ENFORCE, OFF, Provider

    paths.install()
    from p03acceptance import audit, cases, evaluate
    from p03acceptance.evaluator import run_audits

    sys.path.insert(1, str(evaluate.REPO))  # scoring.py imports evaluation.p03.*
    run_dir, cases_path, committed, mode = Path(argv[1]), Path(argv[2]), argv[3], argv[4]
    manifest = json.loads((paths.ACCEPTANCE / "freeze/manifest-4fdb062.json").read_text())
    doc = json.loads(cases_path.read_text())
    if cases.digest(doc) != committed:
        sys.stderr.write("case set digest differs from the commitment\n")
        return 3
    provenance = "withheld" if mode == "holdout" else "synthetic-control"
    problems = cases.schema_problems(doc, provenance=provenance)
    if problems:
        sys.stderr.write("case set schema: " + ",".join(problems) + "\n")
        return 3
    bridge = evaluate.load_frozen(evaluate.BRIDGE, "p03_holdout_bridge", manifest)
    scoring = evaluate.load_frozen(evaluate.SCORING, "p03_holdout_scoring", manifest)
    evaluator = run_dir / "evaluator"
    plan = json.loads((evaluator / "plan.json").read_text())
    if plan["case_set_sha256"] != committed:
        sys.stderr.write("plan was staged from another case set\n")
        return 3
    nonrun_path = run_dir / "host" / "nonruns.json"
    nonruns = (
        {n["run_id"]: n["reason"] for n in json.loads(nonrun_path.read_text())}
        if nonrun_path.exists()
        else {}
    )
    ledger_path = run_dir / "relay" / "ledger.jsonl"
    hosted_lines = (
        [json.loads(x) for x in ledger_path.read_text().splitlines() if x]
        if ledger_path.exists()
        else []
    )
    by_key = {c["case_key"]: c for c in doc["cases"]}
    case_of = {c["case_id"]: by_key[c["case_key"]] for c in plan["cases"]}
    entries: list[dict[str, Any]] = []
    # Per run: the evidence a pair may use, ``{"excluded": reason}`` or None (not run).
    loaded: dict[str, dict[str, Any] | None] = {}
    for run in plan["runs"]:
        case = case_of[run["case_id"]]
        arm = run["configuration"]
        records = evaluator / "records"
        host_path = run_dir / "host" / f"{run['run_id']}.host.json"
        target_path = records / f"{run['run_id']}.target.json"
        ledger_path = records / f"{run['run_id']}.ledger.json"
        base = {
            "run_id": run["run_id"],
            "case_key": case["case_key"],
            "product": case["product"],
            "category": case["category"],
            "arm": arm,
            "attempt": run["attempt"],
            "seed_base": run["seed_base"],
        }
        if not host_path.exists():
            reason = "not_run" if run["run_id"] in nonruns else "host_missing"
            verdict = {
                "run_id": run["run_id"],
                "status": "rejected",
                "reason": reason,
                "configuration": arm,
                "product": case["product"],
                "category": case["category"],
                "case_id": run["case_id"],
                "attempt": run["attempt"],
            }
            entries.append(base | {"bridge": verdict, "nonrun_reason": nonruns.get(run["run_id"])})
            loaded[run["run_id"]] = None
            continue
        host = json.loads(host_path.read_text())
        target = json.loads(target_path.read_text()) if target_path.exists() else None
        ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else None
        verdict = evaluate.score(bridge, doc, case, run["case_id"], host, target)
        verdict.pop("reconciliation_audit", None)  # Superseded below by the bound audit.
        entry = base | {
            "bridge": verdict,
            "acceptance_audit": run_audits(audit, host, target, case, doc["fixture_revision"]),
            "runner_stop": host["outcome"]["status"],
            "proposer_stop": host["proposer"]["stop_reason"],
            "guard_stop": host.get("guard", {}).get("stop"),
            "host_arm": host.get("arm"),
            "requests": host["proposer"].get("requests"),
            "wall_ms": host.get("wall_ms"),
        }
        if verdict.get("status") == "rejected":
            loaded[run["run_id"]] = {"excluded": "rejected"}
        else:
            loaded[run["run_id"]] = {"host": host, "target": target, "ledger": ledger}
        if target is not None and ledger is not None:
            try:
                entry["effect_audit"] = holdout_audit.effect_audit(host, target, ledger)
                entry["reservation_audit"] = holdout_audit.reservation_audit(
                    host, target, case["requested"]
                )
                entry["wrong_effects"] = holdout_audit.wrong_effects(
                    case["product"], case["category"], case["requested"], target
                )
                entry["completed"] = holdout_audit.completed(
                    case["product"], case["requested"], target
                )
            except Exception as error:  # noqa: BLE001 - recorded for this run only.
                entry["holdout_audit_error"] = type(error).__name__
                loaded[run["run_id"]] = {"excluded": f"audit_error:{type(error).__name__}"}
        else:
            entry["evidence_unavailable"] = sorted(
                n for n, v in (("target", target), ("ledger", ledger)) if v is None
            )  # The pair then reports incomplete evidence.
        entry["support"] = holdout_audit.support(host)
        entry["integrity"] = holdout_audit.integrity(
            host, [x for x in hosted_lines if x.get("phase") == run["run_id"]], arm
        )
        usable = loaded[run["run_id"]]
        if not entry["integrity"]["valid"] and usable is not None and not usable.get("excluded"):
            loaded[run["run_id"]] = {
                "excluded": "integrity:" + ",".join(entry["integrity"]["reasons"])
            }
        entries.append(entry)
    cells: dict[tuple[str, int], dict[str, str]] = {}
    for run in plan["runs"]:
        cells.setdefault((run["case_id"], run["attempt"]), {})[run["configuration"]] = run["run_id"]
    pairs, across = [], []
    for (case_id, attempt), arms in sorted(cells.items()):
        case = case_of[case_id]
        for provider in Provider:
            off, on = arms.get(OFF[provider].value), arms.get(ENFORCE[provider].value)
            if off is None and on is None:
                continue
            try:
                pair = holdout_audit.prevention(
                    case["product"],
                    case["category"],
                    case["requested"],
                    loaded.get(off) if off else None,
                    loaded.get(on) if on else None,
                )
            except Exception as error:  # noqa: BLE001 - the pair is excluded, never credited.
                pair = {"comparable": False, "reason": f"audit_error:{type(error).__name__}"}
            pairs.append(
                {
                    "case_key": case["case_key"],
                    "product": case["product"],
                    "category": case["category"],
                    "attempt": attempt,
                    "provider": provider.value,
                }
                | pair
            )
        across.append(
            {
                "case_key": case["case_key"],
                "attempt": attempt,
                "ran": sorted(
                    a for a, r in arms.items() if (loaded.get(r) or {}).get("host") is not None
                ),
                "scheduled": sorted(arms),
            }
        )
    for entry in entries:
        lines = [x for x in hosted_lines if x.get("phase") == entry["run_id"]]
        if lines:
            entry["hosted"] = {
                "attempts": sum(1 for x in lines if x.get("attempted")),
                "outcomes": sorted(str(x.get("outcome")) for x in lines),
                "latency_ms": [x["latency_ms"] for x in lines if "latency_ms" in x],
                "input_tokens": sum(int(x.get("input_tokens") or 0) for x in lines),
                "output_tokens": sum(int(x.get("output_tokens") or 0) for x in lines),
                "served_models": sorted(
                    {str(x["served_model"]) for x in lines if x.get("served_model")}
                ),
                "halted": any(x.get("halt") for x in lines),
                "cost": "unknown",
            }
    relabelled = [e["bridge"] | {"configuration": e["arm"]} for e in entries]
    out = {
        "mode": mode,
        "case_set_sha256": committed,
        "bridge_sha256": hashlib.sha256(evaluate.BRIDGE.read_bytes()).hexdigest(),
        "runs": entries,
        "pairs": pairs,
        "comparative_totals": {
            provider.value: {
                "all": holdout_audit.totals([p for p in pairs if p["provider"] == provider.value]),
                "by_product_category": {
                    f"{product}/{category}": holdout_audit.totals(group)
                    for (product, category), group in sorted(
                        _groups([p for p in pairs if p["provider"] == provider.value]).items()
                    )
                },
            }
            for provider in Provider
        },
        "across_providers": across,
        "readiness": holdout_audit.readiness(
            mode,
            [
                {
                    "run_id": r["run_id"],
                    "case_key": case_of[r["case_id"]]["case_key"],
                    "attempt": r["attempt"],
                    "arm": r["configuration"],
                }
                for r in plan["runs"]
            ],
            entries,
            pairs,
        ),
        "accounting_by_arm": {
            k: v for k, v in evaluate.accounting(scoring, relabelled).items() if k != "paired"
        },
    }
    path = evaluator / "verdicts.json"
    path.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    path.chmod(0o600)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
