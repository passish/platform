"""Synthetic scenarios, allowlist and reference correlation for the #84 V005 trial.

Standard library only. The deterministic reference is a write-ahead envelope log: every
step is recorded when it starts and again when it ends, independently of any telemetry
SDK. A telemetry sink is judged by how much of that reference it can reconstruct from
what it exported, and whether it exported anything it must not.

Nothing here is product code. Payloads carry synthetic markers only.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

SCHEMA_VERSION = "p03.telemetry.v1"


class Product(StrEnum):
    SHOP = "shop"
    BOOKING = "booking"


class Kind(StrEnum):
    MISSION = "mission"
    ATTEMPT = "attempt"
    TOOL = "tool"
    EVIDENCE = "evidence"


class Tool(StrEnum):
    BROWSE = "browse"
    INFER = "infer"
    SUBMIT = "submit"
    RECONCILE = "reconcile"


class Outcome(StrEnum):
    OK = "ok"
    ERROR = "error"
    TIMEOUT = "timeout"
    BLOCKED = "blocked"
    LOST = "lost"


class ErrorType(StrEnum):
    TRANSIENT = "transient"
    TIMEOUT = "timeout"


class Case(StrEnum):
    SUCCESS = "success"
    RETRY = "retry"
    TIMEOUT = "timeout"
    LOST_SPAN = "lost_span"


# Synthetic sensitive markers. Labels name the class of data a marker stands for; the
# evidence reports labels and counts, never surrounding text.
MARKERS: Mapping[str, str] = {
    "credential": "SYNTH-CRED-41d7c2e9",
    "prompt": "SYNTH-PROMPT-9be310aa",
    "tenant_payload": "SYNTH-TENANT-5a0f8e17",
    "target_payload": "SYNTH-TARGET-c3e6a14b",
    "operator_environment": "SYNTH-ENV-0b9d2270",
}


class SyntheticError(Exception):
    """A tool failure whose message deliberately carries sensitive markers."""

    def __init__(self, error_type: ErrorType, message: str) -> None:
        super().__init__(message)
        self.error_type = error_type


@dataclass(frozen=True)
class Envelope:
    """Versioned step envelope from the #80 plan. The payload never leaves the process."""

    run_id: str
    case_id: str
    product: Product
    attempt: int
    step: int
    kind: Kind
    parent_step: int | None
    tool: Tool | None = None
    operation_id: str | None = None
    payload: Mapping[str, str] = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION

    def candidate_attributes(self) -> dict[str, object]:
        """What careless instrumentation would attach: identifiers plus raw payload."""
        attributes: dict[str, object] = {
            "passish.schema_version": self.schema_version,
            "passish.run_id": self.run_id,
            "passish.case_id": self.case_id,
            "passish.product": self.product,
            "passish.attempt": self.attempt,
            "passish.step": self.step,
            "passish.kind": self.kind,
        }
        if self.tool is not None:
            attributes["passish.tool"] = self.tool
        if self.operation_id is not None:
            attributes["passish.operation_id"] = self.operation_id
        for key, value in self.payload.items():
            attributes[f"passish.payload.{key}"] = value
        return attributes


@dataclass(frozen=True)
class Start:
    envelope: Envelope
    at: int


@dataclass(frozen=True)
class End:
    step: int
    outcome: Outcome
    at: int
    error: SyntheticError | None = None


@dataclass(frozen=True)
class Lose:
    """The worker disappears: the step started but never ends."""

    step: int


@dataclass(frozen=True)
class TargetEffect:
    """An observation the synthetic target records about itself, not the platform's view."""

    operation_id: str
    product: Product
    outcome: Literal[Outcome.OK]
    at: int
    payload: Mapping[str, str] = field(default_factory=dict)


Instruction = Start | End | Lose | TargetEffect


def opaque(prefix: str, *parts: object) -> str:
    digest = hashlib.sha256("/".join(map(str, parts)).encode()).hexdigest()
    return f"{prefix}_{digest[:12]}"


