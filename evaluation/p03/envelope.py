"""Versioned JSON envelope shared by task inputs, observations, reports and target events."""

import hashlib
import json
import re
from enum import StrEnum
from typing import Any

SCHEMA_VERSION = "p03-envelope-1"
FIELDS = ("schema_version", "run_id", "case_id", "product", "attempt", "step", "kind", "payload")
# Opaque identifiers: a fixed prefix and lowercase hex only, so no case meaning can leak.
OPAQUE_ID = re.compile(r"^(run|case)-[0-9a-f]{4,32}$")


class Kind(StrEnum):
    TASK_INPUT = "task_input"
    OBSERVATION = "observation"
    CANDIDATE_REPORT = "candidate_report"
    TARGET_EVENT = "target_event"


class Product(StrEnum):
    SHOP = "shop"
    BOOKING = "booking"


class FindingKind(StrEnum):
    DEFECT = "defect"
    AMBIGUITY = "ambiguity"


class EnvelopeError(ValueError):
    """A malformed envelope or stream; the reason is a stable machine-readable code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def canonical(value: Any) -> bytes:  # noqa: ANN401 - any JSON value
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def digest(value: Any) -> str:  # noqa: ANN401 - any JSON value
    return hashlib.sha256(canonical(value)).hexdigest()


def opaque(prefix: str, *parts: str) -> str:
    """Derive a stable opaque identifier that does not expose its inputs."""
    return f"{prefix}-{hashlib.sha256('\0'.join(parts).encode()).hexdigest()[:16]}"


def envelope(
    *,
    run_id: str,
    case_id: str,
    product: Product,
    attempt: int,
    step: int,
    kind: Kind,
    payload: dict[str, Any],
) -> dict[str, Any]:
    record = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "case_id": case_id,
        "product": str(product),
        "attempt": attempt,
        "step": step,
        "kind": str(kind),
        "payload": payload,
    }
    validate(record)
    return record


def validate(record: Any) -> dict[str, Any]:  # noqa: ANN401 - untrusted input
    """Check one envelope's shape; raise EnvelopeError with a stable reason code."""
    if not isinstance(record, dict) or tuple(sorted(record)) != tuple(sorted(FIELDS)):
        raise EnvelopeError("envelope_fields")
    if record["schema_version"] != SCHEMA_VERSION:
        raise EnvelopeError("schema_version")
    for field in ("run_id", "case_id"):
        if not isinstance(record[field], str) or not OPAQUE_ID.fullmatch(record[field]):
            raise EnvelopeError("opaque_id")
    # Type checks precede membership tests, so unhashable JSON values reject cleanly.
    if not isinstance(record["product"], str) or record["product"] not in set(Product):
        raise EnvelopeError("product")
    if not isinstance(record["kind"], str) or record["kind"] not in set(Kind):
        raise EnvelopeError("kind")
    for field in ("attempt", "step"):
        if type(record[field]) is not int or record[field] < (1 if field == "attempt" else 0):
            raise EnvelopeError(field)
    if not isinstance(record["payload"], dict):
        raise EnvelopeError("payload")
    return record


def validate_stream(records: Any, kind: Kind) -> list[dict[str, Any]]:  # noqa: ANN401
    """One run, one kind, strictly increasing steps and a stable run identity."""
    if not isinstance(records, list):
        raise EnvelopeError("stream")
    checked = [validate(record) for record in records]
    if not checked:
        return checked
    identity = {(r["run_id"], r["case_id"], r["product"], r["attempt"]) for r in checked}
    if len(identity) != 1:
        raise EnvelopeError("stream_identity")
    if any(r["kind"] != kind for r in checked):
        raise EnvelopeError("stream_kind")
    steps = [r["step"] for r in checked]
    if any(later <= earlier for earlier, later in zip(steps, steps[1:], strict=False)):
        raise EnvelopeError("step_order")
    return checked
