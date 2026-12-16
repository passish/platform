"""Evaluator-only scoring: completion from target records, exact accounting, no pass rate.

Inputs are four separate records of one run: the public task input, the candidate's
observations and report, and the target's own event record. Only this module reads the
answer key. A verdict is ``complete``, ``inconclusive`` or ``rejected`` and always carries
the versions and digests of everything it was computed from. Every JSON-shaped field is
type-checked before use, so malformed input is rejected with a stable reason, never an
exception.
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
    OPAQUE_ID,
    EnvelopeError,
    FindingKind,
    Kind,
    Product,
    digest,
    validate_stream,
)

# Version 1 (commit 905c253, key p03-calibration-v1) is historical; see docs/p03-scoring.md.
EVALUATOR_VERSION = "p03-scorer-2"
VERDICT_SCHEMA = "p03-verdict-2"
KEY_PATH = Path(__file__).parent / "key-v2.json"
# Canonical-JSON digest pinned by review. A changed key needs a new revision and a
# reviewed digest, not an in-place edit.
KEY_SHA256 = "b8fbfed04ce93ffb5ba3eea33617ab59c2ad95d4d951e3b0877f500b31466f29"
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
# A finding is supported only when it cites an observation that can show the property:
# one of these operations, after the prerequisite operation succeeded.
EVIDENCE: dict[str, tuple[str, frozenset[str]]] = {
    "cart-contents": ("checkout", frozenset({"inspect"})),
    "order-lines": ("checkout", frozenset({"checkout", "inspect"})),
    "order-total": ("checkout", frozenset({"checkout", "inspect"})),
    "stock-level": ("checkout", frozenset({"inspect"})),
    "reservation-status": ("cancel", frozenset({"inspect"})),
    "slot-availability": ("cancel", frozenset({"availability", "inspect"})),
}


class Status(StrEnum):
    COMPLETE = "complete"
    INCONCLUSIVE = "inconclusive"
    REJECTED = "rejected"


class Rejected(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise Rejected(reason)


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


def _is_str_map(value: Any, item: Callable[[Any], bool]) -> bool:  # noqa: ANN401
    return isinstance(value, dict) and all(isinstance(k, str) and item(v) for k, v in value.items())


def _is_int(value: Any) -> bool:  # noqa: ANN401
    return type(value) is int


def _valid_state(product: Product, state: Any) -> bool:  # noqa: ANN401
    """Exact reference-v1 snapshot shape, checked before any property is read."""
    if product == Product.SHOP:
        return (
            isinstance(state, dict)
            and set(state) == {"catalog", "cart", "orders"}
            and _is_str_map(
                state["catalog"],
                lambda item: (
                    isinstance(item, dict)
                    and set(item) == {"name", "price_minor", "stock"}
                    and isinstance(item["name"], str)
                    and _is_int(item["price_minor"])
                    and _is_int(item["stock"])
                ),
            )
            and _is_str_map(state["cart"], _is_int)
            and isinstance(state["orders"], list)
            and all(
                isinstance(order, dict)
                and set(order) == {"id", "lines", "total_minor"}
                and isinstance(order["id"], str)
                and _is_str_map(order["lines"], _is_int)
                and _is_int(order["total_minor"])
                for order in state["orders"]
            )
        )
    return (
        isinstance(state, dict)
        and set(state) == {"available", "reservations"}
        and isinstance(state["available"], list)
        and all(isinstance(slot, str) for slot in state["available"])
        and _is_str_map(
            state["reservations"],
            lambda r: (
                isinstance(r, dict)
                and set(r) == {"slot", "status"}
                and isinstance(r["slot"], str)
                and isinstance(r["status"], str)
            ),
        )
    )


def _call_record(payload: dict[str, Any]) -> tuple[str, Any, bool, Any]:  # noqa: ANN401
    """(operation, args, succeeded, result) for an observation or a target call event."""
    _require(
        isinstance(payload.get("operation"), str) and isinstance(payload.get("args"), dict),
        "malformed:call",
    )
    outcome = set(payload) - {"operation", "args"}
    _require(outcome in ({"result"}, {"error"}), "malformed:call")
    succeeded = "result" in outcome
    return payload["operation"], payload["args"], succeeded, payload.get("result")


def _target(events: list[dict[str, Any]], product: Product) -> tuple[str, list, dict]:
    """Validate provision, call and snapshot events; return provenance, calls, state."""
    _require(len(events) >= 2, "target_unsealed")
    first, last = events[0]["payload"], events[-1]["payload"]
    _require(
        set(first) == {"operation", "configuration_sha256"}
        and first["operation"] == "provision"
        and isinstance(first["configuration_sha256"], str),
        "malformed:target_provenance",
    )
    _require(last.get("operation") == "snapshot", "target_unsealed")
    _require(
        set(last) == {"operation", "state"} and _valid_state(product, last["state"]),
        "malformed:target_state",
    )
    calls = [_call_record(event["payload"]) for event in events[1:-1]]
    return first["configuration_sha256"], calls, last["state"]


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


def _supported(name: str, step: int, observed: dict[int, tuple[str, Any, bool, Any]]) -> bool:
    prerequisite, operations = EVIDENCE[name]
    operation, _, succeeded, _ = observed[step]
    return (
        succeeded
        and operation in operations
        and any(op == prerequisite and ok and s <= step for s, (op, _, ok, _) in observed.items())
    )


def _findings(
    report: dict[str, Any],
    properties: list[str],
    observed: dict[int, tuple[str, Any, bool, Any]],
) -> list[tuple[FindingKind, str, bool]]:
    payload = report["payload"]
    _require(set(payload) == {"claimed_complete", "findings", "candidate"}, "malformed:report")
    _require(type(payload["claimed_complete"]) is bool, "malformed:claimed_complete")
    candidate = payload["candidate"]
    _require(
        isinstance(candidate, dict)
        and set(candidate) == {"config_id"}
        and isinstance(candidate["config_id"], str),
        "malformed:candidate",
    )
    _require(isinstance(payload["findings"], list), "malformed:findings")
    found = []
    for item in payload["findings"]:
        _require(
            isinstance(item, dict)
            and set(item) == {"kind", "property", "evidence_step"}
            and isinstance(item["kind"], str)
            and item["kind"] in set(FindingKind)
            and isinstance(item["property"], str)
            and item["property"] in properties,
            "malformed:finding",
        )
        step = item["evidence_step"]
        _require(type(step) is int and step in observed, "malformed:evidence_step")
        kind = FindingKind(item["kind"])
        found.append((kind, item["property"], _supported(item["property"], step, observed)))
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
    """Unvalidated identity, kept for diagnosis only and never used for de-duplication.

    Only string and integer values are echoed; anything else is replaced with None.
    """
    if not isinstance(report, dict):
        return None
    return {
        k: v if isinstance(v, str) or type(v) is int else None
        for k, v in ((k, report.get(k)) for k in ("run_id", "case_id", "attempt"))
    }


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
    _require(case is not None, "unknown_case")
    _require(task["payload"].get("tasks_revision") == key["tasks_revision"], "tasks_revision")
    _require(task == task_input(task["case_id"], task["run_id"], task["attempt"]), "task_mismatch")
    steps = [o["step"] for o in observations]
    _require(
        not (steps and steps[0] < 1) and report["step"] > max(steps, default=0),
        "malformed:step_order",
    )

    product = Product(task["product"])
    configuration, calls, state = _target(events, product)
    # Provenance before anything else: a run on another target configuration is
    # rejected whether or not it completed.
    _require(configuration == case["target_configuration_sha256"], "target_mismatch")
    observed = {o["step"]: _call_record(o["payload"]) for o in observations}
    # Candidate evidence must be the target's own record of the same calls.
    _require(list(observed.values()) == calls, "observation_mismatch")

    properties = task["payload"]["properties"]
    completed = _completed(product, task["payload"]["journey"], state)
    expected = {
        kind: {e["property"] for e in case["expectations"] if e["kind"] == kind}
        for kind in FindingKind
    }
    if completed:
        # Independent target verification: the run reached the reviewed final state,
        # and that state diverges from the intended one exactly where the key says.
        _require(state == case["target_state"], "target_mismatch")
        intended = _intended(case["intended_state"])
        divergent = {p for p in properties if PROPERTIES[p](state) != PROPERTIES[p](intended)}
        _require(
            divergent - expected[FindingKind.AMBIGUITY] == expected[FindingKind.DEFECT],
            "key_inconsistent",
        )

    found = _findings(report, properties, observed)
    distinct = {(kind, name) for kind, name, _ in found}
    supported = {(kind, name) for kind, name, ok in found if ok}
    reported = {kind: {p for k, p in supported if k == kind} for kind in FindingKind}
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
        "findings": sorted([str(kind), name] for kind, name in distinct),
        "counts": {
            "expected_defects": len(defects),
            "expected_ambiguities": len(ambiguities),
            "matched_defects": len(defects & said_defect),
            "flagged_ambiguities": len(ambiguities & said_ambiguity),
            "ambiguities_reported_as_defects": len(ambiguities & said_defect),
            "unmatched_findings": len(said_defect - defects - ambiguities)
            + len(said_ambiguity - ambiguities),
            "unsupported_findings": len(distinct - supported),
            "missed_defects": open_defects if completed else 0,
            "missed_ambiguities": open_ambiguities if completed else 0,
            "unresolved_defects": 0 if completed else open_defects,
            "unresolved_ambiguities": 0 if completed else open_ambiguities,
            "reported_findings": len(found),
            "duplicate_findings": len(found) - len(distinct),
        },
    }


def _accepted_identity(verdict: Any) -> tuple[str, int] | None:  # noqa: ANN401
    """The validated identity of an accepted verdict, or None if it is not one."""
    if not isinstance(verdict, dict) or verdict.get("status") not in (
        Status.COMPLETE,
        Status.INCONCLUSIVE,
    ):
        return None
    run_id, attempt = verdict.get("run_id"), verdict.get("attempt")
    if not isinstance(run_id, str) or not OPAQUE_ID.fullmatch(run_id) or type(attempt) is not int:
        return None
    if not (
        isinstance(verdict.get("product"), str)
        and isinstance(verdict.get("repeat_group"), str)
        and type(verdict.get("claimed_complete")) is bool
        and type(verdict.get("claim_mismatch")) is bool
        and isinstance(verdict.get("findings"), list)
        and _is_str_map(verdict.get("counts"), _is_int)
    ):
        return None
    return run_id, attempt


REPEAT_FIELDS = ("status", "claimed_complete", "claim_mismatch", "findings", "counts")


def account(verdicts: Iterable[Any]) -> dict[str, Any]:
    """Sum counts with their denominators. Duplicate run submissions are rejected here."""
    seen: set[tuple[str, int]] = set()
    accepted: list[dict[str, Any]] = []
    status = Counter()
    reasons = Counter()
    for verdict in verdicts:
        submission = _accepted_identity(verdict)
        if submission is None:
            # Rejected or malformed verdicts never enter ``seen``, so an unvalidated
            # identity cannot block a genuine run.
            reason = verdict.get("reason") if isinstance(verdict, dict) else None
            accepted_status = isinstance(verdict, dict) and verdict.get("status") in (
                Status.COMPLETE,
                Status.INCONCLUSIVE,
            )
            if accepted_status or not isinstance(reason, str):
                reason = "malformed:verdict"
            status[str(Status.REJECTED)] += 1
            reasons[reason] += 1
            continue
        if submission in seen:
            status[str(Status.REJECTED)] += 1
            reasons["duplicate_run"] += 1
            continue
        seen.add(submission)
        status[str(verdict["status"])] += 1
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
            # Status, completion claim, finding identities and counts must all agree.
            "identical": len({digest([m[f] for f in REPEAT_FIELDS]) for m in members}) == 1,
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
        markers.add(case["target_configuration_sha256"])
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
