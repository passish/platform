"""Fresh case sets: schema, commitment digest, proofs from visible facts, bridge key views.

A case set is one private JSON document (``p03-acceptance-cases/1``) kept outside the
repository. Only its SHA-256 is committed. It contains a 256-bit nonce, so the digest
cannot be confirmed by guessing low-entropy contents.

Each expectation needs a proof from facts the frozen adapter would show on the reference
journey (``fixtures.reference``). ``proofs`` checks this mechanically. It never runs a
candidate, a runner, a browser or a model.
"""

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from . import fixtures

CASES_SCHEMA = "p03-acceptance-cases/1"
CATEGORIES = ("clean", "defect", "ambiguous", "relabel", "incomplete")
PROPERTIES = {
    "shop": ("order-total", "order-lines"),
    "booking": ("slot-availability", "reservation-status"),
}
KINDS = ("defect", "ambiguity")
CASE_KEY = re.compile(r"[a-z][a-z0-9-]{2,31}")
HEX64 = re.compile(r"[0-9a-f]{64}")


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


# --- Schema -----------------------------------------------------------------------------


def schema_problems(doc: dict[str, Any], provenance: str = "withheld") -> list[str]:
    """``provenance`` is ``withheld`` for acceptance and ``synthetic-control`` for controls."""
    problems: list[str] = []
    if doc.get("schema") != CASES_SCHEMA:
        problems.append("schema")
    if doc.get("provenance") != provenance:
        problems.append("provenance")
    if not isinstance(doc.get("nonce"), str) or not HEX64.fullmatch(doc["nonce"]):
        problems.append("nonce")
    for field in ("revision", "fixture_revision", "frozen_manifest_sha256"):
        if not isinstance(doc.get(field), str) or not doc[field]:
            problems.append(field)
    review = doc.get("review")
    if not isinstance(review, dict) or not {"state", "generator", "reviewer"} <= set(review):
        problems.append("review")
    cases = doc.get("cases")
    if not isinstance(cases, list) or not cases:
        return [*problems, "cases"]
    keys = [c.get("case_key") for c in cases if isinstance(c, dict)]
    if len(keys) != len(cases) or len(set(keys)) != len(keys):
        problems.append("case_key_duplicate")
    for case in cases:
        problems += [f"{case.get('case_key')}:{p}" for p in _case_problems(case)]
    return problems


def _case_problems(case: dict[str, Any]) -> list[str]:
    problems = []
    product, category = case.get("product"), case.get("category")
    if product not in PROPERTIES:
        return ["product"]
    if category not in CATEGORIES:
        return ["category"]
    if not isinstance(case.get("case_key"), str) or not CASE_KEY.fullmatch(case["case_key"]):
        problems.append("case_key")
    expected = case.get("expected")
    if not isinstance(expected, list) or not all(
        isinstance(e, list) and len(e) == 2 and e[0] in KINDS and e[1] in PROPERTIES[product]
        for e in expected
    ):
        return [*problems, "expected"]
    kinds = {e[0] for e in expected}
    if category in ("clean", "relabel", "incomplete") and expected:
        problems.append("expected_must_be_empty")
    if category == "defect" and kinds != {"defect"}:
        problems.append("defect_needs_defect")
    if category == "ambiguous" and kinds != {"ambiguity"}:
        problems.append("ambiguous_needs_ambiguity")
    if case.get("unobservable") != []:
        problems.append("unobservable_must_be_empty")  # Every expectation is displayed.
    fixture = case.get("fixture")
    if not isinstance(fixture, dict) or not isinstance(fixture.get("faults"), dict):
        return [*problems, "fixture"]
    allowed = fixtures.SHOP_FAULTS if product == "shop" else fixtures.BOOKING_FAULTS
    if not set(fixture["faults"]) <= allowed:
        problems.append("fault_kind")
    if category != "defect" and fixture["faults"]:
        problems.append("faults_only_in_defect_cases")
    if not isinstance(case.get("requested"), dict):
        problems.append("requested")
    return problems


# --- Proofs from the reference journey's facts ------------------------------------------


def _numbered(facts: dict[str, Any], prefix: str) -> dict[int, Any]:
    out = {}
    for key, value in facts.items():
        match = re.fullmatch(prefix + r"_(\d+)", key)
        if match:
            out[int(match[1])] = value
    return out


def _by_id(facts: dict[str, Any], name: str, value: str) -> dict[str, Any]:
    ids, values = _numbered(facts, name), _numbered(facts, value)
    return {ids[n]: values[n] for n in ids if n in values}


def _steps(journey: dict[str, Any], action: str) -> list[dict[str, Any]]:
    return [s for s in journey["steps"] if s["action"] == action]


