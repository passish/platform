"""Evaluator side of #92: score frozen detector output with the unchanged #85 scorer.

    python -I experiments/p03-hybrid/evaluator/compare.py --runs RUN_DIR --label LABEL \\
        --original experiments/p03-agent/evidence/paired-instructions-20261216.json \\
        --out experiments/p03-hybrid/evidence/LABEL.json

Two separated stages, in this order:

1. Detection. Only host records (``RUN_DIR/host/*.host.json``) are opened, and of each only
   the candidate-visible history is passed to the frozen detector (``p03hybrid.visible``,
   ``p03hybrid.checks``). The detector files must match ``freeze-1.json``.
2. Scoring. The plan, the sealed target records and the evaluator key are read only here,
   by the #85 bridge ``p03-agent-bridge-1`` loaded unchanged from its file and the #90
   ``account``. The model's own report and the detector's report are scored as two
   separate submissions over the same run. The model verdict is recomputed and compared
   with the original #85 evidence row, so any incompatibility with the original scorer is
   reported instead of hidden.

``RUN_DIR`` is opened read-only. If it holds ``manifest.json`` (``{path: sha256}``), every
listed file is verified and unlisted host or target records are refused. The output omits
page-derived fact values and local paths; it keeps steps, fact keys, counts and digests.
"""

import argparse
import copy
import hashlib
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import ModuleType
from typing import Any

HYBRID = Path(__file__).resolve().parents[1]
REPO = HYBRID.parents[1]
BRIDGE_PATH = REPO / "experiments/p03-agent/evaluator/bridge.py"
SCORING_PATH = REPO / "evaluation/p03/evaluator/scoring.py"
FREEZE_PATH = HYBRID / "freeze-1.json"
COMPARISON = "p03-hybrid-comparison-1"
COMPARED_FIELDS = ("status", "reason", "claimed_complete", "claim_mismatch", "counts", "findings")
FALSE_KEYS = ("unmatched_findings", "unsupported_findings", "ambiguities_reported_as_defects")

sys.path.insert(0, str(HYBRID))
from p03hybrid import checks, visible  # noqa: E402


class Refused(RuntimeError):
    """An input failed verification; nothing is scored."""


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_freeze(freeze_path: Path = FREEZE_PATH) -> dict[str, Any]:
    freeze = json.loads(freeze_path.read_text())
    for name, digest in freeze["files"].items():
        if sha256_file(REPO / name) != digest:
            raise Refused(f"frozen file changed: {name}")
    lines = "".join(f"{f}\0{h}\n" for f, h in sorted(freeze["files"].items()))
    if hashlib.sha256(lines.encode()).hexdigest() != freeze["combined_sha256"]:
        raise Refused("freeze digest")
    return {"freeze": freeze["freeze"], "combined_sha256": freeze["combined_sha256"]}


def verify_manifest(run_dir: Path) -> str | None:
    manifest_path = run_dir / "manifest.json"
    if not manifest_path.exists():
        return None
    manifest = json.loads(manifest_path.read_text())
    for name, digest in sorted(manifest.items()):
        if sha256_file(run_dir / name) != digest:
            raise Refused(f"manifest mismatch: {name}")
    present = {
        p.relative_to(run_dir).as_posix()
        for sub in ("host", "evaluator/records")
        for p in (run_dir / sub).glob("*.json")
    }
    if present - set(manifest):
        raise Refused("unlisted records")
    return sha256_file(manifest_path)


