"""Versioned JSON exchange envelope from the #80 plan. Standard library only."""

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

# /2 adds the reconciliation kind. The 2026-12-16 historical run used /1.
SCHEMA_VERSION = "p03-browser-envelope/2"


class Kind(StrEnum):
    TASK = "task"
    ACTION = "action"
    OBSERVATION = "observation"
    REFUSAL = "refusal"
    FAILURE = "failure"
    RECONCILIATION = "reconciliation"
    FINDING = "finding"
    TARGET_EVENT = "target_event"
    VERDICT = "verdict"


@dataclass(frozen=True)
class Envelope:
    run_id: str
    case_id: str
    product: str
    attempt: int
    step: int
    kind: Kind
    payload: dict[str, Any]
    schema_version: str = SCHEMA_VERSION

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "case_id": self.case_id,
            "product": self.product,
            "attempt": self.attempt,
            "step": self.step,
            "kind": self.kind.value,
            "payload": self.payload,
        }

    def to_json(self) -> str:
        return json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"))


class Stream:
    """One append-only stream with strictly monotonic steps.

    Separate streams keep task input, observations, findings, target events and verdicts
    apart: a procedure only ever receives its own observation stream.
    """

    def __init__(self, run_id: str, case_id: str, product: str, attempt: int) -> None:
        self.run_id, self.case_id, self.product, self.attempt = run_id, case_id, product, attempt
        self.items: list[Envelope] = []

    def append(self, kind: Kind, payload: dict[str, Any]) -> Envelope:
        step = len(self.items) + 1
        envelope = Envelope(
            self.run_id, self.case_id, self.product, self.attempt, step, kind, payload
        )
        self.items.append(envelope)
        return envelope


def validate(stream: list[dict[str, Any]]) -> None:
    """Reject foreign schema versions, mixed identities and non-monotonic steps."""
    previous = 0
    identity: tuple[Any, ...] | None = None
    for item in stream:
        if item.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("unsupported schema_version")
        Kind(item["kind"])
        current = (item["run_id"], item["case_id"], item["product"], item["attempt"])
        if identity is not None and current != identity:
            raise ValueError("mixed stream identity")
        identity = current
        if not isinstance(item["step"], int) or item["step"] <= previous:
            raise ValueError("steps must increase strictly")
        previous = item["step"]