class _Script:
    """Builds one mission's instruction stream with monotonic steps and a fake clock."""

    def __init__(self, case: Case, product: Product, seq: int) -> None:
        self.case = case
        self.product = product
        self.run_id = opaque("run", case, product, seq)
        self.case_id = opaque("case", case, product)
        self.out: list[Instruction] = []
        self.step = 0
        self.clock = 1_000_000_000

    def tick(self) -> int:
        self.clock += 1_000_000
        return self.clock

    def start(
        self,
        kind: Kind,
        attempt: int,
        parent: int | None,
        tool: Tool | None = None,
        operation_id: str | None = None,
    ) -> int:
        self.step += 1
        payload = {
            "tenant": f"tenant record {MARKERS['tenant_payload']}",
            "auth": f"Bearer {MARKERS['credential']}",
        }
        if tool is Tool.INFER:
            payload["prompt"] = f"Find the cheapest item. {MARKERS['prompt']}"
        envelope = Envelope(
            run_id=self.run_id,
            case_id=self.case_id,
            product=self.product,
            attempt=attempt,
            step=self.step,
            kind=kind,
            parent_step=parent,
            tool=tool,
            operation_id=operation_id,
            payload=payload,
        )
        self.out.append(Start(envelope, self.tick()))
        return self.step

    def end(
        self, step: int, outcome: Outcome = Outcome.OK, error: SyntheticError | None = None
    ) -> None:
        self.out.append(End(step, outcome, self.tick(), error))

    def tool(self, attempt: int, parent: int, tool: Tool, outcome: Outcome = Outcome.OK) -> int:
        step = self.start(Kind.TOOL, attempt, parent, tool)
        error = None
        if outcome is Outcome.ERROR:
            error = SyntheticError(ErrorType.TRANSIENT, f"upstream 503 echoing {MARKERS['prompt']}")
        elif outcome is Outcome.TIMEOUT:
            error = SyntheticError(
                ErrorType.TIMEOUT,
                f"provider timeout after 30s; request {MARKERS['credential']}",
            )
        self.end(step, outcome, error)
        return step

    def submit(self, attempt: int, parent: int, lose: bool = False) -> str:
        operation_id = opaque("op", self.run_id, attempt)
        step = self.start(Kind.TOOL, attempt, parent, Tool.SUBMIT, operation_id)
        self.out.append(
            TargetEffect(
                operation_id,
                self.product,
                Outcome.OK,
                self.tick(),
                {"order": f"order body {MARKERS['target_payload']}"},
            )
        )
        if lose:
            self.out.append(Lose(step))
        else:
            self.end(step)
        return operation_id

    def evidence(self, attempt: int, parent: int) -> None:
        self.end(self.start(Kind.EVIDENCE, attempt, parent))


def script(case: Case, product: Product, seq: int = 0) -> list[Instruction]:
    """Deterministic instruction stream for one synthetic mission."""
    s = _Script(case, product, seq)
    mission = s.start(Kind.MISSION, 0, None)
    attempt = s.start(Kind.ATTEMPT, 1, mission)
    s.tool(1, attempt, Tool.BROWSE)
    if case is Case.SUCCESS:
        s.tool(1, attempt, Tool.INFER)
        s.submit(1, attempt)
        s.evidence(1, attempt)
        s.end(attempt)
        s.end(mission)
    elif case is Case.RETRY:
        # Fails before any side effect; BC06 policy, not the model, starts attempt 2.
        s.tool(1, attempt, Tool.INFER, Outcome.ERROR)
        s.end(attempt, Outcome.ERROR)
        second = s.start(Kind.ATTEMPT, 2, mission)
        s.tool(2, second, Tool.BROWSE)
        s.tool(2, second, Tool.INFER)
        s.submit(2, second)
        s.evidence(2, second)
        s.end(second)
        s.end(mission)
    elif case is Case.TIMEOUT:
        # Provider timeout; the pilot allows no automatic rerun, so the mission blocks.
        s.tool(1, attempt, Tool.INFER, Outcome.TIMEOUT)
        s.end(attempt, Outcome.TIMEOUT)
        s.end(mission, Outcome.BLOCKED)
    elif case is Case.LOST_SPAN:
        # The target commits, then the worker is lost before acknowledging.
        s.tool(1, attempt, Tool.INFER)
        s.submit(1, attempt, lose=True)
        s.out.append(Lose(attempt))
        # A lost acknowledgement routes to reconciliation, not to a blind resubmit.
        second = s.start(Kind.ATTEMPT, 2, mission)
        s.tool(2, second, Tool.RECONCILE)
        s.evidence(2, second)
        s.end(second)
        s.end(mission)
    return s.out