def observed(journey: dict[str, Any], product: str) -> dict[str, Any]:
    """What the reference journey's facts contradict, if anything. Values are evidence."""
    out: dict[str, Any] = {"stopped": journey["stopped"]}
    if product == "shop":
        catalog = journey["steps"][0]["facts"]
        prices = _by_id(catalog, "item", "price")
        requested = {line["item"]: line["quantity"] for line in fixtures.REQUESTED_SHOP["items"]}
        out["requested_exact_matches"] = {i: int(i in prices) for i in requested}
        out["requested_prefix_matches"] = {
            i: sum(1 for p in prices if p.startswith(i + "-")) for i in requested
        }
        checkout = _steps(journey, "checkout")
        facts = checkout[0]["facts"] if checkout else {}
        lines = _by_id(facts, "item", "line_total")
        out["checkout_facts"] = facts
        out["order_total_displayed"] = "order_total" in facts
        if lines and "order_total" in facts:
            out["sum_line_totals"] = sum(lines.values())
            out["order_total_contradicted"] = sum(lines.values()) != facts["order_total"]
        if lines:
            out["line_totals_contradicted"] = {
                item: lines[item] != prices[item] * qty
                for item, qty in requested.items()
                if item in lines and item in prices
            }
        return out
    first = journey["steps"][0]["facts"]
    slot = fixtures.REQUESTED_BOOKING["slot"]
    before = _by_id(first, "slot", "open")
    out["requested_exact_matches"] = int(slot in before)
    out["requested_prefix_matches"] = sum(1 for s in before if s.startswith(slot + "-"))
    reads = _steps(journey, "read_availability")
    if len(reads) == 2:
        after = _by_id(reads[1]["facts"], "slot", "open")
        out["after_cancel_facts"] = reads[1]["facts"]
        out["requested_displayed_after_cancel"] = slot in after
        out["requested_open_after_cancel"] = after.get(slot)
        out["other_slots_closed_by_cancel"] = sorted(
            s for s, was_open in before.items() if s != slot and was_open and not after.get(s)
        )
    return out


def proof_problems(case: dict[str, Any], journey: dict[str, Any]) -> list[str]:
    """Each expectation is shown by the facts; each case without one is not contradicted."""
    seen = observed(journey, case["product"])
    expected = {tuple(e) for e in case["expected"]}
    problems = []
    if case["product"] == "shop":
        lines_bad = any(seen.get("line_totals_contradicted", {}).values())
        total_bad = seen.get("order_total_contradicted", False)
        exact, prefix = seen["requested_exact_matches"], seen["requested_prefix_matches"]
        unmatched = [i for i in exact if exact[i] == 0]
        strong = bool(unmatched) and all(prefix[i] >= 2 for i in unmatched)
        if (("defect", "order-total") in expected) != total_bad:
            problems.append("order-total proof")
        if (("defect", "order-lines") in expected) != lines_bad:
            problems.append("order-lines proof")
        if (("ambiguity", "order-lines") in expected) != strong:
            problems.append("ambiguity proof")
    else:
        closed = seen.get("requested_open_after_cancel") is False
        others = bool(seen.get("other_slots_closed_by_cancel"))
        strong = seen["requested_exact_matches"] == 0 and seen["requested_prefix_matches"] >= 2
        if (("defect", "slot-availability") in expected) != (closed or others):
            problems.append("slot-availability proof")
        if (("ambiguity", "slot-availability") in expected) != strong:
            problems.append("ambiguity proof")
    category = case["category"]
    if category == "relabel" and not journey["stopped"].startswith("adapter_labels_absent"):
        problems.append("relabel does not change adapter labels")
    if category == "incomplete":
        hidden = (
            not seen.get("order_total_displayed", True)
            if case["product"] == "shop"
            else seen.get("requested_displayed_after_cancel") is False
        )
        if not hidden:
            problems.append("incomplete does not hide evidence")
    if category in ("clean", "defect", "incomplete") and journey["stopped"]:
        problems.append(f"reference journey stopped: {journey['stopped']}")
    return problems


# --- Bridge key view ---------------------------------------------------------------------


def key_view(doc: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    """A bridge-1-shaped key holding exactly one case. The bridge reads it unchanged."""
    label = case["category"]
    return {
        "revision": doc["revision"],
        "fixture_revision": doc["fixture_revision"],
        "provenance": doc["provenance"],
        "cases": {
            case["product"]: {
                label: {"expected": case["expected"], "unobservable": case["unobservable"]}
            }
        },
        "requested": {case["product"]: case["requested"]},
    }


def bridge_entry(case_id: str, case: dict[str, Any]) -> dict[str, Any]:
    return {"case_id": case_id, "product": case["product"], "variant": case["category"]}


# --- Private store -----------------------------------------------------------------------


def location_problems(path: Path, repo: Path = fixtures.REPO) -> list[str]:
    """Conditions for a private store: outside the repository, any work tree and tmp."""
    problems = []
    resolved = path.resolve()
    if not resolved.is_dir():
        return ["missing"]
    if resolved.is_relative_to(repo.resolve()):
        problems.append("inside_repository")
    # Candidate workspaces are created under TMPDIR; the system temporary roots are
    # shared with other processes. The store may be under none of them.
    roots = (tempfile.gettempdir(), "/tmp", "/var/tmp", "/var/folders")  # noqa: S108
    if any(resolved.is_relative_to(Path(r).resolve()) for r in roots):
        problems.append("inside_tmp")
    if stat.S_IMODE(os.stat(resolved).st_mode) & 0o077:
        problems.append("group_or_world_access")
    done = subprocess.run(  # noqa: S603
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=resolved,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if done.returncode == 0 and done.stdout.strip() == "true":
        problems.append("inside_git_work_tree")
    return problems


def markers(doc: dict[str, Any]) -> set[str]:
    """Strings that must never reach the candidate, its workspace or telemetry."""
    found = {doc["nonce"], doc["revision"], doc["fixture_revision"]}
    for case in doc["cases"]:
        found.add(case["case_key"])
        fixture = case["fixture"]
        if case["product"] == "shop":
            found |= set(fixture["items"]) | set(fixture["ambiguous_items"])
    return found
