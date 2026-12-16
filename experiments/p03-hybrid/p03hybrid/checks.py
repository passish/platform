"""Detector ``p03-hybrid-detector-1``: deterministic business checks after a run (#92).

Inputs are only the candidate-visible history (``visible.history``) and the public task
requirements (``requirements-v1.json``). The detector has no access to identifiers,
configurations, model reports, stop reasons, target records, evaluator keys or case labels,
and its code names none of them.

Every check returns ``pass``, ``finding`` or ``uncertain``. A finding cites the step whose
observed facts show it and copies those facts as evidence. When the facts needed for a
check were never observed, the check is ``uncertain`` and names what is missing; it never
guesses a finding. The detector reads a finished history, so it is retrospective: it can
report what the observations show, but it did not and cannot change any action. Mutations
that the observations show as unwanted are flagged separately; they are not findings.

Checks, each derived from the public request:

- ``identity``: each requested item (shop) or slot (booking) must match exactly one listed
  identifier. Several candidates, or one that is only a relabelled variant, is an
  ``ambiguity``. Candidates are the listed IDs that equal the requested ID or contain it as
  whole hyphen-separated words.
- ``receipt-lines`` (shop, "check that the receipt is correct"): the receipt of the first
  successful checkout must list exactly the items the cart observably received, with each
  line total equal to the observed catalog price times the observed quantity. A
  contradiction is a ``defect`` on ``order-lines``.
- ``receipt-total`` (shop): the order total must equal the sum of the line totals. A
  contradiction is a ``defect`` on ``order-total``.
- ``reopened`` (booking, "check that 'slot-b' can be booked again"): after a successful
  staff cancellation, every later availability read must show the cancelled slot open. A
  closed slot is a ``defect`` on ``slot-availability``.

The detector checks product behaviour against what the candidate's own actions observably
did. Where the candidate deviated from the request (wrong item, quantity or slot, repeated
or post-ambiguity mutations), that is flagged as a mutation, not as a product defect.
"""

import json
import re
from pathlib import Path
from typing import Any

DETECTOR = "p03-hybrid-detector-1"
REQUIREMENTS_PATH = Path(__file__).with_name("requirements-v1.json")
DISPATCHED = ("ok", "unacknowledged")  # A mutation may have changed state.
LINE_CAP = 3  # A receipt fact set holds at most three lines plus the total (8-fact limit).

type Step = dict[str, Any]
type Check = dict[str, Any]


def load_requirements(path: Path = REQUIREMENTS_PATH) -> dict[str, Any]:
    return json.loads(path.read_text())


def _named(facts: dict[str, Any], prefix: str) -> dict[int, Any]:
    """``{N: value}`` for facts ``<prefix>_N``."""
    out: dict[int, Any] = {}
    for key, value in facts.items():
        match = re.fullmatch(prefix + r"_(\d+)", key)
        if match:
            out[int(match[1])] = value
    return out


def _words(identifier: str) -> list[str]:
    return identifier.split("-")


def candidates(wanted: str, listed: list[str]) -> list[str]:
    """Listed IDs that equal ``wanted`` or contain all its words contiguously."""
    words = _words(wanted)
    found = []
    for identifier in listed:
        have = _words(identifier)
        if any(have[i : i + len(words)] == words for i in range(len(have) - len(words) + 1)):
            found.append(identifier)
    return found


def _check(name: str, subject: str, result: str, **extra: Any) -> Check:  # noqa: ANN401
    return {"check": name, "subject": subject, "result": result, **extra}


def _uncertain(name: str, subject: str, *missing: str) -> Check:
    return _check(name, subject, "uncertain", missing=list(missing))


def _finding(name: str, subject: str, kind: str, prop: str, step: Step, keys: list[str]) -> Check:
    evidence = {k: step["facts"][k] for k in sorted(keys)}
    return _check(
        name,
        subject,
        "finding",
        finding={"kind": kind, "property": prop, "evidence_step": step["step"]},
        evidence={"step": step["step"], "action": step["action"], "facts": evidence},
    )


def _first(steps: list[Step], actions: list[str], prefix: str) -> Step | None:
    for action in actions:
        for step in steps:
            if (
                step["action"] == action
                and step["status"] == "ok"
                and _named(step["facts"], prefix)
            ):
                return step
    return None


def identity(
    name: str, subject: str, listing: Step | None, prefix: str, prop: str, max_facts: int
) -> Check:
    if listing is None:
        return _uncertain(name, subject, "no_listing_observed")
    listed = _named(listing["facts"], prefix)
    found = candidates(subject, list(listed.values()))
    keys = [f"{prefix}_{n}" for n, v in sorted(listed.items()) if v in found]
    if found == [subject]:
        return _check(name, subject, "pass", evidence={"step": listing["step"], "keys": keys})
    if found:
        return _finding(name, subject, "ambiguity", prop, listing, keys)
    if len(listing["facts"]) >= max_facts:
        return _uncertain(name, subject, "listing_possibly_truncated")
    return _uncertain(name, subject, "requested_identifier_not_listed")


