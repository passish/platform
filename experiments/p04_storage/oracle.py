"""Independent in-process oracle for the V006 comparison.

Historical views come from the governed ``Journal`` of ``experiments.p04_learning`` rather
than from SQL. Dependencies use a plain breadth-first search and vector neighbours an exact
cosine scan. None of this code shares queries or schema with the PostgreSQL adapter.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque

from experiments.p04_learning.claims import Claim, Journal, Kind, Scope
from experiments.p04_storage.corpus import Corpus, embed

__all__ = ["Oracle", "Row"]

# (tenant, product, key, revision, value, kind)
Row = tuple[str, str, str, int, str, str]


def row(claim: Claim) -> Row:
    return (
        claim.scope.tenant,
        claim.scope.product,
        claim.key,
        claim.revision,
        claim.value,
        claim.kind.value,
    )


class Oracle:
    def __init__(self, corpus: Corpus) -> None:
        # One journal per (scope, subject) keeps lookups fast without changing the rules.
        self._journals: dict[tuple[Scope, str], Journal] = defaultdict(Journal)
        revisions: dict[tuple[Scope, str], int] = {}
        for claim in sorted(corpus.claims, key=lambda c: (c.recorded, c.revision)):
            slot = (claim.scope, claim.key)
            authority = (claim.scope, claim.subject) if claim.kind is Kind.APPROVED else None
            journal = self._journals[(claim.scope, claim.subject)]
            journal.append(claim, expected=revisions.get(slot, 0), authority=authority)
            revisions[slot] = claim.revision
        self._subjects: dict[Scope, set[str]] = defaultdict(set)
        for claim in corpus.claims:
            self._subjects[claim.scope].add(claim.subject)
        self._dependents: dict[tuple[Scope, str], set[str]] = defaultdict(set)
        for edge in corpus.edges:
            self._dependents[(edge.scope, edge.prerequisite)].add(edge.dependent)
        self._vectors = [
            (claim, embed(text)) for claim, text in zip(corpus.claims, corpus.texts, strict=True)
        ]

    def view(self, scope: Scope, subject: str, effective: int, recorded: int) -> list[Row]:
        journal = self._journals.get((scope, subject))
        if journal is None:
            return []
        claims = journal.view(scope, subject, effective=effective, recorded=recorded)
        return sorted(row(c) for c in claims)

    def disputed(self, scope: Scope, effective: int, recorded: int) -> list[str]:
        """Subjects whose current alternatives disagree; every alternative is kept."""
        found = []
        for subject in sorted(self._subjects[scope]):
            values = {r[4] for r in self.view(scope, subject, effective, recorded)}
            if len(values) > 1:
                found.append(subject)
        return found

    def dependents(self, scope: Scope, prerequisite: str) -> list[str]:
        seen: set[str] = set()
        queue = deque([prerequisite])
        while queue:
            for dependent in self._dependents.get((scope, queue.popleft()), ()):
                if dependent not in seen:
                    seen.add(dependent)
                    queue.append(dependent)
        return sorted(seen)

    def nearest(self, scope: Scope, text: str, k: int) -> list[tuple[Row, float]]:
        """Exact cosine distance over every revision in scope, ties broken by row."""
        query = embed(text)
        scored = [
            (1.0 - _cosine(query, vector), row(claim))
            for claim, vector in self._vectors
            if claim.scope == scope
        ]
        scored.sort(key=lambda item: (item[0], item[1]))
        return [(r, distance) for distance, r in scored[:k]]


def _cosine(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm
