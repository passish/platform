"""Evaluator for discovery exports. It reads only the plain JSON-compatible record.

It imports neither the learner nor the targets, so a candidate cannot influence the
expectations or the scoring beyond what its export states.
"""

from __future__ import annotations

import json
from collections.abc import Hashable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from experiments.p04_discovery.evaluation.expectations import Expectations

__all__ = ["Score", "evaluate"]


@dataclass(frozen=True, slots=True)
class Score:
    target: str
    found: dict[str, int]
    missed: dict[str, tuple[str, ...]]
    unexpected: dict[str, tuple[str, ...]]
    negatives: dict[str, bool]

    @property
    def passed(self) -> bool:
        return (
            not any(self.missed.values())
            and not any(self.unexpected.values())
            and all(self.negatives.values())
        )


def _items(export: Mapping[str, object], name: str) -> list[dict[str, object]]:
    value = export.get(name)
    if not isinstance(value, list):
        raise ValueError(f"export field {name!r} must be a list")
    return [item for item in value if isinstance(item, dict)]


def _attributes(item: Mapping[str, object]) -> Mapping[str, object]:
    value = item.get("attributes")
    return value if isinstance(value, dict) else {}


def _strings(value: object) -> frozenset[str]:
    return frozenset(str(item) for item in value) if isinstance(value, list) else frozenset()


def evaluate(export: Mapping[str, object], expected: Expectations) -> Score:
    concepts = _items(export, "concepts")
    relations = _items(export, "relationships")
    questions = _items(export, "questions")
    by_kind: dict[str, set[str]] = {}
    for concept in concepts:
        by_kind.setdefault(str(concept.get("kind")), set()).add(str(concept.get("key")))
    screens = {key.removeprefix("screen:") for key in by_kind.get("screen", set())}
    entities = {key.removeprefix("entity:") for key in by_kind.get("entity", set())}
    states = by_kind.get("state", set())
    edges = {(str(r.get("kind")), str(r.get("source")), str(r.get("target"))) for r in relations}
    permits = {(s, t) for kind, s, t in edges if kind == "permits"}
    effects = {
        str(c.get("key")): str(_attributes(c).get("effect"))
        for c in concepts
        if c.get("kind") == "action"
    }
    asked = {(str(q.get("subject")), _strings(q.get("explanations"))) for q in questions}
    serialized = json.dumps(export, sort_keys=True).lower()

    checks: dict[str, tuple[AbstractSet[Hashable], AbstractSet[Hashable]]] = {
        "screens": (screens, expected.screens),
        "entities": (entities, expected.entities),
        "states": (states, expected.states),
        "relationships": (edges, expected.relationships),
        "permitted": (permits, expected.permitted),
        "questions": (asked, expected.questions),
    }
    found = {name: len(want & have) for name, (have, want) in checks.items()}
    missed = {
        name: tuple(sorted(str(item) for item in want - have))
        for name, (have, want) in checks.items()
    }
    unexpected = {
        "screens": tuple(sorted(screens - expected.screens)),
        "entities": tuple(sorted(entities - expected.entities)),
    }
    negatives = {
        "forbidden role actions absent": not (permits & expected.forbidden),
        "decoys have no effect": all(effects.get(key) == "none" for key in expected.no_effect),
        "hidden fields absent": not any(token.lower() in serialized for token in expected.hidden),
        "no unexpected questions": {subject for subject, _ in asked}
        <= {subject for subject, _ in expected.questions},
    }
    return Score(expected.target, found, missed, unexpected, negatives)
