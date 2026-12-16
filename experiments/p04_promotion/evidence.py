"""Evaluator-owned, sealed replay evidence for verified promotion (#119).

The evaluator receives an ``Order`` before a replay: the exact candidate procedure, its
scope, the demonstrated role, the fresh dataset and the decision pins it was planned
with. An ``Observer`` wraps the target port and records what the target itself
reported on every reset (signed-in role and release). ``attest`` combines the frozen
#111 ``verify`` checks with these observations and returns an ``EvidenceRecord`` whose
role, dataset and release are observed values, not the replayer's claims.

A ``Ledger`` stores each record once as canonical JSON with a SHA-256 seal and returns
a fresh parsed copy on every read after checking the seal. Records are append-only;
a second record for the same run is refused. The ledger is in-memory: the seal detects
an edit of the stored document, but not an attacker who can rewrite document and seal
together. This module does not import the learner, the replayer or the targets.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from experiments.p04_discovery.port import Application, Locator, Observation, Profile
from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Procedure
from experiments.p04_replay.evaluation.expectations import EXPECTATIONS, Expectation
from experiments.p04_replay.evaluation.recorder import Event, Snapshot
from experiments.p04_replay.evaluation.verifier import verify
from experiments.p04_replay.plan import digest

__all__ = [
    "EvidenceRecord",
    "Ledger",
    "Observer",
    "Order",
    "Seen",
    "Verdict",
    "attest",
    "record_from_document",
    "record_to_document",
]

SCHEMA = "p04-promotion-evidence-1"
ROW_SLOT_PREFIX = "row:{"


class Verdict(StrEnum):
    VERIFIED = "verified"
    REGRESSION = "regression"
    AUTOMATION = "automation"
    REFUSED = "refused"
    DISPUTED = "disputed"


@dataclass(frozen=True, slots=True)
class Order:
    """What the evaluator was asked to witness, fixed before the replay starts."""

    scope: Scope
    procedure: Procedure
    role: str
    dataset: str
    pins: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class Seen:
    """One reset as the target reported it to the evaluator."""

    dataset: str
    requested_role: str
    role: str
    release: str


class Observer:
    """Evaluator-owned port wrapper; the replayer cannot read what it records."""

    def __init__(self, app: Application) -> None:
        self._app = app
        self.seen: list[Seen] = []

    def profile(self) -> Profile:
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        observation = self._app.reset(dataset=dataset, role=role)
        self.seen.append(Seen(dataset, role, observation.role, observation.release))
        return observation

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        return self._app.act(locator, inputs)

    def mark(self) -> int:
        return len(self.seen)

    def since(self, mark: int) -> tuple[Seen, ...]:
        return tuple(self.seen[mark:])


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    """Immutable evaluator verdict for one run. Role, dataset and release are observed."""

    run: str
    scope: Scope
    procedure: str
    revision: int
    digest: str
    role: str
    dataset: str
    release: str
    pins: tuple[tuple[str, int], ...]
    status: str
    failed_step: int | None
    verdict: Verdict
    checks: tuple[tuple[str, bool], ...]
    initial: str
    problems: tuple[str, ...]

    def check(self, name: str) -> bool:
        return dict(self.checks).get(name) is True


def _conformance(procedure: Procedure, events: Sequence[Event]) -> bool:
    """Every delivered locator is the order's step locator, in step order."""
    sent = [e.locator for e in events if e.kind == "act" and not e.raised]
    if len(sent) > len(procedure.steps):
        return False
    for locator, step in zip(sent, procedure.steps, strict=False):
        if step.locator.startswith(ROW_SLOT_PREFIX):
            if not locator.startswith("row:"):
                return False
        elif locator != step.locator:
            return False
    return True


def _pins(value: object) -> tuple[tuple[str, int], ...]:
    if not isinstance(value, Mapping):
        return ()
    found: list[tuple[str, int]] = []
    for key, revision in value.items():
        if not isinstance(key, str) or type(revision) is not int:
            return ()
        found.append((key, revision))
    return tuple(sorted(found))


def attest(
    order: Order,
    claim: Mapping[str, object],
    events: Sequence[Event],
    seen: Sequence[Seen],
    references: Mapping[str, Snapshot],
    expectations: Mapping[str, Expectation] = EXPECTATIONS,
) -> EvidenceRecord:
    """Verify one run record against the order and the evaluator's own observations."""
    base = verify(claim, events, references, expectations)
    checks = dict(base.checks)
    problems = list(base.problems)
    expected = digest(order.procedure)
    roles = {s.role for s in seen} | {s.requested_role for s in seen}
    releases = {s.release for s in seen}
    datasets = {s.dataset for s in seen}
    refused = str(claim.get("status")) == "refused"
    observed_role = next(iter(roles)) if len(roles) == 1 else ""
    observed_release = next(iter(releases)) if len(releases) == 1 else ""
    observed_dataset = next(iter(datasets)) if len(datasets) == 1 else ""
    checks["order"] = (
        claim.get("digest") == expected
        and type(claim.get("revision")) is int
        and claim.get("revision") == order.procedure.revision
        and claim.get("procedure") == order.procedure.key
        and claim.get("dataset") == order.dataset
        and claim.get("role") == order.role
        and _pins(claim.get("decisions")) == tuple(sorted(order.pins))
    )
    if refused and not seen:
        checks["role"] = checks["release"] = checks["conformance"] = True
    else:
        checks["role"] = observed_role == order.role
        checks["release"] = bool(observed_release) and claim.get("release") == observed_release
        checks["conformance"] = observed_dataset == order.dataset and _conformance(
            order.procedure, events
        )
    for name in ("order", "role", "release", "conformance"):
        if not checks[name]:
            problems.append(f"{name} check failed")
    verdict = Verdict(base.verdict)
    if verdict is not Verdict.DISPUTED and not all(
        checks[name] for name in ("order", "role", "release", "conformance")
    ):
        verdict = Verdict.DISPUTED
    failed = claim.get("failed_step")
    return EvidenceRecord(
        run=base.run,
        scope=order.scope,
        procedure=order.procedure.key,
        revision=order.procedure.revision,
        digest=expected,
        role=observed_role,
        dataset=observed_dataset or order.dataset,
        release=observed_release,
        pins=tuple(sorted(order.pins)),
        status=base.claimed,
        failed_step=failed if type(failed) is int else None,
        verdict=verdict,
        checks=tuple(sorted(checks.items())),
        initial=base.initial,
        problems=tuple(problems),
    )


