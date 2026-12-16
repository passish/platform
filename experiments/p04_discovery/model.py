"""Typed product model with immutable revisions and provenance (frozen learner contract).

Concepts and relationships are append-only revision streams per stable key. A write
names the revision its author read; a stale write is rejected before history changes.
Relationship endpoints pin exact concept revisions, so a later revision (for example a
changed label) cannot rewrite an older relationship or baseline. Corroborating evidence
for unchanged content is kept in a separate support log and creates no revision.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from experiments.p04_learning.claims import Scope

__all__ = [
    "Baseline",
    "Concept",
    "ConceptKind",
    "Model",
    "Ref",
    "RelationKind",
    "Relationship",
    "StaleRevision",
]


def _text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonblank string")


def _revision(name: str, value: object) -> None:
    if type(value) is not int or value < 1:
        raise ValueError(f"{name} must be a positive integer")


def _evidence(value: object) -> None:
    if not isinstance(value, tuple) or not value:
        raise ValueError("evidence must be a nonempty tuple")
    for item in value:
        _text("evidence id", item)


class ConceptKind(StrEnum):
    SCREEN = "screen"
    STATE = "state"
    ACTION = "action"
    ENTITY = "entity"
    ATTRIBUTE = "attribute"
    FIELD = "field"
    ROLE = "role"


class RelationKind(StrEnum):
    OFFERS = "offers"
    LEADS_TO = "leads_to"
    CREATES = "creates"
    UPDATES = "updates"
    SHOWS = "shows"
    HAS_ATTRIBUTE = "has_attribute"
    INPUTS = "inputs"
    REFERENCES = "references"
    PERMITS = "permits"
    HAS_STATE = "has_state"


_C = ConceptKind
ENDPOINTS: dict[RelationKind, tuple[frozenset[ConceptKind], frozenset[ConceptKind]]] = {
    RelationKind.OFFERS: (frozenset({_C.SCREEN}), frozenset({_C.ACTION})),
    RelationKind.LEADS_TO: (frozenset({_C.ACTION}), frozenset({_C.SCREEN})),
    RelationKind.CREATES: (frozenset({_C.ACTION}), frozenset({_C.ENTITY})),
    RelationKind.UPDATES: (frozenset({_C.ACTION}), frozenset({_C.ENTITY})),
    RelationKind.SHOWS: (frozenset({_C.SCREEN}), frozenset({_C.ENTITY})),
    RelationKind.HAS_ATTRIBUTE: (frozenset({_C.ENTITY}), frozenset({_C.ATTRIBUTE})),
    RelationKind.INPUTS: (frozenset({_C.ACTION}), frozenset({_C.FIELD})),
    RelationKind.REFERENCES: (frozenset({_C.FIELD, _C.ATTRIBUTE}), frozenset({_C.ENTITY})),
    RelationKind.PERMITS: (frozenset({_C.ROLE}), frozenset({_C.ACTION})),
    RelationKind.HAS_STATE: (frozenset({_C.SCREEN}), frozenset({_C.STATE})),
}


@dataclass(frozen=True, slots=True)
class Ref:
    """An exact concept or relationship revision."""

    key: str
    revision: int

    def __post_init__(self) -> None:
        _text("key", self.key)
        _revision("revision", self.revision)


@dataclass(frozen=True, slots=True)
class Concept:
    scope: Scope
    key: str
    revision: int
    kind: ConceptKind
    label: str
    attributes: tuple[tuple[str, str], ...]
    evidence: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.scope, Scope):
            raise ValueError("scope must be a Scope")
        _text("key", self.key)
        _revision("revision", self.revision)
        if not isinstance(self.kind, ConceptKind):
            raise ValueError("kind must be a ConceptKind")
        _text("label", self.label)
        if not isinstance(self.attributes, tuple):
            raise ValueError("attributes must be a tuple")
        names: list[str] = []
        for pair in self.attributes:
            if not isinstance(pair, tuple) or len(pair) != 2:
                raise ValueError("attributes must be (name, value) pairs")
            _text("attribute name", pair[0])
            if not isinstance(pair[1], str):
                raise ValueError("attribute value must be a string")
            names.append(pair[0])
        if names != sorted(set(names)):
            raise ValueError("attribute names must be unique and sorted")
        _evidence(self.evidence)

    @property
    def ref(self) -> Ref:
        return Ref(self.key, self.revision)

    def attribute(self, name: str) -> str | None:
        return dict(self.attributes).get(name)


@dataclass(frozen=True, slots=True)
class Relationship:
    scope: Scope
    key: str
    revision: int
    kind: RelationKind
    source: Ref
    target: Ref
    evidence: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.scope, Scope):
            raise ValueError("scope must be a Scope")
        _text("key", self.key)
        _revision("revision", self.revision)
        if not isinstance(self.kind, RelationKind):
            raise ValueError("kind must be a RelationKind")
        if not isinstance(self.source, Ref) or not isinstance(self.target, Ref):
            raise ValueError("endpoints must be Ref values")
        _evidence(self.evidence)

    @property
    def ref(self) -> Ref:
        return Ref(self.key, self.revision)


@dataclass(frozen=True, slots=True)
class Baseline:
    """Pinned exact revisions of every concept and relationship at one moment."""

    scope: Scope
    concepts: tuple[Ref, ...]
    relationships: tuple[Ref, ...]


class StaleRevision(ValueError):
    """The writer's expected revision is not the current revision."""


