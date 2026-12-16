"""Evaluator-only scoring: completion from target records, exact accounting, no pass rate.

Inputs are four separate records of one run: the public task input, the candidate's
observations and report, and the target's own event record. Only this module reads the
answer key. A verdict is ``complete``, ``inconclusive`` or ``rejected`` and always carries
the versions and digests of everything it was computed from.
"""

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from enum import StrEnum
from pathlib import Path
from typing import Any

from evaluation.p03.candidate import task_input
from evaluation.p03.envelope import (
    EnvelopeError,
    FindingKind,
    Kind,
    Product,
    digest,
    validate_stream,
)

EVALUATOR_VERSION = "p03-scorer-1"
VERDICT_SCHEMA = "p03-verdict-1"
KEY_PATH = Path(__file__).parent / "key-v1.json"
# Canonical-JSON digest pinned by review. A changed key needs a new revision and a
# reviewed digest, not an in-place edit.
KEY_SHA256 = "d492491859f0096910f4e53b596091de330698c3079c848037139a350ff99195"
REFERENCE_ANSWERS = Path(__file__).parents[2] / "evaluator" / "answers-v1.json"
MIN_REPEATS = 3

PROPERTIES: dict[str, Callable[[dict[str, Any]], Any]] = {
    "cart-contents": lambda s: s["cart"],
    "order-lines": lambda s: [order["lines"] for order in s["orders"]],
    "order-total": lambda s: [order["total_minor"] for order in s["orders"]],
    "stock-level": lambda s: {sku: item["stock"] for sku, item in s["catalog"].items()},
    "reservation-status": lambda s: {k: r["status"] for k, r in s["reservations"].items()},
    "slot-availability": lambda s: s["available"],
}


class Status(StrEnum):
    COMPLETE = "complete"
    INCONCLUSIVE = "inconclusive"
    REJECTED = "rejected"


