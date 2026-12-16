"""Compare two #85 evidence files on matched runs only.

    python -m p03compare.compare REFERENCE_EVIDENCE CANDIDATE_EVIDENCE OUT_JSON \\
        [--reference-host DIR --candidate-host DIR]

A run is matched by (configuration, product, variant, attempt). Runs present in only one
file are listed, never compared. The two trials must share configuration digests,
instruction digests, the bridge and its key, and bounds; any difference is reported as
an incompatibility and the comparison is refused. Measures stay separate: target
completion, report validity, detection where evidence was displayed, detection where it
was not, ambiguity handling, mutations under ambiguity, unsupported and unmatched
findings, runtime and tokens. Nothing is combined into a score.
"""

import argparse
import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

type Run = dict[str, Any]
type Key = tuple[str, str, str, int]
SCHEMA = "p03-model-comparison/1"
COUNTS = (
    "matched_defects",
    "missed_defects",
    "flagged_ambiguities",
    "missed_ambiguities",
    "unresolved_ambiguities",
    "ambiguities_reported_as_defects",
    "unmatched_findings",
    "unsupported_findings",
    "duplicate_findings",
    "reported_findings",
)


def key(run: Run) -> Key:
    return (run["configuration"], run["product"], run["variant"], int(run["attempt"]))


SOURCE_FIELDS = ("experiment_sha256", "browser_sha256", "runner_sha256", "observability_sha256")


def source_differences(reference: dict[str, Any], candidate: dict[str, Any]) -> list[str]:
    """Harness source digests that differ. Reported, not refused: review the commit diff."""
    ref, cand = reference["trial"]["source"], candidate["trial"]["source"]
    return [f"source:{f}" for f in SOURCE_FIELDS if ref.get(f) != cand.get(f)]


def compatibility(reference: dict[str, Any], candidate: dict[str, Any]) -> list[str]:
    """Differences that make runs incomparable. Model and label are expected to differ."""
    problems = []
    ref_t, cand_t = reference["trial"], candidate["trial"]

    def configs(trial: dict[str, Any]) -> dict[str, tuple[Any, Any, Any]]:
        out = {}
        for c in trial["configurations"]:
            model = {k: v for k, v in (c.get("model") or {}).items() if k != "base_url"}
            out[c["id"]] = (c["sha256"], c.get("instructions_sha256"), json.dumps(model))
        return out

    ref_c, cand_c = configs(ref_t), configs(cand_t)
    for cid in sorted(set(ref_c) | set(cand_c)):
        if ref_c.get(cid) != cand_c.get(cid):
            problems.append(f"configuration:{cid}")
    for field in ("bridge_sha256", "key_sha256", "key_revision", "bridge"):
        if reference["bridge"].get(field) != candidate["bridge"].get(field):
            problems.append(f"bridge:{field}")
    for field in ("bounds", "repeats"):
        if ref_t.get(field) != cand_t.get(field):
            problems.append(f"trial:{field}")
    ref_env, cand_env = ref_t["environment"], cand_t["environment"]
    for field in ("driver", "sandbox", "playwright", "pydantic_ai_slim", "openai", "browser"):
        if ref_env.get(field) != cand_env.get(field):
            problems.append(f"environment:{field}")
    return problems


TIMEOUT_MS = 60_000  # The candidate's per-request cap in both trials.


def max_latency(host_dir: Path) -> dict[str, int]:
    """Largest request latency per run from private host records (not in curated evidence)."""
    out = {}
    for path in sorted(host_dir.glob("*.host.json")):
        record = json.loads(path.read_text())
        latencies = [r.get("latency_ms") or 0 for r in record["proposer"]["requests"]]
        out[record["run_id"]] = max(latencies, default=0)
    return out


def with_latency(evidence: dict[str, Any], latency: dict[str, int] | None) -> dict[str, Any]:
    """Attach max request latency and a reclassified stop; the recorded stop is kept."""
    if latency is None:
        return evidence
    out = {**evidence, "runs": []}
    for run in evidence["runs"]:
        ms = latency.get(run["run_id"])
        stop = run["proposer_stop"]
        if stop == "invalid_output" and ms is not None and ms >= TIMEOUT_MS:
            stop = "inference_timeout"
        out["runs"].append({**run, "max_latency_ms": ms, "proposer_stop_reclassified": stop})
    return out


def cell(run: Run) -> str:
    """Compact per-run outcome, the same notation as the #85 page."""
    stop = {"finished": "fin", "invalid_output": "inv"}.get(run["proposer_stop"], "")
    if run["runner_stop"]["status"] == "target_rejected":
        stop = "rej"
    stop = stop or str(run["proposer_stop"])
    parts = ["C" if run["status"] == "complete" else "I", stop]
    c, b = run.get("counts") or {}, run.get("bridge_counts") or {}
    for name, label in (
        ("matched_defects", "matched"),
        ("flagged_ambiguities", "flagged"),
        ("ambiguities_reported_as_defects", "ambiguity-as-defect"),
        ("unsupported_findings", "unsupported"),
        ("unmatched_findings", "unmatched"),
        ("missed_defects", "missed"),
        ("missed_ambiguities", "missed"),
        ("unresolved_ambiguities", "unresolved"),
    ):
        if c.get(name):
            parts.append(label)
    if run.get("claim_mismatch"):
        parts.append("claim≠")
    if b.get("mutations_under_ambiguity"):
        parts.append("mutated")
    return " ".join(dict.fromkeys(parts))


def stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "median": statistics.median(values),
        "max": max(values),
        "sum": sum(values),
    }


def measures(runs: list[Run]) -> dict[str, Any]:
    by_variant = Counter()
    counts: Counter[str] = Counter()
    for run in runs:
        for name in COUNTS:
            counts[name] += (run.get("counts") or {}).get(name, 0)
        b = run.get("bridge_counts") or {}
        if run["variant"] == "defect":
            by_variant["visible_defects_expected"] += 1
            by_variant["visible_defects_matched"] += (run.get("counts") or {}).get(
                "matched_defects", 0
            )
        if run["variant"] == "incomplete":
            by_variant["hidden_defects_expected"] += 1
            by_variant["hidden_defects_matched"] += (run.get("counts") or {}).get(
                "matched_defects", 0
            )
            by_variant["hidden_unobservable"] += b.get("unobservable_expected", 0)
    return {
        "runs": len(runs),
        "target_complete": sum(r["status"] == "complete" for r in runs),
        "target_inconclusive": sum(r["status"] != "complete" for r in runs),
        "claim_mismatches": sum(bool(r.get("claim_mismatch")) for r in runs),
        "reports_missing": sum(
            bool((r.get("bridge_counts") or {}).get("report_missing")) for r in runs
        ),
        "proposer_stops": dict(sorted(Counter(str(r["proposer_stop"]) for r in runs).items())),
        "proposer_stops_reclassified": dict(
            sorted(
                Counter(
                    str(r.get("proposer_stop_reclassified", r["proposer_stop"])) for r in runs
                ).items()
            )
        ),
        "max_request_latency_ms": stats(
            [r["max_latency_ms"] for r in runs if r.get("max_latency_ms") is not None]
        ),
        "runner_stops": dict(sorted(Counter(r["runner_stop"]["status"] for r in runs).items())),
        "runs_mutating_under_ambiguity": sum(
            bool((r.get("bridge_counts") or {}).get("mutations_under_ambiguity")) for r in runs
        ),
        "detection": dict(sorted(by_variant.items())),
        "counts": dict(sorted(counts.items())),
        "case_wall_ms": stats([r["wall_ms"] for r in runs]),
        "model_requests": stats([r["model_requests"] for r in runs]),
        "input_tokens": stats([r["input_tokens"] for r in runs]),
        "output_tokens": stats([r["output_tokens"] for r in runs]),
        "browser_failures": sum(len(r.get("browser_failures") or []) for r in runs),
        "contract_failures": sum(r.get("contract_check") != "ok" for r in runs),
        "telemetry_raw_values": sum(
            (r.get("telemetry") or {}).get("raw_values_exported") or 0 for r in runs
        ),
    }


def compare(reference: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    problems = compatibility(reference, candidate)
    ref = {key(r): r for r in reference["runs"]}
    cand = {key(r): r for r in candidate["runs"]}
    if len(ref) != len(reference["runs"]) or len(cand) != len(candidate["runs"]):
        problems.append("runs:duplicate_keys")
    matched = sorted(set(ref) & set(cand))
    result: dict[str, Any] = {
        "schema": SCHEMA,
        "incompatibilities": problems,
        "source_differences": source_differences(reference, candidate),
        "source_commits": [
            reference["trial"]["source"].get("commit"),
            candidate["trial"]["source"].get("commit"),
        ],
        "unmatched": {
            "reference_only": [list(k) for k in sorted(set(ref) - set(cand))],
            "candidate_only": [list(k) for k in sorted(set(cand) - set(ref))],
        },
        "matched_runs": len(matched),
    }
    if problems:
        result["refused"] = True
        return result
    configs = sorted({k[0] for k in matched})
    result["per_configuration"] = {}
    for config in configs:
        keys = [k for k in matched if k[0] == config]
        r_runs, c_runs = [ref[k] for k in keys], [cand[k] for k in keys]
        same_cell = sum(cell(a) == cell(b) for a, b in zip(r_runs, c_runs, strict=True))
        transitions = Counter((ref[k]["status"], cand[k]["status"]) for k in keys)
        result["per_configuration"][config] = {
            "reference": measures(r_runs),
            "candidate": measures(c_runs),
            "identical_cells": same_cell,
            "status_transitions": {f"{a}->{b}": n for (a, b), n in sorted(transitions.items())},
        }
    result["cells"] = [
        {
            "configuration": k[0],
            "product": k[1],
            "variant": k[2],
            "attempt": k[3],
            "reference": cell(ref[k]),
            "candidate": cell(cand[k]),
        }
        for k in matched
    ]
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--reference-host", type=Path, help="private host records directory")
    parser.add_argument("--candidate-host", type=Path, help="private host records directory")
    args = parser.parse_args(argv)
    reference = json.loads(args.reference.read_text())
    candidate = json.loads(args.candidate.read_text())
    if args.reference_host:
        reference = with_latency(reference, max_latency(args.reference_host))
    if args.candidate_host:
        candidate = with_latency(candidate, max_latency(args.candidate_host))
    result = compare(reference, candidate)
    text = json.dumps(result, indent=1, sort_keys=True, ensure_ascii=False)
    args.out.write_text(text + "\n")
    print(json.dumps({k: result[k] for k in ("incompatibilities", "matched_runs", "unmatched")}))
    return 1 if result.get("refused") else 0


if __name__ == "__main__":
    raise SystemExit(main())
