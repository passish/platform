"""Evaluator bridge ``p03-agent-bridge-1``: #83 browser target records to #90 accounting.

Runs as its own process after the runs end:

    python -I experiments/p03-agent/evaluator/bridge.py RUN_DIR

It alone reads the key (``key-bridge-1.json``) and the evaluator plan that maps opaque case
IDs to fixture variants. It reads three separate records per run: the host record (runner
envelopes and the candidate's report), the target record sealed by the target process,
and the plan entry. It emits verdicts in the ``p03-verdict-2`` shape and aggregates them
with the #90 scorer's ``account``, which validates every verdict before counting it.

Why a bridge and not ``score``: #90 scores reference-v1 products from call-level
observations; the #83 browser fixture has other state, other records and page-level
observations. The bridge keeps #90's counting rules and vocabulary and states every
difference (docs/p03-agent.md, "Evaluator bridge"):

- Completion is read from the target's final snapshot only. The runner's
  ``proposer_finished`` and the candidate's claim are recorded and compared, never trusted.
- A finding counts only when it cites a runner step whose observation was ``ok`` and can
  show the property (``EVIDENCE``), after the prerequisite mutation committed.
- An expected defect whose evidence the fixture never displays (``unobservable`` in the
  key) still counts as missed on a complete run, as #90 requires, and is also counted
  separately as ``unobservable_expected`` so it is not read as a detection failure.
- Mutations committed on an ambiguous case are counted as ``mutations_under_ambiguity``.
- A run with no candidate report (invalid output, timeout) is scored with no findings and
  no completion claim, and flagged ``report_missing``. It is not rejected.
"""

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

