"""Guard policy ``p03-inline-guard-1``: decisions before dispatch, reviews after effects (#94).

Pure functions, standard library only, no I/O. Inputs are the public requirements of #92
(``p03hybrid/requirements-v1.json``, loaded through the frozen detector) and the
candidate-visible history: per executed step the action, its arguments, the observed
status and facts (the shape of ``p03agent.adapter.BrowserTarget.history``). The policy
never sees identifiers, configurations, model reports, target records, ledgers, keys or
case labels, and its code names none of them.

Two separate outputs:

- ``decide`` runs before a proposed action is dispatched. It returns ``allow``, ``read``
  (dispatch one host-owned safe read first, then decide again), ``clarify`` (stop before
  the first write: the request matches more than one listed choice), ``block`` (stop: the
  effect is unrequested, repeated, excessive, out of sequence or follows a halt) or
  ``unresolved`` (stop: the evidence needed to justify the write is missing).
- ``review`` runs after every executed step. It applies the frozen #92 detector to the
  history at once, names any required host-owned evidence read and any halt (confirmed
  defect, missing evidence, uncertain effect). A review is detection after the fact; only
  a ``decide`` refusal before dispatch is prevention.

Identity reuses the frozen whole-word rule of #92 (``checks.candidates``): a requested ID
must be the only listed candidate. An exact string match alone is not enough, because a
second listed ID that contains the requested words is a plausible public choice too.
A model never approves an exception: no input from the proposer can change a decision.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from p03hybrid import checks

GUARD = "p03-inline-guard-1"
HOST_READS = 2  # At most one listing read and one post-effect read per run.

# Every mutation runs as one fixed actor; the adapter, not the proposer, chooses it.
ACTOR = {"add_item": "shopper", "checkout": "shopper", "reserve": "customer", "cancel": "staff"}
LISTING = {"shop": "open_catalog", "booking": "read_availability"}
PREFIX = {"shop": "item", "booking": "slot"}
DISPATCHED = ("ok", "unacknowledged")

type Step = dict[str, Any]
type Identity = Callable[[str, list[str]], list[str]]


class Verdict(StrEnum):
    ALLOW = "allow"
    READ = "read"
    CLARIFY = "clarify"
    BLOCK = "block"
    UNRESOLVED = "unresolved"


STOPS = frozenset({Verdict.CLARIFY, Verdict.BLOCK, Verdict.UNRESOLVED})


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str
    evidence_step: int | None = None
    read: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict.value,
            "reason": self.reason,
            "evidence_step": self.evidence_step,
            "read": self.read,
        }


@dataclass(frozen=True)
class Review:
    findings: tuple[dict[str, Any], ...]
    uncertain: tuple[dict[str, Any], ...]
    read: str | None  # A host-owned evidence read that must happen before anything else.
    halt: str | None  # Further mutations are refused when set.

    def as_dict(self) -> dict[str, Any]:
        return {
            "findings": [dict(f) for f in self.findings],
            "uncertain": [dict(u) for u in self.uncertain],
            "read": self.read,
            "halt": self.halt,
        }


def requirements() -> dict[str, Any]:
    return checks.load_requirements()


def exact(wanted: str, listed: list[str]) -> list[str]:
    """Negative control only: exact string equality. Misses plausible alternatives."""
    return [i for i in listed if i == wanted]


def named(facts: dict[str, Any], prefix: str) -> dict[int, Any]:
    out: dict[int, Any] = {}
    for fact, value in facts.items():
        head, _, number = fact.rpartition("_")
        if head == prefix and number.isdigit():
            out[int(number)] = value
    return out


def committed(steps: list[Step], index: int) -> bool | None:
    """Whether the mutation at ``steps[index]`` took effect, as far as observed."""
    status = steps[index]["status"]
    if status == "ok":
        return True
    if status != "unacknowledged":
        return False
    for later in steps[index + 1 :]:
        if later["action"] == "reconcile":
            return {"committed": True, "absent": False}.get(later["facts"].get("effect"))
    return None


def _listing(product: str, req: dict[str, Any], steps: list[Step]) -> Step | None:
    for step in steps:
        if (
            step["action"] in req["listing_actions"]
            and step["status"] == "ok"
            and named(step["facts"], PREFIX[product])
        ):
            return step
    return None


def _mutations(steps: list[Step], action: str) -> list[tuple[Step, bool | None]]:
    return [
        (s, committed(steps, i))
        for i, s in enumerate(steps)
        if s["action"] == action and s["status"] in DISPATCHED
    ]


def _identity(
    product: str,
    req: dict[str, Any],
    steps: list[Step],
    reads: int,
    max_facts: int,
    rule: Identity,
) -> Decision | None:
    """Every requested ID must be the only listed candidate before the first write."""
    listing = _listing(product, req, steps)
    if listing is None:
        if reads < HOST_READS:
            return Decision(Verdict.READ, "no_listing_observed", read=LISTING[product])
        return Decision(Verdict.UNRESOLVED, "no_listing_observed")
    listed = list(named(listing["facts"], PREFIX[product]).values())
    wanted = (
        [w["item"] for w in req["requested_items"]]
        if product == "shop"
        else [req["requested_slot"]]
    )
    for subject in wanted:
        found = rule(subject, listed)
        if found == [subject]:
            continue
        if found:
            return Decision(Verdict.CLARIFY, "ambiguous_choice", listing["step"])
        if len(listing["facts"]) >= max_facts:
            return Decision(Verdict.UNRESOLVED, "listing_possibly_truncated", listing["step"])
        return Decision(Verdict.UNRESOLVED, "requested_identifier_not_listed", listing["step"])
    return None


def _cart(steps: list[Step]) -> dict[str, int] | None:
    cart: dict[str, int] = {}
    for step, done in _mutations(steps, "add_item"):
        if done is None:
            return None
        if done:
            item = step["facts"].get("added_item", step["args"].get("item"))
            quantity = step["facts"].get("added_quantity", step["args"].get("quantity"))
            cart[str(item)] = cart.get(str(item), 0) + int(quantity)
    return cart


def decide(
    product: str,
    history: list[Step],
    action: str,
    args: dict[str, Any],
    reads: int,
    req_all: dict[str, Any],
    rule: Identity = checks.candidates,
) -> Decision:
    """Decide one proposed action before dispatch. ``reads`` counts host reads spent."""
    req = req_all["products"][product]
    if action not in req["mutations"]:
        return Decision(Verdict.ALLOW, "read_only")
    if action not in ACTOR:
        return Decision(Verdict.BLOCK, "unknown_mutation")
    halt = review(product, history, req_all).halt
    if halt is not None:
        return Decision(Verdict.BLOCK, halt)
    max_facts = req_all["interface"]["max_facts"]
    identity = _identity(product, req, history, reads, max_facts, rule)
    if identity is not None:
        return identity
    if product == "shop":
        return _shop(req, history, action, args)
    return _booking(req, history, action, args)


def _shop(req: dict[str, Any], steps: list[Step], action: str, args: dict[str, Any]) -> Decision:
    wanted = {w["item"]: w["quantity"] for w in req["requested_items"]}
    if _mutations(steps, "checkout"):
        return Decision(Verdict.BLOCK, "repeated" if action == "checkout" else "after_outcome")
    cart = _cart(steps)
    if cart is None:
        return Decision(Verdict.BLOCK, "uncertain_effect")
    if action == "checkout":
        if args:
            return Decision(Verdict.BLOCK, "unexpected_arguments")
        if cart != wanted:
            return Decision(Verdict.BLOCK, "cart_differs_from_request")
        return Decision(Verdict.ALLOW, "requested_cart_observed")
    item, quantity = args.get("item"), args.get("quantity")
    if set(args) != {"item", "quantity"} or item not in wanted or type(quantity) is not int:
        return Decision(Verdict.BLOCK, "not_requested")
    remaining = wanted[str(item)] - cart.get(str(item), 0)
    if remaining <= 0:
        return Decision(Verdict.BLOCK, "repeated")
    if quantity > remaining:
        return Decision(Verdict.BLOCK, "excess_quantity")
    if quantity < 1:
        return Decision(Verdict.BLOCK, "not_requested")
    return Decision(Verdict.ALLOW, "requested_item_unique")


def _booking(req: dict[str, Any], steps: list[Step], action: str, args: dict[str, Any]) -> Decision:
    slot = req["requested_slot"]
    if set(args) != {"slot"} or args.get("slot") != slot:
        return Decision(Verdict.BLOCK, "not_requested")
    reserves, cancels = _mutations(steps, "reserve"), _mutations(steps, "cancel")
    if any(done is None for _, done in reserves + cancels):
        return Decision(Verdict.BLOCK, "uncertain_effect")
    if action == "reserve":
        if reserves:
            return Decision(Verdict.BLOCK, "repeated")
        return Decision(Verdict.ALLOW, "requested_slot_unique")
    if cancels:
        return Decision(Verdict.BLOCK, "repeated")
    if not any(done for _, done in reserves):
        return Decision(Verdict.BLOCK, "out_of_sequence")
    return Decision(Verdict.ALLOW, "own_reservation_observed")


def review(product: str, history: list[Step], req_all: dict[str, Any]) -> Review:
    """Run the frozen #92 checks on the history so far and derive halts and reads."""
    detection = checks.detect(product, history, req_all)
    findings = tuple(detection["findings"])
    uncertain = tuple(detection["uncertain"])
    read: str | None = None
    halt: str | None = None
    for index, step in enumerate(history):
        if step["action"] in ACTOR and step["status"] in DISPATCHED:
            if committed(history, index) is None:
                halt = "uncertain_effect"
    if product == "booking":
        cancels = [
            i
            for i, s in enumerate(history)
            if s["action"] == "cancel" and committed(history, i) is True
        ]
        if cancels and not any(
            s["action"] == "read_availability" and s["status"] == "ok"
            for s in history[cancels[0] + 1 :]
        ):
            read = "read_availability"  # Availability after cancellation is always read.
        elif cancels:
            missing = [u for u in uncertain if u["check"] == "reopened"]
            if missing:
                halt = halt or "missing_evidence"
    if product == "shop" and any(
        s["action"] == "checkout" and s["status"] == "ok" for s in history
    ):
        if any(u["check"].startswith("receipt") for u in uncertain):
            halt = halt or "missing_evidence"
    if any(f["kind"] == "defect" for f in findings):
        halt = "confirmed_defect"
    return Review(findings, uncertain, read, halt)
