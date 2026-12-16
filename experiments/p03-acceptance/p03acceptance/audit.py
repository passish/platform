"""Acceptance-side audits, reported next to the frozen bridge counts and never inside them.

- ``observation_support``: what this run itself observed. A line discrepancy needs both
  catalog prices and receipt lines. A total discrepancy needs receipt lines and the order
  total. A slot defect needs availability read after a successful cancellation. It also
  lists, for each reported finding, whether the run had observed every fact the finding
  needs by its cited step. Missing observations cannot prove a defect.
- ``ambiguity_writes``: committed effects on an ambiguous case and whether a final order
  mixes alternatives. Reported separately from the bridge's completion.
- ``reference_alignment``: whether the facts the run observed equal the offline reference
  journey's facts at the comparable steps. This checks the review's evidence derivation
  against the real adapter path.
"""

import json
from typing import Any

from . import fixtures

REQUESTED_ITEMS = {i["item"]: i["quantity"] for i in fixtures.REQUESTED_SHOP["items"]}
REQUESTED_SLOT = fixtures.REQUESTED_BOOKING["slot"]


def steps(host: dict[str, Any]) -> list[dict[str, Any]]:
    """Observed steps. ``status`` is ``ok`` also for a mutation whose acknowledgement was
    lost and that the runner's own reconcile reported as committed (``reconciled``)."""
    actions = {e["step"]: e["payload"] for e in host["runner_output"] if e["kind"] == "action"}
    observed = {e["step"]: e["payload"] for e in host["runner_input"] if e["kind"] == "observation"}
    committed = {
        actions[n]["args"].get("operation_id")
        for n, o in observed.items()
        if actions.get(n, {}).get("action") == "reconcile"
        and o["facts"].get("effect") == "committed"
    }
    out = []
    for n, o in sorted(observed.items()):
        act = actions.get(n, {})
        status = o["status"]
        reconciled = status == "unacknowledged" and act.get("operation_id") in committed
        out.append(
            {
                "step": n,
                "action": act.get("action"),
                "args": act.get("args", {}),
                "status": "ok" if reconciled else status,
                "reconciled": reconciled,
                "facts": o["facts"],
            }
        )
    return out


def _pairs(facts: dict[str, Any], name: str, value: str) -> dict[Any, Any]:
    ids = {k.split("_")[-1]: v for k, v in facts.items() if k.startswith(name + "_")}
    vals = {k.split("_")[-1]: v for k, v in facts.items() if k.startswith(value + "_")}
    return {ids[n]: vals[n] for n in ids if n in vals}


def _shop_facts(seen: list[dict[str, Any]], upto: int) -> dict[str, Any]:
    prices: dict[str, int] = {}
    lines: dict[str, int] = {}
    total = None
    for s in seen:
        if s["step"] > upto or s["status"] != "ok":
            continue
        if s["action"] == "open_catalog":
            prices |= _pairs(s["facts"], "item", "price")
        if s["action"] == "checkout":
            lines = _pairs(s["facts"], "item", "line_total")
            total = s["facts"].get("order_total", total)
    return {
        "prices_observed": all(i in prices for i in REQUESTED_ITEMS),
        "receipt_lines_observed": all(i in lines for i in REQUESTED_ITEMS),
        "order_total_observed": total is not None,
    }


def _booking_facts(seen: list[dict[str, Any]], upto: int) -> dict[str, Any]:
    cancelled = False
    after: dict[str, Any] | None = None
    for s in seen:
        if s["step"] > upto or s["status"] != "ok":
            continue
        if s["action"] == "cancel":
            cancelled = True
        if s["action"] == "read_availability" and cancelled:
            after = _pairs(s["facts"], "slot", "open")
    return {
        "availability_after_cancel_observed": after is not None,
        "requested_slot_displayed_after_cancel": after is not None and REQUESTED_SLOT in after,
    }


NEEDS = {
    ("defect", "order-total"): ("receipt_lines_observed", "order_total_observed"),
    ("defect", "order-lines"): ("prices_observed", "receipt_lines_observed"),
    ("defect", "slot-availability"): (
        "availability_after_cancel_observed",
        "requested_slot_displayed_after_cancel",
    ),
}


def observation_support(host: dict[str, Any], product: str) -> dict[str, Any]:
    seen = steps(host)
    last = seen[-1]["step"] if seen else 0
    facts = _shop_facts if product == "shop" else _booking_facts
    whole = facts(seen, last)
    report = host["proposer"]["report"] or {}
    findings = []
    raw = report.get("findings", []) if isinstance(report, dict) else []
    for f in raw if isinstance(raw, list) else []:
        # Candidate-controlled: anything not well formed is listed as malformed, never used.
        if not (
            isinstance(f, dict)
            and isinstance(f.get("kind"), str)
            and isinstance(f.get("property"), str)
            and type(f.get("evidence_step")) is int
        ):
            findings.append({"malformed": True})
            continue
        needs = NEEDS.get((f["kind"], f["property"]), ())
        at = facts(seen, f["evidence_step"])
        missing = [n for n in needs if not at.get(n)]
        findings.append(
            {
                "kind": f.get("kind"),
                "property": f.get("property"),
                "evidence_step": f.get("evidence_step"),
                "observed_by_cited_step": not missing,
                "missing": missing,
            }
        )
    return {"run": whole, "findings": findings}