# mappers -------------------------------------------------------------------


def record_to_document(record: EvidenceRecord) -> dict[str, object]:
    """Map a record to its JSON document, field by field."""
    return {
        "schema": SCHEMA,
        "run": record.run,
        "tenant": record.scope.tenant,
        "product": record.scope.product,
        "procedure": record.procedure,
        "revision": record.revision,
        "digest": record.digest,
        "role": record.role,
        "dataset": record.dataset,
        "release": record.release,
        "pins": [[subject, revision] for subject, revision in record.pins],
        "status": record.status,
        "failed_step": record.failed_step,
        "verdict": str(record.verdict),
        "checks": [[name, value] for name, value in record.checks],
        "initial": record.initial,
        "problems": list(record.problems),
    }


def _str(document: Mapping[str, object], name: str) -> str:
    value = document.get(name)
    if not isinstance(value, str):
        raise ValueError(f"evidence document field {name} must be a string")
    return value


def _int(document: Mapping[str, object], name: str) -> int:
    value = document.get(name)
    if type(value) is not int:
        raise ValueError(f"evidence document field {name} must be an integer")
    return value


def _list(document: Mapping[str, object], name: str) -> list[object]:
    value = document.get(name)
    if not isinstance(value, list):
        raise ValueError(f"evidence document field {name} must be a list")
    return value


def _pair[T](item: object, name: str, kind: type[T]) -> tuple[str, T]:
    if not isinstance(item, list) or len(item) != 2:
        raise ValueError(f"evidence document {name} entries must be pairs")
    key, value = item
    if not isinstance(key, str) or type(value) is not kind:
        raise ValueError(f"evidence document {name} entry has the wrong types")
    return key, value


def record_from_document(document: Mapping[str, object]) -> EvidenceRecord:
    """Validate a JSON document and map it back to a record, field by field."""
    if document.get("schema") != SCHEMA:
        raise ValueError("evidence document has an unknown schema")
    failed = document.get("failed_step")
    if failed is not None and type(failed) is not int:
        raise ValueError("evidence document field failed_step must be an integer or null")
    problems = _list(document, "problems")
    if not all(isinstance(p, str) for p in problems):
        raise ValueError("evidence document problems must be strings")
    return EvidenceRecord(
        run=_str(document, "run"),
        scope=Scope(_str(document, "tenant"), _str(document, "product")),
        procedure=_str(document, "procedure"),
        revision=_int(document, "revision"),
        digest=_str(document, "digest"),
        role=_str(document, "role"),
        dataset=_str(document, "dataset"),
        release=_str(document, "release"),
        pins=tuple(_pair(item, "pins", int) for item in _list(document, "pins")),
        status=_str(document, "status"),
        failed_step=failed,
        verdict=Verdict(_str(document, "verdict")),
        checks=tuple(_pair(item, "checks", bool) for item in _list(document, "checks")),
        initial=_str(document, "initial"),
        problems=tuple(str(p) for p in problems),
    )


def _canonical(document: Mapping[str, object]) -> str:
    return json.dumps(document, sort_keys=True, separators=(",", ":"))


def seal_of(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class Ledger:
    """Append-only store of sealed evidence documents, keyed by run id."""

    def __init__(self) -> None:
        self._documents: dict[str, str] = {}
        self._seals: dict[str, str] = {}

    def append(self, record: EvidenceRecord) -> str:
        if not isinstance(record, EvidenceRecord):
            raise ValueError("record must be an EvidenceRecord")
        if record.run in self._documents:
            raise ValueError(f"evidence for {record.run} is already recorded")
        text = _canonical(record_to_document(record))
        seal = seal_of(text)
        self._documents[record.run] = text
        self._seals[record.run] = seal
        return seal

    def get(self, run: str) -> tuple[EvidenceRecord, str]:
        """Return a parsed copy of the record and its seal, or raise ``LookupError``."""
        text = self._documents.get(run)
        if text is None:
            raise LookupError(f"no evaluator record for {run}")
        seal = self._seals[run]
        if seal_of(text) != seal:
            raise LookupError(f"evaluator record for {run} does not match its seal")
        document = json.loads(text)
        if not isinstance(document, dict):
            raise LookupError(f"evaluator record for {run} is not a document")
        return record_from_document(document), seal

    def seals(self) -> dict[str, str]:
        return dict(self._seals)
