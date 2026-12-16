"""Wire contract p03.runner.v1: validate replay input and encode output envelopes.

Validation order is part of the contract so that every implementation reports the same
first error: object type, smallest unknown key, missing keys in declared order, then
values in declared order. Header fields precede sequence checks, which precede payload.
"""

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .domain import (
    ACTIONS,
    GOAL_PRODUCT,
    FactValue,
    Goal,
    Observation,
    Product,
    Status,
    Task,
)
from .run import ActionEvent, DecisionEvent, Event

SCHEMA_VERSION = "p03.runner.v2"
MAX_INPUT_BYTES = 65_536
MAX_ENVELOPES = 64
MAX_ATTEMPT = 10
MAX_STEP = 1_000
MAX_ACTIONS = 30
MAX_ELAPSED_MS = 120_000
MAX_ALLOWED_ACTIONS = 8
MAX_FACTS = 8
MAX_FACT_INT = 1_000_000
MAX_DEPTH = 16

_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_FACT_KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")
_I64_MIN, _U64_MAX = -(2**63), 2**64 - 1

ENVELOPE_FIELDS = ("schema_version", "run_id", "case_id", "product", "attempt", "step", "kind")
TASK_FIELDS = ("goal", "target", "allowed_actions", "max_actions", "max_elapsed_ms")
OBSERVATION_FIELDS = ("status", "elapsed_ms", "facts")
HEADER_MATCH = ("run_id", "case_id", "product", "attempt")


class Kind(StrEnum):
    TASK = "task"
    OBSERVATION = "observation"
    ACTION = "action"
    DECISION = "decision"
    OUTCOME = "outcome"


class Code(StrEnum):
    TOO_LARGE = "too_large"
    JSON = "json"
    TYPE = "type"
    UNKNOWN_FIELD = "unknown_field"
    MISSING_FIELD = "missing_field"
    SCHEMA_VERSION = "schema_version"
    VALUE = "value"
    SEQUENCE = "sequence"
    MISMATCH = "mismatch"
    TOO_MANY = "too_many"


class ContractError(Exception):
    def __init__(self, code: Code, index: int | None = None, field: str | None = None) -> None:
        super().__init__(code)
        self.code, self.index, self.field = code, index, field

    def encode(self) -> str:
        return _line({"error": {"code": self.code, "field": self.field, "index": self.index}})


@dataclass(frozen=True, slots=True)
class Header:
    run_id: str
    case_id: str
    product: Product
    attempt: int


@dataclass(frozen=True, slots=True)
class Replay:
    header: Header
    task: Task
    observations: Mapping[int, Observation]


class _NotInteger:
    """An integer literal that a 64-bit JSON reader would treat as a float.

    This covers -0 and literals outside the signed or unsigned 64-bit range.
    """


def _parse_int(text: str) -> int | _NotInteger:
    value = int(text)
    if text.startswith("-") and value == 0:
        return _NotInteger()
    if _I64_MIN <= value <= _U64_MAX:
        return value
    if math.isinf(float(text)):
        raise ValueError("number out of range")
    return _NotInteger()