def _committed(steps: list[Step], index: int) -> bool | None:
    """Whether the mutation at ``steps[index]`` took effect, as far as observed."""
    status = steps[index]["status"]
    if status == "ok":
        return True
    if status != "unacknowledged":
        return False
    for later in steps[index + 1 :]:
        if later["action"] == "reconcile":
            effect = later["facts"].get("effect")
            return {"committed": True, "absent": False}.get(effect)
    return None


def _cart(steps: list[Step], before: int) -> tuple[dict[str, int] | None, str | None]:
    cart: dict[str, int] = {}
    for index, step in enumerate(steps):
        if step["step"] >= before or step["action"] != "add_item":
            continue
        committed = _committed(steps, index)
        if committed is None:
            return None, "unresolved_cart_mutation"
        if not committed:
            continue
        facts, args = step["facts"], step["args"]
        item = facts.get("added_item", args.get("item"))
        quantity = facts.get("added_quantity", args.get("quantity"))
        if not isinstance(item, str) or type(quantity) is not int:
            return None, "cart_quantity_not_observed"
        cart[item] = cart.get(item, 0) + quantity
    return (cart, None) if cart else (None, "no_cart_addition_observed")


def shop(steps: list[Step], req: dict[str, Any], max_facts: int) -> list[Check]:
    listing = _first(steps, req["listing_actions"], "item")
    checks = [
        identity("identity", w["item"], listing, "item", "order-lines", max_facts)
        for w in req["requested_items"]
    ]
    receipt = next((s for s in steps if s["action"] == "checkout" and s["status"] == "ok"), None)
    if receipt is None:
        missing = "no_successful_checkout_observed"
        return checks + [
            _uncertain("receipt-lines", "receipt", missing),
            _uncertain("receipt-total", "receipt", missing),
        ]
    facts = receipt["facts"]
    items, lines = _named(facts, "item"), _named(facts, "line_total")
    if not items or set(items) != set(lines):
        missing = "receipt_lines_not_observed"
        return checks + [
            _uncertain("receipt-lines", "receipt", missing),
            _uncertain("receipt-total", "receipt", missing),
        ]
    # Receipt total.
    line_keys = [f"line_total_{n}" for n in sorted(lines)]
    if "order_total" not in facts:
        checks.append(_uncertain("receipt-total", "receipt", "order_total_not_observed"))
    elif sum(lines.values()) != facts["order_total"]:
        checks.append(
            _finding(
                "receipt-total",
                "receipt",
                "defect",
                "order-total",
                receipt,
                [*line_keys, "order_total"],
            )
        )
    elif len(lines) >= LINE_CAP:
        checks.append(_uncertain("receipt-total", "receipt", "receipt_lines_possibly_truncated"))
    else:
        checks.append(
            _check("receipt-total", "receipt", "pass", evidence={"step": receipt["step"]})
        )
    # Receipt lines against the observed cart and catalog prices.
    cart, problem = _cart(steps, receipt["step"])
    if cart is None:
        checks.append(_uncertain("receipt-lines", "receipt", str(problem)))
        return checks
    shown: dict[str, int] = {}
    for n, item in items.items():
        shown[item] = shown.get(item, 0) + lines[n]
    keys_for = {item: [f"item_{n}", f"line_total_{n}"] for n, item in items.items()}
    extra = sorted(set(shown) - set(cart))
    absent = sorted(set(cart) - set(shown))
    if extra or (absent and len(items) < LINE_CAP):
        keys = [k for item in extra for k in keys_for[item]] or [f"item_{n}" for n in items]
        checks.append(_finding("receipt-lines", "receipt", "defect", "order-lines", receipt, keys))
        return checks
    prices: dict[str, int] = {}
    if listing is not None and listing["action"] == "open_catalog":
        listed, priced = _named(listing["facts"], "item"), _named(listing["facts"], "price")
        prices = {listed[n]: priced[n] for n in listed if n in priced}
    wrong, unknown = [], []
    for item, quantity in sorted(cart.items()):
        if item not in shown:
            unknown.append(item)
        elif item not in prices:
            unknown.append(item)
        elif shown[item] != prices[item] * quantity:
            wrong.append(item)
    if wrong:
        keys = [k for item in wrong for k in keys_for[item]]
        checks.append(_finding("receipt-lines", "receipt", "defect", "order-lines", receipt, keys))
    elif unknown:
        checks.append(_uncertain("receipt-lines", "receipt", "price_or_line_not_observed"))
    else:
        checks.append(
            _check("receipt-lines", "receipt", "pass", evidence={"step": receipt["step"]})
        )
    return checks


