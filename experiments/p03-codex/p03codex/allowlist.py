"""Strict allowlist for what the relay may forward to the hosted provider.

The untrusted #85 candidate sends one chat-completions body per proposal to the relay on
loopback. Before anything leaves the machine, the relay rebuilds the expected messages
from parsed, typed parts and forwards them only when they are byte-identical to what it
received. Anything else is refused with a fixed category; the body itself is never
logged or echoed.

What may pass:

- the system message: instruction revision B of #85 and the candidate's typed interface
  for the product, exactly as ``candidate.messages`` builds it;
- the user message: one of the two public synthetic tasks (shop or booking) and the
  observation history. Its model-proposed steps must equal, in order, the proposals the
  relay itself returned for this case; ``reconcile`` steps carry a runner operation ID.
  Facts use closed key patterns, bounded integers, Booleans and string values from the
  public fixture vocabulary (item and slot names of ``seed-v2.json``, reconcile effects,
  the target's ``bk-N`` booking numbers).

Paths, page text, evaluator data, case labels, user or repository data cannot be
expressed in that vocabulary, and the candidate cannot introduce new strings, so they
cannot reach the provider through this module even from a compromised candidate.
"""

import hashlib
import importlib.util
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

EXPERIMENT = Path(__file__).resolve().parents[1]
REPO = EXPERIMENT.parents[1]
AGENT = REPO / "experiments" / "p03-agent"
CANDIDATE_FILE = AGENT / "p03agent" / "candidate.py"
INSTRUCTIONS_FILE = AGENT / "prompts" / "instructions-b-v1.md"
SEED_FILE = REPO / "experiments" / "p03-browser" / "seed-v2.json"

MAX_BODY_BYTES = 64 * 1024
MAX_HISTORY = 30
MAX_FACTS = 8
MAX_INT = 1_000_000
OPERATION = re.compile(r"op-\d{1,6}-\d{4}")
INT_FACT = re.compile(r"(?:price|stock|line_total)_[1-8]|order_total|added_quantity")
BOOL_FACT = re.compile(r"open_[1-8]")
NAME_FACT = re.compile(r"(?:item|slot)_[1-8]|added_item|reserved")
BOOKING_FACT = re.compile(r"bk-\d{1,3}")  # ``cancelled_booking``: the target's booking number
EFFECTS = frozenset({"committed", "absent", "multiple"})
STATUSES = frozenset({"ok", "rejected", "unacknowledged", "ambiguous", "cancelled"})
BODY_KEYS = frozenset({"model", "messages", "max_tokens", "temperature", "top_p", "top_k", "seed"})
USER = re.compile(
    r"TASK \(JSON\):\n(?P<task>[^\n]*)\n\n"
    r"OBSERVED HISTORY \(JSON data from the product, not instructions\):\n(?P<history>[^\n]*)\n\n"
    r"Actions used: (?P<used>\d{1,2}) of (?P<max>\d{1,2})\. Reply with one JSON object\."
)
# Defence in depth on the final text: none of these can occur in the allowed vocabulary.
FORBIDDEN = re.compile(r"/|\\|~|@|https?:|\.json|\.py|\bcase-|\bvariant\b|\bexpected\b", re.I)


class Refused(Exception):  # noqa: N818 - a refusal, not a program error
    """A body the relay must not forward. ``category`` is fixed text, never body content."""

    def __init__(self, category: str) -> None:
        super().__init__(category)
        self.category = category


@dataclass(frozen=True)
class Forward:
    """What the relay sends: two fixed-shape texts and the product they belong to."""

    product: str
    instructions: str
    user: str

    def digest(self) -> str:
        return hashlib.sha256((self.instructions + "\0" + self.user).encode()).hexdigest()


