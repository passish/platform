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
  observation history, whose items carry only a step, a permitted action, arguments, a
  runner status and v2 facts (closed keys, booleans, bounded integers and lowercase IDs).

Paths, page text, evaluator data, case labels, user or repository data cannot be
expressed in that vocabulary, so they cannot reach the provider through this module.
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

MAX_BODY_BYTES = 64 * 1024
MAX_HISTORY = 30
MAX_FACTS = 8
MAX_INT = 1_000_000
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")
STATUSES = frozenset({"ok", "rejected", "unacknowledged", "ambiguous", "cancelled"})
# Runner argument names per action; ``reconcile`` is proposed by the runner, not the model.
ARGS = {
    "open_catalog": frozenset(),
    "add_item": frozenset({"item", "quantity"}),
    "checkout": frozenset(),
    "read_inventory": frozenset(),
    "read_availability": frozenset(),
    "reserve": frozenset({"slot"}),
    "cancel": frozenset({"slot"}),
    "reconcile": frozenset({"operation_id"}),
}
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


class Allowlist:
    """Validates one candidate request body and returns the canonical ``Forward``."""

    def __init__(self, model: str) -> None:
        self.model = model
        self.candidate = load_candidate()
        self.instructions = INSTRUCTIONS_FILE.read_text()
        self.tasks = public_tasks()
        self.public = {
            p: {k: t[k] for k in ("product", "request", "max_actions", "max_elapsed_ms")}
            for p, t in self.tasks.items()
        }

    def expected(self, product: str, history: list[dict[str, Any]]) -> tuple[str, str]:
        config = {"instructions": self.instructions}
        messages = self.candidate.messages(config, self.tasks[product], {"history": history})
        return messages[0]["content"], messages[1]["content"]

    def check(self, raw: bytes) -> Forward:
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
        self.check_history(product, history)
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

    def check_history(self, product: str, history: Any) -> None:  # noqa: ANN401
        allowed = set(self.tasks[product]["allowed_actions"]) | {"reconcile"}
        if not isinstance(history, list) or len(history) > MAX_HISTORY:
            raise Refused("history")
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
            if item["action"] not in allowed or item["status"] not in STATUSES:
                raise Refused("history_action")
            args, facts = item["args"], item["facts"]
            if not isinstance(args, dict) or not set(args) <= ARGS[item["action"]]:
                raise Refused("history_args")
            if not isinstance(facts, dict) or len(facts) > MAX_FACTS:
                raise Refused("history_facts")
            for key, value in [*args.items(), *facts.items()]:
                if not isinstance(key, str) or not KEY.fullmatch(key) or not scalar(value):
                    raise Refused("history_value")


def scalar(value: object) -> bool:
    if isinstance(value, bool):
        return True
    if isinstance(value, int):
        return 0 <= value <= MAX_INT
    return isinstance(value, str) and ID.fullmatch(value) is not None