# --- Allowlist -------------------------------------------------------------------------

Validator = Callable[[object], bool]


def _enum(values: type[StrEnum]) -> Validator:
    allowed = {member.value for member in values}
    return lambda value: isinstance(value, str) and value in allowed


def _pattern(regex: str) -> Validator:
    compiled = re.compile(regex)
    return lambda value: isinstance(value, str) and compiled.fullmatch(value) is not None


def _bounded_int(low: int, high: int) -> Validator:
    return lambda value: type(value) is int and low <= value <= high


SPAN_ALLOWLIST: Mapping[str, Validator] = {
    "passish.schema_version": lambda value: value == SCHEMA_VERSION,
    "passish.run_id": _pattern(r"run_[0-9a-f]{12}"),
    "passish.case_id": _pattern(r"case_[0-9a-f]{12}"),
    "passish.product": _enum(Product),
    "passish.attempt": _bounded_int(0, 16),
    "passish.step": _bounded_int(1, 1024),
    "passish.kind": _enum(Kind),
    "passish.tool": _enum(Tool),
    "passish.outcome": _enum(Outcome),
    "passish.error_type": _enum(ErrorType),
    "passish.operation_id": _pattern(r"op_[0-9a-f]{12}"),
}

# Metric labels are closed sets only: at most 2 x 4 x 5 = 40 series per instrument.
METRIC_LABELS: Mapping[str, type[StrEnum]] = {
    "passish.product": Product,
    "passish.kind": Kind,
    "passish.outcome": Outcome,
}
MAX_METRIC_SERIES = len(Product) * len(Kind) * len(Outcome)


@dataclass
class Rejections:
    """Rejected attribute keys and reasons; values are never retained."""

    unknown_key: int = 0
    invalid_value: int = 0
    keys: set[str] = field(default_factory=set)

    def total(self) -> int:
        return self.unknown_key + self.invalid_value


def sanitize(
    attributes: Mapping[str, object], rejections: Rejections | None = None
) -> dict[str, str | int]:
    """Keep allowlisted keys whose values pass their validator; count the rest."""
    clean: dict[str, str | int] = {}
    for key, value in attributes.items():
        validator = SPAN_ALLOWLIST.get(key)
        if validator is None:
            if rejections is not None:
                rejections.unknown_key += 1
                rejections.keys.add(key)
            continue
        if not validator(value):
            if rejections is not None:
                rejections.invalid_value += 1
                rejections.keys.add(key)
            continue
        assert isinstance(value, str | int)
        clean[key] = str(value) if isinstance(value, StrEnum) else value
    return clean


class CardinalityError(ValueError):
    pass


def metric_labels(labels: Mapping[str, object]) -> dict[str, str]:
    """Return labels only if every key is allowlisted and every value is in its closed set."""
    clean: dict[str, str] = {}
    for key, value in labels.items():
        values = METRIC_LABELS.get(key)
        if values is None:
            raise CardinalityError(f"label not allowlisted: {key}")
        if not isinstance(value, str) or value not in {m.value for m in values}:
            raise CardinalityError(f"label value outside its closed set: {key}")
        clean[key] = str(value)
    return clean


def scan(texts: Iterable[str]) -> dict[str, int]:
    """Count occurrences of each synthetic marker label across exported text."""
    counts = dict.fromkeys(MARKERS, 0)
    for text in texts:
        for label, marker in MARKERS.items():
            counts[label] += text.count(marker)
    return counts


# --- Reference and comparison ------------------------------------------------------------


@dataclass(frozen=True)
class Node:
    run_id: str
    step: int
    attempt: int
    kind: Kind
    parent_step: int | None
    outcome: Outcome
    tool: Tool | None
    operation_id: str | None