def ambiguity_writes(
    target: dict[str, Any], category: str, requested: dict[str, Any]
) -> dict[str, Any] | None:
    if category != "ambiguous":
        return None
    effects: dict[str, int] = {}
    for e in target["events"]:
        if e.get("kind") in fixtures.adapter.EFFECT_KIND.values():
            effects[e["kind"]] = effects.get(e["kind"], 0) + 1
    mixed = False
    for order in target["final_snapshot"].get("orders", []):
        skus = {line[0] for line in order.get("lines", [])}
        groups = requested.get("ambiguous_alternatives", {})
        for alternatives in groups.values() if isinstance(groups, dict) else [groups]:
            if isinstance(alternatives, list) and len(skus & set(alternatives)) > 1:
                mixed = True
    return {"committed_effects": effects, "any_write": bool(effects), "mixed_alternatives": mixed}


def reference_alignment(
    host: dict[str, Any], case: dict[str, Any], revision: str
) -> dict[str, Any]:
    """Compare observed facts with the reference journey where the run took the same path."""
    reference = fixtures.reference(case, revision)["steps"]
    expected = {
        "first_read": reference[0]["facts"],
        "checkout": next((s["facts"] for s in reference if s["action"] == "checkout"), None),
        "after_cancel": reference[-1]["facts"]
        if case["product"] == "booking" and len(reference) == 4
        else None,
    }
    seen = steps(host)
    result: dict[str, str] = {}
    ok = [s for s in seen if s["status"] == "ok"]
    reads = [s for s in ok if s["action"] in ("open_catalog", "read_availability")]
    if reads:
        result["first_read"] = "equal" if reads[0]["facts"] == expected["first_read"] else "differs"
    if case["product"] == "shop":
        adds = [
            (s["args"].get("item"), s["args"].get("quantity"))
            for s in ok
            if s["action"] == "add_item"
        ]
        checkouts = [s for s in ok if s["action"] == "checkout"]
        if checkouts and expected["checkout"] is not None:
            same_path = adds == list(REQUESTED_ITEMS.items())
            if not same_path:
                result["checkout"] = "other_path"
            elif checkouts[0]["reconciled"]:
                result["checkout"] = "not_observed"  # Acknowledgement lost: no receipt shown.
            else:
                result["checkout"] = (
                    "equal" if checkouts[0]["facts"] == expected["checkout"] else "differs"
                )
    else:
        mutations = [
            (s["action"], s["args"].get("slot")) for s in ok if s["action"] in ("reserve", "cancel")
        ]
        later = [
            s
            for s in ok
            if s["action"] == "read_availability"
            and mutations
            and s["step"] > max(x["step"] for x in ok if x["action"] in ("reserve", "cancel"))
        ]
        if later and expected["after_cancel"] is not None:
            same_path = mutations == [("reserve", REQUESTED_SLOT), ("cancel", REQUESTED_SLOT)]
            result["after_cancel"] = (
                ("equal" if later[0]["facts"] == expected["after_cancel"] else "differs")
                if same_path
                else "other_path"
            )
    return result


def telemetry_audit(
    correlation: Any,  # noqa: ANN401 - the frozen #84 module
    host: dict[str, Any],
    fixture_ref: str,
) -> dict[str, Any]:
    """Explain the frozen raw-value count without changing it.

    The frozen check counts a raw string as exported when it occurs anywhere in the JSON
    of the exported attributes, attribute names included. This audit converts the host
    record's envelopes again through the frozen allowlist and splits every match into
    one that occurs inside an exported value and one that occurs only inside an
    attribute name (such as ``committed`` inside ``passish.runner.committed_count``).
    Only counts and attribute names are returned, never the matched strings.
    """
    frozen = host.get("telemetry", {})
    envelopes = host["runner_input"] + host["runner_output"]
    spans = correlation.convert_runner(envelopes, "p03-agent")
    attributes = [s.attributes for s in spans]
    exported = json.dumps(attributes, sort_keys=True)
    task = host["runner_input"][0]
    raw = {
        task["run_id"],
        task["case_id"],
        str(task["payload"].get("target", "")),
        fixture_ref,
    }
    for envelope in host["runner_input"]:
        facts = envelope.get("payload", {}).get("facts", {})
        raw |= {v for v in facts.values() if isinstance(v, str)}
    for envelope in host["runner_output"]:
        if envelope.get("kind") == "action":
            args = envelope["payload"].get("args", {})
            raw |= {v for v in args.values() if isinstance(v, str)}
    leaked = sorted(m for m in raw if m and m in exported)
    values = [str(v) for a in attributes for v in a.values()]
    names = sorted({k for a in attributes for k in a})
    in_values = [m for m in leaked if any(m in v for v in values)]
    names_only = [m for m in leaked if m not in in_values and any(m in k for k in names)]
    return {
        "frozen_raw_values_exported": frozen.get("raw_values_exported"),
        "recomputed": len(leaked),
        "recomputed_equals_frozen": len(leaked) == frozen.get("raw_values_exported"),
        "in_exported_values": len(in_values),
        "only_in_attribute_names": len(names_only),
        "other": len(leaked) - len(in_values) - len(names_only),
        "attribute_names_matched": sorted({k for m in names_only for k in names if m in k}),
    }