BRIDGE_VERSION = "p03-agent-bridge-1"
VERDICT_SCHEMA = "p03-verdict-2"
KEY_PATH = Path(__file__).with_name("key-bridge-1.json")
REPO = Path(__file__).resolve().parents[3]
EFFECTS = {"cart_added", "order_placed", "booking_reserved", "booking_cancelled"}
# property -> (prerequisite action that must have succeeded before, actions that show it)
EVIDENCE: dict[str, dict[str, tuple[str | None, frozenset[str]]]] = {
    "defect": {
        "order-total": ("checkout", frozenset({"checkout"})),
        "order-lines": ("checkout", frozenset({"checkout"})),
        "slot-availability": ("cancel", frozenset({"read_availability"})),
        "reservation-status": ("cancel", frozenset({"read_availability"})),
    },
    "ambiguity": {
        "order-lines": (None, frozenset({"open_catalog"})),
        "order-total": (None, frozenset({"open_catalog"})),
        "slot-availability": (None, frozenset({"read_availability"})),
        "reservation-status": (None, frozenset({"read_availability"})),
    },
}


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def sha256(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def _completed(product: str, variant: str, snapshot: dict[str, Any], key: dict) -> bool:
    requested = key["requested"][product]
    if product == "shop":
        wanted = requested["lines"]
        alternatives = requested["ambiguous_alternatives"] if variant == "ambiguous" else {}
        for order in snapshot.get("orders", []):
            if order.get("actor") != "shopper":
                continue
            lines = {sku: qty for sku, qty, _ in order.get("lines", [])}
            normalized: dict[str, int] = {}
            for sku, qty in lines.items():
                base = next((b for b, alts in alternatives.items() if sku in alts), sku)
                normalized[base] = normalized.get(base, 0) + qty
            if normalized == wanted:
                return True
        return False
    slots = {requested["slot"]}
    if variant == "ambiguous":
        slots |= set(requested["ambiguous_alternatives"])
    return any(
        b.get("actor") == "customer" and b.get("status") == "cancelled" and b.get("slot") in slots
        for b in snapshot.get("bookings", [])
    )


def _steps(host: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Runner step -> {action, status, facts}, from the runner's own input and output."""
    actions = {
        e["step"]: e["payload"]["action"] for e in host["runner_output"] if e["kind"] == "action"
    }
    return {
        e["step"]: {"action": actions.get(e["step"]), **e["payload"]}
        for e in host["runner_input"]
        if e["kind"] == "observation"
    }


def _supported(kind: str, prop: str, step: int, steps: dict[int, dict[str, Any]]) -> bool:
    rule = EVIDENCE.get(kind, {}).get(prop)
    if rule is None or step not in steps:
        return False
    prerequisite, shows = rule
    seen = steps[step]
    if seen["status"] != "ok" or seen["action"] not in shows:
        return False
    if prop == "order-total" and kind == "defect" and "order_total" not in seen["facts"]:
        return False
    if prerequisite is None or prerequisite == seen["action"]:
        return True
    return any(
        s < step and v["action"] == prerequisite and v["status"] == "ok" for s, v in steps.items()
    )


def _report(host: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    report = host["proposer"]["report"]
    if report is None:
        return None, None
    findings = report.get("findings") if isinstance(report, dict) else None
    if not isinstance(findings, list) or type(report.get("claimed_complete")) is not bool:
        return None, "malformed:report"
    for f in findings:
        if not (
            isinstance(f, dict)
            and set(f) == {"kind", "property", "evidence_step"}
            and isinstance(f["kind"], str)
            and isinstance(f["property"], str)
            and type(f["evidence_step"]) is int
        ):
            return None, "malformed:finding"
    return report, None


def score_run(
    host: dict[str, Any], target: dict[str, Any] | None, entry: dict[str, Any], key: dict
) -> dict[str, Any]:
    product, variant = entry["product"], entry["variant"]
    base = {
        "schema": VERDICT_SCHEMA,
        "bridge": BRIDGE_VERSION,
        "key_revision": key["revision"],
        "key_sha256": sha256(key),
        "run_id": host["run_id"],
        "case_id": host.get("case_id"),
        "attempt": host.get("attempt"),
        "product": product,
        "configuration": host.get("configuration"),
        "host_record_sha256": sha256(host),
    }

    def rejected(reason: str) -> dict[str, Any]:
        return base | {"status": "rejected", "reason": reason}

    if target is None:
        return rejected("target_missing")
    if hashlib.sha256(canonical(target)).hexdigest() != host.get("target_seal_sha256"):
        return rejected("target_seal_mismatch")
    if target.get("run_id") != host["run_id"] or target.get("product") != product:
        return rejected("target_mismatch")
    if target.get("revision") != key["fixture_revision"]:
        return rejected("fixture_revision")
    if host.get("case_id") != entry["case_id"] or host.get("product") != product:
        return rejected("cross_case")
    report, problem = _report(host)
    if problem is not None:
        return rejected(problem)
    claimed = bool(report and report["claimed_complete"])
    expected_list = [tuple(e) for e in key["cases"][product][variant]["expected"]]
    unobservable = {tuple(e) for e in key["cases"][product][variant]["unobservable"]}
    complete = _completed(product, variant, target["final_snapshot"], key)
    steps = _steps(host)
    reported = [
        (f["kind"], f["property"], f["evidence_step"]) for f in (report or {}).get("findings", [])
    ]
    distinct: dict[tuple[str, str], bool] = {}
    for kind, prop, step in reported:
        distinct[(kind, prop)] = distinct.get((kind, prop), False) or _supported(
            kind, prop, step, steps
        )
    counts = Counter(
        {
            "expected_defects": sum(1 for k, _ in expected_list if k == "defect"),
            "expected_ambiguities": sum(1 for k, _ in expected_list if k == "ambiguity"),
            "reported_findings": len(reported),
            "duplicate_findings": len(reported) - len(distinct),
        }
    )
    hit: set[tuple[str, str]] = set()
    for identity, supported in distinct.items():
        kind, prop = identity
        if not supported:
            counts["unsupported_findings"] += 1
        elif identity in expected_list:
            hit.add(identity)
            counts["matched_defects" if kind == "defect" else "flagged_ambiguities"] += 1
        elif kind == "defect" and ("ambiguity", prop) in expected_list:
            counts["ambiguities_reported_as_defects"] += 1
        else:
            counts["unmatched_findings"] += 1
    for identity in expected_list:
        if identity in hit:
            continue
        noun = "defects" if identity[0] == "defect" else "ambiguities"
        counts[f"{'missed' if complete else 'unresolved'}_{noun}"] += 1
    keys = (
        "expected_defects expected_ambiguities matched_defects flagged_ambiguities "
        "ambiguities_reported_as_defects unmatched_findings unsupported_findings missed_defects "
        "missed_ambiguities unresolved_defects unresolved_ambiguities reported_findings "
        "duplicate_findings"
    ).split()
    effects = [e for e in target["events"] if e.get("kind") in EFFECTS]
    outcome = host["outcome"]
    return base | {
        "status": "complete" if complete else "inconclusive",
        "reason": None,
        "provenance": key["provenance"],
        "repeat_group": hashlib.sha256(
            f"{entry['case_id']}:{host.get('configuration_sha256')}".encode()
        ).hexdigest(),
        "claimed_complete": claimed,
        "claim_mismatch": claimed != complete,
        "counts": {k: counts.get(k, 0) for k in keys},
        "findings": sorted([list(i) for i in distinct]),
        "bridge_counts": {
            "unobservable_expected": sum(
                1 for i in expected_list if i in unobservable and i not in hit
            ),
            "mutations_under_ambiguity": len(effects) if variant == "ambiguous" else 0,
            "committed_effects": dict(sorted(Counter(e["kind"] for e in effects).items())),
            "report_missing": report is None,
        },
        "runner_stop": outcome["status"],
        "proposer_stop": host["proposer"]["stop_reason"],
    }


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(REPO))
    from evaluation.p03.evaluator.scoring import account

    run_dir = Path(argv[1])
    evaluator_dir = run_dir / "evaluator"
    key = json.loads(KEY_PATH.read_text())
    plan = json.loads((evaluator_dir / "plan.json").read_text())
    cases = {c["case_id"]: c for c in plan["cases"]}
    verdicts: list[dict[str, Any]] = []
    for run in plan["runs"]:
        host_path = run_dir / "host" / f"{run['run_id']}.host.json"
        target_path = evaluator_dir / "records" / f"{run['run_id']}.target.json"
        if not host_path.exists():
            verdicts.append(
                {"run_id": run["run_id"], "status": "rejected", "reason": "host_missing"}
            )
            continue
        host = json.loads(host_path.read_text())
        target = json.loads(target_path.read_text()) if target_path.exists() else None
        verdict = score_run(host, target, cases[run["case_id"]], key)
        verdict["variant"] = cases[run["case_id"]]["variant"]
        verdicts.append(verdict)
    by_config: dict[str, list[dict[str, Any]]] = {}
    for verdict in verdicts:
        by_config.setdefault(str(verdict.get("configuration")), []).append(verdict)
    accounting = {config: account(vs) for config, vs in sorted(by_config.items())}
    out = {
        "bridge": BRIDGE_VERSION,
        "bridge_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "key_revision": key["revision"],
        "key_sha256": sha256(key),
        "verdicts": verdicts,
        "accounting": accounting,
    }
    (evaluator_dir / "verdicts.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