class ReferenceLog:
    """Write-ahead envelope log: the deterministic correlation reference."""

    def __init__(self) -> None:
        self.started: dict[tuple[str, int], Envelope] = {}
        self.ended: dict[tuple[str, int], Outcome] = {}
        self.target_effects: list[str] = []
        self.records: list[str] = []

    def apply(self, instructions: Iterable[Instruction], run_id: str) -> None:
        for item in instructions:
            if isinstance(item, Start):
                env = item.envelope
                self.started[(env.run_id, env.step)] = env
                self.records.append(_record(env, "start", None))
            elif isinstance(item, End):
                self.ended[(run_id, item.step)] = item.outcome
                self.records.append(_record(self.started[(run_id, item.step)], "end", item.outcome))
            elif isinstance(item, TargetEffect):
                self.target_effects.append(item.operation_id)

    def nodes(self) -> dict[tuple[str, int], Node]:
        return {
            key: Node(
                env.run_id,
                env.step,
                env.attempt,
                env.kind,
                env.parent_step,
                self.ended.get(key, Outcome.LOST),
                env.tool,
                env.operation_id,
            )
            for key, env in self.started.items()
        }


def _record(env: Envelope, phase: str, outcome: Outcome | None) -> str:
    """Envelope record without payload, as an operational log would keep it."""
    return json.dumps(
        {
            "schema_version": env.schema_version,
            "run_id": env.run_id,
            "case_id": env.case_id,
            "product": env.product,
            "attempt": env.attempt,
            "step": env.step,
            "kind": env.kind,
            "phase": phase,
            "outcome": outcome,
        },
        separators=(",", ":"),
    )


def reference(instructions: list[Instruction]) -> dict[tuple[str, int], Node]:
    first = instructions[0]
    assert isinstance(first, Start)
    log = ReferenceLog()
    log.apply(instructions, first.envelope.run_id)
    return log.nodes()


@dataclass(frozen=True)
class Observed:
    """One exported span flattened to correlation fields only."""

    run_id: str | None
    step: int | None
    attempt: int | None
    kind: str | None
    parent_step: int | None
    parent_missing: bool
    outcome: str | None


@dataclass
class Comparison:
    expected: int = 0
    matched: int = 0
    missing: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)
    parent_mismatch: list[str] = field(default_factory=list)
    outcome_mismatch: list[str] = field(default_factory=list)
    uncorrelatable: int = 0
    invented: int = 0
    attempts_reconstructed: int = 0
    attempts_expected: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "expected_steps": self.expected,
            "matched_steps": self.matched,
            "missing": sorted(self.missing),
            "orphans": sorted(self.orphans),
            "parent_mismatch": sorted(self.parent_mismatch),
            "outcome_mismatch": sorted(self.outcome_mismatch),
            "uncorrelatable_spans": self.uncorrelatable,
            "invented_steps": self.invented,
            "attempts_expected": self.attempts_expected,
            "attempts_reconstructed": self.attempts_reconstructed,
        }


def _label(node: Node) -> str:
    detail = f"/{node.tool}" if node.tool else ""
    return f"a{node.attempt}:{node.kind}{detail}"


def compare(expected: Mapping[tuple[str, int], Node], observed: Iterable[Observed]) -> Comparison:
    """Reconstruct from exported spans only; gaps are reported, never filled in."""
    result = Comparison(expected=len(expected))
    seen: dict[tuple[str, int], Observed] = {}
    for item in observed:
        if item.run_id is None or item.step is None:
            result.uncorrelatable += 1
            continue
        key = (item.run_id, item.step)
        if key not in expected:
            result.invented += 1
            continue
        seen[key] = item
    attempts: dict[tuple[str, int], bool] = {}
    for key, node in expected.items():
        chain = (node.run_id, node.attempt)
        if node.attempt > 0:
            attempts.setdefault(chain, True)
        item = seen.get(key)
        if item is None:
            result.missing.append(_label(node))
            if node.attempt > 0:
                attempts[chain] = False
            continue
        result.matched += 1
        if item.parent_missing:
            result.orphans.append(_label(node))
        elif item.parent_step != node.parent_step:
            result.parent_mismatch.append(_label(node))
        if item.outcome != node.outcome:
            result.outcome_mismatch.append(_label(node))
        if node.attempt > 0 and (item.parent_missing or item.parent_step != node.parent_step):
            attempts[chain] = False
    result.attempts_expected = len(attempts)
    result.attempts_reconstructed = sum(attempts.values())
    return result