def _well_formed(document: object) -> bool:
    """Reject nesting beyond MAX_DEPTH and strings that are not Unicode scalar values."""
    stack: list[tuple[object, int]] = [(document, 1)]
    while stack:
        value, depth = stack.pop()
        if type(value) is str:
            if not value.isascii():
                try:
                    value.encode("utf-8")
                except UnicodeEncodeError:
                    return False
        elif type(value) is list or type(value) is dict:
            if depth > MAX_DEPTH:
                return False
            children = [*value, *value.values()] if type(value) is dict else value
            stack.extend((child, depth + 1) for child in children)
    return True


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate keys after unescaping, at any depth, so no value silently wins."""
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("duplicate object key")
    return document


def _reject_constant(text: str) -> None:
    raise ValueError(f"non-standard constant {text}")


def _object(raw: object, fields: Sequence[str], index: int | None, prefix: str) -> dict[str, Any]:
    if type(raw) is not dict:
        raise ContractError(Code.TYPE, index, prefix.rstrip(".") or None)
    unknown = sorted(set(raw) - set(fields))
    if unknown:
        raise ContractError(Code.UNKNOWN_FIELD, index, prefix + unknown[0])
    for name in fields:
        if name not in raw:
            raise ContractError(Code.MISSING_FIELD, index, prefix + name)
    return raw


def _string(value: object, index: int, field: str) -> str:
    if type(value) is not str:
        raise ContractError(Code.TYPE, index, field)
    return value


def _identifier(value: object, index: int, field: str) -> str:
    text = _string(value, index, field)
    if not _ID.fullmatch(text):
        raise ContractError(Code.VALUE, index, field)
    return text


def _integer(value: object, index: int, field: str, low: int, high: int) -> int:
    if type(value) is not int:
        raise ContractError(Code.TYPE, index, field)
    if not low <= value <= high:
        raise ContractError(Code.VALUE, index, field)
    return value


def _member[E: StrEnum](enum: type[E], value: object, index: int, field: str) -> E:
    text = _string(value, index, field)
    try:
        return enum(text)
    except ValueError:
        raise ContractError(Code.VALUE, index, field) from None


def _task(raw: object, index: int, product: Product) -> Task:
    payload = _object(raw, TASK_FIELDS, index, "payload.")
    goal = _member(Goal, payload["goal"], index, "payload.goal")
    if GOAL_PRODUCT[goal] is not product:
        raise ContractError(Code.MISMATCH, index, "payload.goal")
    target = _identifier(payload["target"], index, "payload.target")
    allowed = payload["allowed_actions"]
    field = "payload.allowed_actions"
    if type(allowed) is not list:
        raise ContractError(Code.TYPE, index, field)
    if not 1 <= len(allowed) <= MAX_ALLOWED_ACTIONS:
        raise ContractError(Code.VALUE, index, field)
    actions: list[str] = []
    for item in allowed:
        action = _string(item, index, field)
        if action not in ACTIONS[product] or action in actions:
            raise ContractError(Code.VALUE, index, field)
        actions.append(action)
    max_actions = _integer(payload["max_actions"], index, "payload.max_actions", 1, MAX_ACTIONS)
    max_elapsed = _integer(
        payload["max_elapsed_ms"], index, "payload.max_elapsed_ms", 1, MAX_ELAPSED_MS
    )
    return Task(product, goal, target, tuple(actions), max_actions, max_elapsed)


def _fact(value: object, index: int, field: str) -> FactValue:
    if type(value) is bool:
        return value
    if type(value) is int:
        return _integer(value, index, field, 0, MAX_FACT_INT)
    if type(value) is str:
        return _identifier(value, index, field)
    raise ContractError(Code.TYPE, index, field)


def _observation(raw: object, index: int) -> Observation:
    payload = _object(raw, OBSERVATION_FIELDS, index, "payload.")
    status = _member(Status, payload["status"], index, "payload.status")
    elapsed = _integer(payload["elapsed_ms"], index, "payload.elapsed_ms", 0, MAX_ELAPSED_MS)
    facts_raw = payload["facts"]
    if type(facts_raw) is not dict:
        raise ContractError(Code.TYPE, index, "payload.facts")
    if len(facts_raw) > MAX_FACTS:
        raise ContractError(Code.TOO_MANY, index, "payload.facts")
    facts: dict[str, FactValue] = {}
    for key in sorted(facts_raw):
        if not _FACT_KEY.fullmatch(key):
            raise ContractError(Code.VALUE, index, "payload.facts")
        facts[key] = _fact(facts_raw[key], index, f"payload.facts.{key}")
    return Observation(status, elapsed, facts)


def parse(data: bytes) -> Replay:
    if len(data) > MAX_INPUT_BYTES:
        raise ContractError(Code.TOO_LARGE)
    try:
        document = json.loads(
            data.decode("utf-8"),
            parse_int=_parse_int,
            parse_constant=_reject_constant,
            object_pairs_hook=_unique_object,
        )
    except (ValueError, RecursionError):
        raise ContractError(Code.JSON) from None
    if not _well_formed(document):
        raise ContractError(Code.JSON)
    if type(document) is not list:
        raise ContractError(Code.TYPE)
    if not document:
        raise ContractError(Code.SEQUENCE)
    if len(document) > MAX_ENVELOPES:
        raise ContractError(Code.TOO_MANY)
    first: dict[str, Any] = {}
    header: Header | None = None
    task: Task | None = None
    observations: dict[int, Observation] = {}
    previous = -1
    for index, raw in enumerate(document):
        envelope = _object(raw, (*ENVELOPE_FIELDS, "payload"), index, "")
        version = _string(envelope["schema_version"], index, "schema_version")
        if version != SCHEMA_VERSION:
            raise ContractError(Code.SCHEMA_VERSION, index, "schema_version")
        values = {
            "run_id": _identifier(envelope["run_id"], index, "run_id"),
            "case_id": _identifier(envelope["case_id"], index, "case_id"),
            "product": _member(Product, envelope["product"], index, "product"),
            "attempt": _integer(envelope["attempt"], index, "attempt", 1, MAX_ATTEMPT),
        }
        step = _integer(envelope["step"], index, "step", 0, MAX_STEP)
        kind = _member(Kind, envelope["kind"], index, "kind")
        if kind not in (Kind.TASK, Kind.OBSERVATION):
            raise ContractError(Code.VALUE, index, "kind")
        if index == 0:
            if kind is not Kind.TASK or step != 0:
                raise ContractError(Code.SEQUENCE, index, "step" if kind is Kind.TASK else "kind")
            first = values
        else:
            if kind is not Kind.OBSERVATION:
                raise ContractError(Code.SEQUENCE, index, "kind")
            if step <= previous:
                raise ContractError(Code.SEQUENCE, index, "step")
            for name in HEADER_MATCH:
                if values[name] != first[name]:
                    raise ContractError(Code.MISMATCH, index, name)
        previous = step
        if kind is Kind.TASK:
            header = Header(**values)
            task = _task(envelope["payload"], index, header.product)
        else:
            observations[step] = _observation(envelope["payload"], index)
    assert header is not None and task is not None
    return Replay(header, task, observations)


def _line(value: Mapping[str, Any]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"


def encode(header: Header, events: Sequence[Event]) -> str:
    lines: list[str] = []
    for event in events:
        if isinstance(event, ActionEvent):
            kind, payload = (
                Kind.ACTION,
                {
                    "action": event.proposal.action,
                    "args": dict(event.proposal.args),
                    "effect": event.effect,
                    "operation_id": event.operation_id,
                    "target": event.proposal.target,
                },
            )
        elif isinstance(event, DecisionEvent):
            kind, payload = (
                Kind.DECISION,
                {
                    "actions_remaining": event.actions_remaining,
                    "reason": event.denial,
                    "verdict": "allowed" if event.denial is None else "denied",
                },
            )
        else:
            kind, payload = (
                Kind.OUTCOME,
                {
                    "actions_used": event.actions_used,
                    "committed_operations": list(event.committed),
                    "elapsed_ms": event.elapsed_ms,
                    "pending_operation": event.pending,
                    "reason": event.reason,
                    "status": event.stop,
                    "unused_observations": event.unused_observations,
                },
            )
        lines.append(
            _line(
                {
                    "attempt": header.attempt,
                    "case_id": header.case_id,
                    "kind": kind,
                    "payload": payload,
                    "product": header.product,
                    "run_id": header.run_id,
                    "schema_version": SCHEMA_VERSION,
                    "step": event.step,
                }
            )
        )
    return "".join(lines)