def relation_key(kind: RelationKind, source: str, target: str) -> str:
    return f"{kind}:{source}->{target}"


class Model:
    """Append-only typed model for one tenant and product scope."""

    __slots__ = ("_concepts", "_relationships", "_scope", "_support")

    def __init__(self, scope: Scope) -> None:
        if not isinstance(scope, Scope):
            raise ValueError("scope must be a Scope")
        self._scope = scope
        self._concepts: dict[str, list[Concept]] = {}
        self._relationships: dict[str, list[Relationship]] = {}
        self._support: dict[str, list[str]] = {}

    @property
    def scope(self) -> Scope:
        return self._scope

    def concept(self, key: str) -> Concept | None:
        history = self._concepts.get(key)
        return history[-1] if history else None

    def relationship(self, key: str) -> Relationship | None:
        history = self._relationships.get(key)
        return history[-1] if history else None

    def history(self, key: str) -> tuple[Concept, ...]:
        return tuple(self._concepts.get(key, ()))

    def relationship_history(self, key: str) -> tuple[Relationship, ...]:
        return tuple(self._relationships.get(key, ()))

    def support(self, key: str) -> tuple[str, ...]:
        """All evidence ids that supported the key, including later corroboration."""
        return tuple(self._support.get(key, ()))

    def concepts(self, kind: ConceptKind | None = None) -> tuple[Concept, ...]:
        return tuple(
            history[-1]
            for _, history in sorted(self._concepts.items())
            if kind is None or history[-1].kind is kind
        )

    def relationships(self, kind: RelationKind | None = None) -> tuple[Relationship, ...]:
        return tuple(
            history[-1]
            for _, history in sorted(self._relationships.items())
            if kind is None or history[-1].kind is kind
        )

    def _supported(self, key: str, evidence: Iterable[str]) -> None:
        log = self._support.setdefault(key, [])
        seen = set(log)
        for item in evidence:
            if item not in seen:
                log.append(item)
                seen.add(item)

    def revise(
        self,
        *,
        kind: ConceptKind,
        key: str,
        label: str,
        attributes: Iterable[tuple[str, str]],
        evidence: tuple[str, ...],
        expected: int,
    ) -> Concept:
        """Append a revision when content changed; otherwise only record support."""
        history = self._concepts.get(key, [])
        current = history[-1] if history else None
        if type(expected) is not int or expected != (current.revision if current else 0):
            raise StaleRevision(f"{key}: expected revision {expected} is not current")
        if current is not None and current.kind is not kind:
            raise ValueError(f"{key}: concept kind is fixed per key")
        candidate = Concept(
            self._scope,
            key,
            (current.revision if current else 0) + 1,
            kind,
            label,
            tuple(sorted(attributes)),
            evidence,
        )
        if current is not None and (current.label, current.attributes) == (
            candidate.label,
            candidate.attributes,
        ):
            self._supported(key, evidence)
            return current
        self._concepts.setdefault(key, []).append(candidate)
        self._supported(key, evidence)
        return candidate

    def _resolve(self, ref: Ref) -> Concept:
        if not isinstance(ref, Ref):
            raise ValueError("endpoint must be a Ref")
        history = self._concepts.get(ref.key, [])
        if ref.revision > len(history):
            raise ValueError(f"unknown concept revision {ref.key}@{ref.revision}")
        return history[ref.revision - 1]

    def relate(
        self,
        *,
        kind: RelationKind,
        source: Ref,
        target: Ref,
        evidence: tuple[str, ...],
        expected: int,
    ) -> Relationship:
        """Relate exact concept revisions in this scope with typed endpoint checks."""
        if not isinstance(kind, RelationKind):
            raise ValueError("kind must be a RelationKind")
        sources, targets = ENDPOINTS[kind]
        if self._resolve(source).kind not in sources or self._resolve(target).kind not in targets:
            raise ValueError(f"{kind} does not accept these endpoint kinds")
        key = relation_key(kind, source.key, target.key)
        history = self._relationships.get(key, [])
        current = history[-1] if history else None
        if type(expected) is not int or expected != (current.revision if current else 0):
            raise StaleRevision(f"{key}: expected revision {expected} is not current")
        if current is not None and (current.source, current.target) == (source, target):
            self._supported(key, evidence)
            return current
        candidate = Relationship(
            self._scope,
            key,
            (current.revision if current else 0) + 1,
            kind,
            source,
            target,
            evidence,
        )
        self._relationships.setdefault(key, []).append(candidate)
        self._supported(key, evidence)
        return candidate

    def baseline(self) -> Baseline:
        return Baseline(
            self._scope,
            tuple(history[-1].ref for _, history in sorted(self._concepts.items())),
            tuple(history[-1].ref for _, history in sorted(self._relationships.items())),
        )

    def at(self, ref: Ref) -> Concept:
        """Return the exact concept revision a baseline or relationship pinned."""
        return self._resolve(ref)