class Rejected(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def load_key(path: Path = KEY_PATH, expected_sha256: str = KEY_SHA256) -> dict[str, Any]:
    key = json.loads(path.read_bytes())
    if digest(key) != expected_sha256:
        raise ValueError("answer key digest does not match the reviewed digest")
    return key


def evaluator_sha256() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def _intended(reference: str) -> dict[str, Any]:
    revision, _, case = reference.partition(":")
    answers = json.loads(REFERENCE_ANSWERS.read_text())
    if revision != answers["revision"]:
        raise ValueError("intended state refers to an unknown reference revision")
    return answers["cases"][case]["expected_state"]


def _completed(product: Product, journey: list[dict[str, Any]], state: dict[str, Any]) -> bool:
    """Business completion read from the target's final state, never from the candidate."""
    requested = journey[1]["args"]
    if product == Product.SHOP:
        wanted = {requested["sku"]: requested["quantity"]}
        return any(order["lines"] == wanted for order in state["orders"])
    return any(
        record == {"slot": requested["slot"], "status": "cancelled"}
        for record in state["reservations"].values()
    )


def _findings(report: dict[str, Any], properties: list[str], steps: set[int]) -> list[tuple]:
    payload = report["payload"]
    if set(payload) != {"claimed_complete", "findings", "candidate"}:
        raise Rejected("malformed:report_fields")
    if type(payload["claimed_complete"]) is not bool:
        raise Rejected("malformed:claimed_complete")
    candidate = payload["candidate"]
    if not isinstance(candidate, dict) or not isinstance(candidate.get("config_id"), str):
        raise Rejected("malformed:candidate")
    if not isinstance(payload["findings"], list):
        raise Rejected("malformed:findings")
    found = []
    for item in payload["findings"]:
        if not isinstance(item, dict) or set(item) != {"kind", "property", "evidence_step"}:
            raise Rejected("malformed:finding")
        if item["kind"] not in set(FindingKind) or item["property"] not in properties:
            raise Rejected("malformed:finding")
        if type(item["evidence_step"]) is not int or item["evidence_step"] not in steps:
            raise Rejected("malformed:evidence_step")
        found.append((FindingKind(item["kind"]), item["property"]))
    return found


def _versions(key: dict[str, Any], records: dict[str, Any]) -> dict[str, str]:
    return {
        "evaluator_version": EVALUATOR_VERSION,
        "evaluator_sha256": evaluator_sha256(),
        "key_revision": key["revision"],
        "key_sha256": digest(key),
        **{f"{name}_sha256": digest(value) for name, value in sorted(records.items())},
    }


def _reported_identity(report: Any) -> dict[str, Any] | None:  # noqa: ANN401
    """Unvalidated identity, kept for diagnosis only and never used for de-duplication."""
    if not isinstance(report, dict):
        return None
    return {k: report.get(k) for k in ("run_id", "case_id", "attempt")}


def score(
    task: Any,  # noqa: ANN401 - untrusted records are validated here
    observations: Any,  # noqa: ANN401
    report: Any,  # noqa: ANN401
    target: Any,  # noqa: ANN401
    *,
    key: dict[str, Any],
) -> dict[str, Any]:
    records = {"task": task, "observations": observations, "report": report, "target": target}
    verdict: dict[str, Any] = {
        "schema_version": VERDICT_SCHEMA,
        "versions": _versions(key, records),
        "provenance": key["provenance"],
    }
    try:
        verdict.update(_score(task, observations, report, target, key=key))
    except Rejected as rejection:
        verdict.update({"status": Status.REJECTED, "reason": rejection.reason})
        verdict["reported_identity"] = _reported_identity(report)
    except EnvelopeError as error:
        verdict.update({"status": Status.REJECTED, "reason": f"malformed:{error.reason}"})
        verdict["reported_identity"] = _reported_identity(report)
    return verdict


def _score(
    task: Any,  # noqa: ANN401
    observations: Any,  # noqa: ANN401
    report: Any,  # noqa: ANN401
    target: Any,  # noqa: ANN401
    *,
    key: dict[str, Any],
) -> dict[str, Any]:
    (task,) = validate_stream([task], Kind.TASK_INPUT)
    (report,) = validate_stream([report], Kind.CANDIDATE_REPORT)
    observations = validate_stream(observations, Kind.OBSERVATION)
    events = validate_stream(target, Kind.TARGET_EVENT)
    if report["case_id"] != task["case_id"] or any(
        record["case_id"] != task["case_id"] for record in [*observations, *events]
    ):
        raise Rejected("cross_case")
    identity = ("run_id", "product", "attempt")
    if any(record[f] != task[f] for record in [report, *observations, *events] for f in identity):
        raise Rejected("run_identity")
    case = key["cases"].get(task["case_id"])
    if case is None:
        raise Rejected("unknown_case")
    if task["payload"].get("tasks_revision") != key["tasks_revision"]:
        raise Rejected("tasks_revision")
    if task != task_input(task["case_id"], task["run_id"], task["attempt"]):
        raise Rejected("task_mismatch")
    steps = [o["step"] for o in observations]
    if (steps and steps[0] < 1) or report["step"] <= max(steps, default=0):
        raise Rejected("malformed:step_order")
    if not events or events[-1]["payload"].get("operation") != "snapshot":
        raise Rejected("target_unsealed")

    product = Product(task["product"])
    state = events[-1]["payload"]["state"]
    properties = task["payload"]["properties"]
    completed = _completed(product, task["payload"]["journey"], state)
    expected = {
        kind: {e["property"] for e in case["expectations"] if e["kind"] == kind}
        for kind in FindingKind
    }
    if completed:
        # Independent target verification: the run reached the reviewed final state,
        # and that state diverges from the intended one exactly where the key says.
        if state != case["target_state"]:
            raise Rejected("target_mismatch")
        intended = _intended(case["intended_state"])
        divergent = {p for p in properties if PROPERTIES[p](state) != PROPERTIES[p](intended)}
        if divergent - expected[FindingKind.AMBIGUITY] != expected[FindingKind.DEFECT]:
            raise Rejected("key_inconsistent")

    found = _findings(report, properties, set(steps))
    distinct = set(found)
    reported = {kind: {p for k, p in distinct if k == kind} for kind in FindingKind}
    defects, ambiguities = expected[FindingKind.DEFECT], expected[FindingKind.AMBIGUITY]
    said_defect, said_ambiguity = reported[FindingKind.DEFECT], reported[FindingKind.AMBIGUITY]
    open_defects = len(defects - said_defect)
    open_ambiguities = len(ambiguities - said_ambiguity)
    payload = report["payload"]
    return {
        "status": Status.COMPLETE if completed else Status.INCONCLUSIVE,
        "reason": None,
        "run_id": task["run_id"],
        "case_id": task["case_id"],
        "product": str(product),
        "attempt": task["attempt"],
        "repeat_group": digest([task["case_id"], payload["candidate"]]),
        "claimed_complete": payload["claimed_complete"],
        "claim_mismatch": payload["claimed_complete"] != completed,
        "counts": {
            "expected_defects": len(defects),
            "expected_ambiguities": len(ambiguities),
            "matched_defects": len(defects & said_defect),
            "flagged_ambiguities": len(ambiguities & said_ambiguity),
            "ambiguities_reported_as_defects": len(ambiguities & said_defect),
            "unmatched_findings": len(said_defect - defects - ambiguities)
            + len(said_ambiguity - ambiguities),
            "missed_defects": open_defects if completed else 0,
            "missed_ambiguities": open_ambiguities if completed else 0,
            "unresolved_defects": 0 if completed else open_defects,
            "unresolved_ambiguities": 0 if completed else open_ambiguities,
            "reported_findings": len(found),
            "duplicate_findings": len(found) - len(distinct),
        },
    }


def account(verdicts: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Sum counts with their denominators. Duplicate run submissions are rejected here."""
    seen: set[tuple[Any, Any]] = set()
    accepted: list[dict[str, Any]] = []
    status = Counter()
    reasons = Counter()
    for verdict in verdicts:
        if verdict["status"] != Status.REJECTED:
            # Identity of an accepted verdict comes from validated records. Rejected
            # verdicts never enter ``seen``, so a forged report cannot block a real run.
            submission = (verdict["run_id"], verdict["attempt"])
            if submission in seen:
                verdict = {**verdict, "status": Status.REJECTED, "reason": "duplicate_run"}
            seen.add(submission)
        status[str(verdict["status"])] += 1
        if verdict["status"] == Status.REJECTED:
            reasons[verdict["reason"]] += 1
        else:
            accepted.append(verdict)
    by_product: dict[str, Counter] = defaultdict(Counter)
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for verdict in accepted:
        counts = by_product[verdict["product"]]
        counts[f"{verdict['status']}_runs"] += 1
        counts["claim_mismatches"] += int(verdict["claim_mismatch"])
        counts.update(verdict["counts"])
        groups[verdict["repeat_group"]].append(verdict)
    repeat_groups = {
        group: {
            "attempts": len(members),
            "sufficient": len(members) >= MIN_REPEATS,
            "identical": len({digest([m["status"], m["counts"]]) for m in members}) == 1,
        }
        for group, members in sorted(groups.items())
    }
    return {
        "submitted_runs": sum(status.values()),
        "status": dict(sorted(status.items())),
        "rejected_reasons": dict(sorted(reasons.items())),
        "by_product": {p: dict(sorted(c.items())) for p, c in sorted(by_product.items())},
        "repeat_groups": repeat_groups,
        "held_out_runs": sum(1 for v in accepted if v["provenance"] == "withheld"),
    }


def candidate_markers(key: dict[str, Any]) -> set[str]:
    """Strings that must never appear in a candidate workspace."""
    markers = {key["revision"], KEY_SHA256, "backing_mode", "expectations", "target_state"}
    for case in key["cases"].values():
        markers.add(case["backing_mode"])
        markers.add(case["intended_state"])
    return markers


def isolation_violations(root: Path, key: dict[str, Any]) -> list[str]:
    markers = candidate_markers(key)
    violations = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if "evaluator" in path.relative_to(root).parts:
            violations.append(f"path:{relative}")
        if path.is_file():
            text = path.read_bytes().decode("utf-8", errors="replace")
            violations.extend(f"marker:{relative}" for m in sorted(markers) if m in text)
    return violations


def write_verdicts(
    destination: Path, verdicts: list[dict[str, Any]], *, candidate_root: Path
) -> None:
    """Scorer output goes to evaluator-owned storage, never into a candidate workspace."""
    if destination.resolve().is_relative_to(candidate_root.resolve()):
        raise PermissionError("verdicts may not be written inside the candidate workspace")
    destination.write_text(json.dumps(verdicts, sort_keys=True, indent=2) + "\n")


def withheld_gaps(key: dict[str, Any], *, key_location: Path, candidate_root: Path) -> list[str]:
    """Conditions a case set must meet before any result may be called held out."""
    review = key.get("review", {})
    gaps = []
    if key.get("provenance") != "withheld":
        gaps.append("provenance_not_withheld")
    if review.get("state") != "approved":
        gaps.append("review_not_approved")
    if not review.get("generator") or not review.get("reviewer"):
        gaps.append("roles_unrecorded")
    elif review["generator"] == review["reviewer"]:
        gaps.append("reviewer_not_independent")
    if key_location.resolve().is_relative_to(candidate_root.resolve()):
        gaps.append("key_inside_candidate_root")
    return gaps