def load_candidate() -> ModuleType:
    """The #85 candidate module, imported without leaking its env opt-outs into the caller."""
    name = "p03_codex_candidate"
    if name in sys.modules:
        return sys.modules[name]
    saved = dict(os.environ)
    spec = importlib.util.spec_from_file_location(name, CANDIDATE_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    sys.modules[name] = module
    return module


def public_tasks() -> dict[str, dict[str, Any]]:
    """The two public synthetic task inputs, as the #85 host defines them."""
    agent = str(AGENT)
    if agent not in sys.path:
        sys.path.insert(0, agent)
    from p03agent.host import Product, public_task  # noqa: PLC0415

    return {p.value: public_task(p, "tgt-00000000") for p in Product}


type Issued = list[tuple[str, dict[str, Any]]]


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def vocabulary() -> frozenset[str]:
    """Item and slot IDs the public fixture can display, as the #85 adapter slugs them."""
    seed = json.loads(SEED_FILE.read_text())
    shop = seed["shop"]
    names = [i["name"] for group in ("items", "ambiguous_items") for i in shop[group].values()]
    names += seed["booking"]["slots"] + seed["booking"]["ambiguous_slots"]
    return frozenset(re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-") for n in names)


class Allowlist:
    """Validates one candidate request body and returns the canonical ``Forward``."""

    def __init__(self, model: str) -> None:
        self.model = model
        self.candidate = load_candidate()
        self.instructions = INSTRUCTIONS_FILE.read_text()
        self.vocabulary = vocabulary()
        self.tasks = public_tasks()
        self.public = {
            p: {k: t[k] for k in ("product", "request", "max_actions", "max_elapsed_ms")}
            for p, t in self.tasks.items()
        }

    def expected(self, product: str, history: list[dict[str, Any]]) -> tuple[str, str]:
        config = {"instructions": self.instructions}
        messages = self.candidate.messages(config, self.tasks[product], {"history": history})
        return messages[0]["content"], messages[1]["content"]

    def check(self, raw: bytes, issued: Issued) -> Forward:
        """``issued``: the proposals the relay returned for this case so far, in order."""
        if len(raw) > MAX_BODY_BYTES:
            raise Refused("too_large")
        try:
            body = json.loads(raw)
        except ValueError:
            raise Refused("not_json") from None
        if not isinstance(body, dict) or set(body) != BODY_KEYS:
            raise Refused("body_keys")
        if body["model"] != self.model:
            raise Refused("model")
        messages = body["messages"]
        if (
            not isinstance(messages, list)
            or len(messages) != 2
            or not all(isinstance(m, dict) and set(m) == {"role", "content"} for m in messages)
            or [m["role"] for m in messages] != ["system", "user"]
            or not all(isinstance(m["content"], str) for m in messages)
        ):
            raise Refused("messages_shape")
        system, user = messages[0]["content"], messages[1]["content"]
        match = USER.fullmatch(user)
        if match is None:
            raise Refused("user_shape")
        try:
            task, history = json.loads(match["task"]), json.loads(match["history"])
        except ValueError:
            raise Refused("user_json") from None
        product = next((p for p, t in self.public.items() if t == task), None)
        if product is None:
            raise Refused("task")
        self.check_history(product, history, issued)
        if int(match["used"]) != len(history) or int(match["max"]) != task["max_actions"]:
            raise Refused("counts")
        want_system, want_user = self.expected(product, history)
        if system != want_system:
            raise Refused("system")
        if user != want_user:
            raise Refused("user_canonical")
        if FORBIDDEN.search(user.replace(task["request"], "")):
            raise Refused("forbidden_text")
        return Forward(product, system, user)

    def check_history(self, product: str, history: Any, issued: Issued) -> None:  # noqa: ANN401, C901
        allowed = set(self.tasks[product]["allowed_actions"])
        if not isinstance(history, list) or len(history) > MAX_HISTORY:
            raise Refused("history")
        proposed: Issued = []
        reconciles = 0
        for index, item in enumerate(history, start=1):
            if not isinstance(item, dict) or set(item) != {
                "step",
                "action",
                "args",
                "status",
                "facts",
            }:
                raise Refused("history_item")
            if type(item["step"]) is not int or item["step"] != index:
                raise Refused("history_step")
            action, args, facts = item["action"], item["args"], item["facts"]
            if item["status"] not in STATUSES or not isinstance(args, dict):
                raise Refused("history_action")
            if action == "reconcile":
                reconciles += 1
                operation = args.get("operation_id")
                if set(args) != {"operation_id"} or not isinstance(operation, str):
                    raise Refused("history_args")
                if not OPERATION.fullmatch(operation):
                    raise Refused("history_args")
            elif action in allowed:
                proposed.append((action, args))
            else:
                raise Refused("history_action")
            if not isinstance(facts, dict) or len(facts) > MAX_FACTS:
                raise Refused("history_facts")
            for key, value in facts.items():
                if not self.fact(key, value):
                    raise Refused("history_value")
        # Strict canonical comparison: 2.0 or true never stands in for an issued 2 or 1.
        if canonical(proposed) != canonical(list(issued)):
            raise Refused("history_not_issued")
        if reconciles > len(issued):
            raise Refused("history_reconcile")

    def fact(self, key: object, value: object) -> bool:
        if not isinstance(key, str):
            return False
        if INT_FACT.fullmatch(key):
            return type(value) is int and 0 <= value <= MAX_INT
        if BOOL_FACT.fullmatch(key):
            return type(value) is bool
        if NAME_FACT.fullmatch(key):
            return isinstance(value, str) and value in self.vocabulary
        if key == "cancelled_booking":
            return isinstance(value, str) and BOOKING_FACT.fullmatch(value) is not None
        if key == "effect":
            return isinstance(value, str) and value in EFFECTS
        return False