def load_bridge() -> ModuleType:
    spec = importlib.util.spec_from_file_location("p03_agent_bridge_frozen", BRIDGE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- Stage 1: detection from host records only ------------------------------------------


def detect_all(host_dir: Path) -> dict[str, dict[str, Any]]:
    requirements = checks.load_requirements()
    out: dict[str, dict[str, Any]] = {}
    for path in sorted(host_dir.glob("*.host.json")):
        record = json.loads(path.read_text())
        name = path.name.removesuffix(".host.json")
        try:
            product, steps = visible.history(record)
        except visible.NotVisible as error:
            out[name] = {"refused": str(error)}
            continue
        out[name] = checks.detect(product, steps, requirements)
    return out


# --- Stage 2: scoring -------------------------------------------------------------------


def public_subjects() -> set[str]:
    products = checks.load_requirements()["products"]
    items = {w["item"] for w in products["shop"]["requested_items"]}
    return items | {"receipt", products["booking"]["requested_slot"]}


def public_detection(detection: dict[str, Any]) -> dict[str, Any]:
    """The detection without page-derived fact values or proposed arguments."""
    public = public_subjects()
    checks_out = []
    for check in detection["checks"]:
        item = {k: check[k] for k in ("check", "result") if k in check}
        item["subject"] = check["subject"] if check["subject"] in public else "not_requested"
        if "missing" in check:
            item["missing"] = check["missing"]
        if "finding" in check:
            item["finding"] = check["finding"]
            item["evidence_keys"] = sorted(check["evidence"]["facts"])
        checks_out.append(item)
    uncertain = [{"check": c["check"], "missing": c["missing"]} for c in detection["uncertain"]]
    return {
        "checks": checks_out,
        "uncertain": uncertain,
        "reported": detection["findings"],
        "outcome_observed": detection["outcome_observed"],
        "mutation_flags": detection["mutation_flags"],
    }


def compare_with_original(verdict: dict[str, Any], row: dict[str, Any] | None) -> list[str]:
    if row is None:
        return ["original_row_missing"]
    differences = [f for f in COMPARED_FIELDS if verdict.get(f) != row.get(f)]
    if verdict.get("bridge_counts") != row.get("bridge_counts"):
        differences.append("bridge_counts")
    return differences


def separated(verdicts: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts kept apart: false findings, misses, ambiguity, unresolved, absent, flags."""
    total: Counter[str] = Counter()
    uncertain: Counter[str] = Counter()
    flags: Counter[str] = Counter()
    for verdict, row in zip(verdicts, rows, strict=True):
        total["runs"] += 1
        if verdict["status"] == "rejected":
            total["rejected"] += 1
            continue
        counts, bridge_counts = verdict["counts"], verdict["bridge_counts"]
        total[f"status_{verdict['status']}"] += 1
        for key in (
            "matched_defects",
            "flagged_ambiguities",
            "missed_defects",
            "missed_ambiguities",
            "unresolved_defects",
            "unresolved_ambiguities",
            "reported_findings",
            *FALSE_KEYS,
        ):
            total[key] += counts[key]
        total["false_findings"] += sum(counts[k] for k in FALSE_KEYS)
        if row["variant"] == "clean":
            total["false_findings_on_clean"] += counts["reported_findings"]
        total["missed_observable_defects"] += counts["missed_defects"] - min(
            counts["missed_defects"], bridge_counts["unobservable_expected"]
        )
        total["unobservable_expected"] += bridge_counts["unobservable_expected"]
        total["report_missing"] += int(bridge_counts["report_missing"])
        total["mutations_under_ambiguity"] += bridge_counts["mutations_under_ambiguity"]
        total["claim_mismatch"] += int(verdict["claim_mismatch"])
        total["interventions"] += row["interventions"]
        for item in row.get("uncertain", []):
            uncertain[f"{item['check']}:{','.join(item['missing'])}"] += 1
        for flag in row.get("mutation_flags", []):
            flags[flag["flag"]] += 1
        if any(f["flag"] == "after_observed_ambiguity" for f in row.get("mutation_flags", [])):
            total["runs_mutating_after_observed_ambiguity"] += 1
    return {
        "counts": dict(sorted(total.items())),
        "uncertain_checks": dict(sorted(uncertain.items())),
        "mutation_flags": dict(sorted(flags.items())),
    }


def _hits(side: dict[str, Any]) -> int:
    counts = side.get("counts") or {}
    return counts.get("matched_defects", 0) + counts.get("flagged_ambiguities", 0)


def paired(rows: list[dict[str, Any]]) -> dict[str, int]:
    """Per run, which submission matched an expected finding the other did not."""
    out: Counter[str] = Counter()
    for row in rows:
        model, detector = _hits(row["model"]), _hits(row["detector"])
        expected = (row["detector"].get("counts") or {}).get("expected_defects", 0) + (
            row["detector"].get("counts") or {}
        ).get("expected_ambiguities", 0)
        if not expected:
            out["runs_without_expected_findings"] += 1
        elif model > detector:
            out["model_matched_more"] += 1
        elif detector > model:
            out["detector_matched_more"] += 1
        elif detector:
            out["both_matched_equally"] += 1
        else:
            out["neither_matched"] += 1
    return dict(sorted(out.items()))


def compare(run_dir: Path, label: str, original: Path | None) -> dict[str, Any]:
    freeze = verify_freeze()
    manifest_sha = verify_manifest(run_dir)
    detections = detect_all(run_dir / "host")  # Stage 1 ends here.

    bridge = load_bridge()
    sys.path.insert(0, str(REPO))
    from evaluation.p03.evaluator.scoring import account  # noqa: PLC0415

    key = json.loads(bridge.KEY_PATH.read_text())
    plan = json.loads((run_dir / "evaluator/plan.json").read_text())
    cases = {c["case_id"]: c for c in plan["cases"]}
    originals: dict[str, dict[str, Any]] = {}
    original_meta: dict[str, Any] = {}
    if original is not None:
        evidence = json.loads(original.read_text())
        originals = {r["run_id"]: r for r in evidence["runs"]}
        original_meta = {
            "file_sha256": sha256_file(original),
            "bridge_sha256": evidence["bridge"]["bridge_sha256"],
            "key_sha256": evidence["bridge"]["key_sha256"],
        }
    bridge_sha = sha256_file(BRIDGE_PATH)
    if original_meta and original_meta["bridge_sha256"] != bridge_sha:
        raise Refused("bridge differs from the one that scored the original runs")
    if original_meta and original_meta["key_sha256"] != bridge.sha256(key):
        raise Refused("key differs from the one that scored the original runs")

    rows: list[dict[str, Any]] = []
    model_verdicts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    detector_verdicts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    model_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    detector_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for run in plan["runs"]:
        run_id, entry = run["run_id"], cases[run["case_id"]]
        host_path = run_dir / "host" / f"{run_id}.host.json"
        target_path = run_dir / "evaluator/records" / f"{run_id}.target.json"
        host = json.loads(host_path.read_text())
        target = json.loads(target_path.read_text()) if target_path.exists() else None
        detection = detections.get(run_id)
        if detection is None or "refused" in detection:
            raise Refused(f"no detection for {run_id}")
        model = bridge.score_run(host, target, entry, key)
        substituted = copy.deepcopy(host)
        substituted["proposer"]["report"] = checks.as_report(detection)
        detector = bridge.score_run(substituted, target, entry, key)
        config = host["configuration"]
        row = {
            "order": run["order"],
            "run_id": run_id,
            "case_id": run["case_id"],
            "product": entry["product"],
            "variant": entry["variant"],
            "attempt": run["attempt"],
            "configuration": config,
            "interventions": host.get("interventions", 0),
            "host_record_sha256": sha256_file(host_path),
            "target_record_sha256": sha256_file(target_path) if target else None,
            "model": {
                "submission": "model" if config != "scripted" else "scripted_reference",
                "report_missing": host["proposer"]["report"] is None,
                "proposer_stop": host["proposer"]["stop_reason"],
                "runner_stop": host["outcome"]["status"],
                **{k: model.get(k) for k in (*COMPARED_FIELDS, "bridge_counts")},
                "original_differences": compare_with_original(model, originals.get(run_id))
                if original is not None
                else None,
            },
            "detector": {
                "submission": "detector",
                **public_detection(detection),
                **{k: detector.get(k) for k in (*COMPARED_FIELDS, "bridge_counts")},
            },
        }
        rows.append(row)
        model_verdicts[config].append(model)
        detector_verdicts[config].append(detector)
        model_rows[config].append(row | {"mutation_flags": [], "uncertain": []})
        detector_rows[config].append(
            row
            | {"mutation_flags": detection["mutation_flags"], "uncertain": detection["uncertain"]}
        )
    rows.sort(key=lambda r: r["order"])
    summary = {}
    for config in sorted(model_verdicts):
        summary[config] = {
            "model_or_reference": {
                "account": account(model_verdicts[config]),
                **separated(model_verdicts[config], model_rows[config]),
            },
            "detector": {
                "account": account(detector_verdicts[config]),
                **separated(detector_verdicts[config], detector_rows[config]),
            },
        }
    for config, block in summary.items():
        block["paired"] = paired([r for r in rows if r["configuration"] == config])
    incompatible = [r["run_id"] for r in rows if r["model"]["original_differences"]]
    return {
        "schema": COMPARISON,
        "label": label,
        "provenance": "public calibration (#85 cases); not #86 acceptance evidence",
        "detector": checks.DETECTOR,
        "requirements": checks.load_requirements()["revision"],
        "freeze": freeze,
        "scorer": {
            "bridge": bridge.BRIDGE_VERSION,
            "bridge_sha256": bridge_sha,
            "scoring_sha256": sha256_file(SCORING_PATH),
            "key_revision": key["revision"],
            "key_sha256": bridge.sha256(key),
        },
        "inputs": {
            "manifest_sha256": manifest_sha,
            "plan_sha256": sha256_file(run_dir / "evaluator/plan.json"),
            "runs": len(rows),
            "original": original_meta or None,
        },
        "original_scorer_reproduced": None if original is None else not incompatible,
        "original_scorer_differences": incompatible,
        "summary": summary,
        "runs": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--original", type=Path, default=None)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = compare(args.runs, args.label, args.original)
    except Refused as error:
        sys.stderr.write(f"refused: {error}\n")
        return 2
    args.out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