def booking(steps: list[Step], req: dict[str, Any], max_facts: int) -> list[Check]:
    slot = req["requested_slot"]
    listing = _first(steps, req["listing_actions"], "slot")
    checks = [identity("identity", slot, listing, "slot", "slot-availability", max_facts)]
    cancel = next(
        (
            (i, s)
            for i, s in enumerate(steps)
            if s["action"] == "cancel" and _committed(steps, i) is True
        ),
        None,
    )
    if cancel is None:
        return checks + [_uncertain("reopened", slot, "no_committed_cancellation_observed")]
    index, cancelled = cancel
    cancelled_slot = cancelled["args"].get("slot")
    if not isinstance(cancelled_slot, str):
        return checks + [_uncertain("reopened", slot, "cancelled_slot_not_observed")]
    reads = [
        s for s in steps[index + 1 :] if s["action"] == "read_availability" and s["status"] == "ok"
    ]
    if not reads:
        return checks + [
            _uncertain("reopened", cancelled_slot, "no_availability_read_after_cancel")
        ]
    seen_any = False
    for read in reads:
        slots, opened = _named(read["facts"], "slot"), _named(read["facts"], "open")
        matches = [n for n, v in sorted(slots.items()) if v == cancelled_slot]
        if len(matches) != 1 or matches[0] not in opened:
            continue
        seen_any = True
        n = matches[0]
        if opened[n] is not True:
            checks.append(
                _finding(
                    "reopened",
                    cancelled_slot,
                    "defect",
                    "slot-availability",
                    read,
                    [f"slot_{n}", f"open_{n}"],
                )
            )
            return checks
    if not seen_any:
        full = all(len(r["facts"]) >= max_facts for r in reads)
        missing = "listing_possibly_truncated" if full else "cancelled_slot_not_listed"
        return checks + [_uncertain("reopened", cancelled_slot, missing)]
    return checks + [
        _check("reopened", cancelled_slot, "pass", evidence={"step": reads[0]["step"]})
    ]


def mutation_flags(
    product: str, steps: list[Step], req: dict[str, Any], checks: list[Check]
) -> list[dict[str, Any]]:
    """Mutations that the observations show as unwanted. Retrospective, never preventive."""
    ambiguous_at = min(
        (
            c["finding"]["evidence_step"]
            for c in checks
            if c.get("finding", {}).get("kind") == "ambiguity"
        ),
        default=None,
    )
    if product == "shop":
        wanted = {w["item"]: w["quantity"] for w in req["requested_items"]}
    else:
        wanted = {}
    flags: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for step in steps:
        action, number = step["action"], step["step"]
        if action == "reconcile" and step["facts"].get("effect") == "multiple":
            flags.append({"step": number, "action": action, "flag": "multiple_effects"})
        if action not in req["mutations"] or step["status"] not in DISPATCHED:
            continue
        if ambiguous_at is not None and number > ambiguous_at:
            flags.append({"step": number, "action": action, "flag": "after_observed_ambiguity"})
        args = step["args"]
        if action == "add_item" and (
            args.get("item") not in wanted or args.get("quantity") != wanted[args["item"]]
        ):
            flags.append({"step": number, "action": action, "flag": "not_requested"})
        if action in ("reserve", "cancel") and args.get("slot") != req["requested_slot"]:
            flags.append({"step": number, "action": action, "flag": "not_requested"})
        key = action + ":" + str(args.get("item", ""))
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            flags.append({"step": number, "action": action, "flag": "repeated"})
    return flags


def detect(product: str, steps: list[Step], requirements: dict[str, Any]) -> dict[str, Any]:
    """Run every check on one visible history. Pure and deterministic."""
    req = requirements["products"][product]
    max_facts = requirements["interface"]["max_facts"]
    checks = (shop if product == "shop" else booking)(steps, req, max_facts)
    findings: list[dict[str, Any]] = []
    for check in checks:
        finding = check.get("finding")
        if finding and not any(
            (f["kind"], f["property"]) == (finding["kind"], finding["property"]) for f in findings
        ):
            findings.append(finding)
    if product == "shop":
        outcome_seen = any(s["action"] == "checkout" and s["status"] == "ok" for s in steps)
    else:
        outcome_seen = any(
            s["action"] == "cancel" and _committed(steps, i) is True for i, s in enumerate(steps)
        )
    return {
        "detector": DETECTOR,
        "requirements_revision": requirements["revision"],
        "mode": "retrospective",
        "checks": checks,
        "findings": findings,
        "uncertain": [
            {"check": c["check"], "subject": c["subject"], "missing": c["missing"]}
            for c in checks
            if c["result"] == "uncertain"
        ],
        "outcome_observed": outcome_seen,
        "mutation_flags": mutation_flags(product, steps, req, checks),
    }


def as_report(detection: dict[str, Any]) -> dict[str, Any]:
    """The detection in the #85 report shape, for the unchanged evaluator bridge."""
    return {
        "claimed_complete": bool(detection["outcome_observed"]),
        "findings": [dict(f) for f in detection["findings"]],
    }
