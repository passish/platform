"""Deterministic synthetic corpus and workload for the V006 storage comparison (#109).

The corpus reuses the governed claim model from ``experiments.p04_learning.claims`` so every
generated revision must pass the same append rules before it reaches any store. Text vectors
are feature-hashed tokens: they exercise vector mechanics (indexing, scope filtering, recall
against an exact scan) and carry no semantic meaning. Nothing here performs inference, reads
the environment or touches the network.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass
from typing import Any

from experiments.p04_learning.claims import Claim, Journal, Kind, Scope

__all__ = [
    "CORE_CUTOFFS",
    "DIMENSIONS",
    "SCOPES",
    "Corpus",
    "Edge",
    "Workload",
    "core_corpus",
    "digest",
    "embed",
    "scaled_corpus",
    "workload",
]

DIMENSIONS = 64
SCOPES = (
    Scope("tenant-synthetic-a", "product-synthetic-1"),
    Scope("tenant-synthetic-a", "product-synthetic-2"),
    Scope("tenant-synthetic-b", "product-synthetic-1"),
    Scope("tenant-synthetic-b", "product-synthetic-2"),
)
# (effective, recorded) cutoffs from the ADR 0030 late-correction table.
CORE_CUTOFFS = ((8, 9), (8, 12), (5, 12))


@dataclass(frozen=True, slots=True)
class Edge:
    """A scoped dependency: ``dependent`` expectation relies on ``prerequisite``."""

    scope: Scope
    dependent: str
    prerequisite: str


@dataclass(frozen=True, slots=True)
class Corpus:
    claims: tuple[Claim, ...]
    edges: tuple[Edge, ...]
    texts: tuple[str, ...]  # parallel to claims; the only input to ``embed``


def embed(text: str, dimensions: int = DIMENSIONS) -> tuple[float, ...]:
    """Feature-hash lowercase tokens into a unit vector; lexical, not semantic."""
    values = [0.0] * dimensions
    for token in text.lower().split():
        raw = hashlib.sha256(token.encode()).digest()
        index = int.from_bytes(raw[:4], "big") % dimensions
        values[index] += 1.0 if raw[4] & 1 else -1.0
    norm = math.sqrt(sum(v * v for v in values))
    if norm == 0.0:
        raise ValueError("text has no tokens")
    return tuple(round(v / norm, 6) for v in values)


def _text(claim: Claim) -> str:
    return f"{claim.subject.replace('.', ' ')} {claim.key.replace('.', ' ')} {claim.value}"


def _checked(claims: list[Claim]) -> tuple[Claim, ...]:
    """Append every revision to a governed journal; reject anything the contract rejects."""
    journal = Journal()
    current: dict[tuple[Scope, str], int] = {}
    for claim in sorted(claims, key=lambda c: (c.recorded, c.revision)):
        slot = (claim.scope, claim.key)
        authority = (claim.scope, claim.subject) if claim.kind is Kind.APPROVED else None
        journal.append(claim, expected=current.get(slot, 0), authority=authority)
        current[slot] = claim.revision
    return tuple(claims)


# Per-scope return windows: (approved rev 1, approved late correction, observation).
_CORE_DAYS = {
    SCOPES[0]: (30, 14),
    SCOPES[1]: (60, 21),
    SCOPES[2]: (45, 10),
    SCOPES[3]: (90, 28),
}


def _tag(scope: Scope) -> str:
    return f"{scope.tenant[-1]}{scope.product[-1]}"


def core_corpus() -> Corpus:
    """The ADR 0030 late correction replayed in four overlapping scopes."""
    claims: list[Claim] = []
    edges: list[Edge] = []
    for scope in SCOPES:
        first, corrected = _CORE_DAYS[scope]
        tag = _tag(scope)

        def add(
            key: str,
            revision: int,
            subject: str,
            value: str,
            kind: Kind,
            effective: int,
            recorded: int,
            expires: int | None = None,
            *,
            scope: Scope = scope,
        ) -> None:
            claims.append(
                Claim(
                    scope,
                    key,
                    revision,
                    subject,
                    value,
                    kind,
                    f"fixture:{key}",
                    effective,
                    recorded,
                    expires,
                )
            )

        add("policy.returns", 1, "returns.window", f"{first} days", Kind.APPROVED, 4, 4)
        add("policy.returns", 2, "returns.window", f"{corrected} days", Kind.APPROVED, 6, 12)
        add("observed.returns", 1, "returns.window", f"{first} days", Kind.OBSERVED, 8, 9)
        add("inferred.returns", 1, "returns.window", f"{first} days", Kind.INFERRED, 7, 10)
        add("observed.banner", 1, "checkout.banner", f"banner shown {tag}", Kind.OBSERVED, 2, 2, 7)
        add("inferred.banner", 1, "checkout.banner", f"no banner {tag}", Kind.INFERRED, 1, 1)
        add("inferred.banner", 2, "checkout.banner", f"banner hidden {tag}", Kind.INFERRED, 3, 3, 6)
        add("policy.orders", 1, "orders.list", f"twenty per page {tag}", Kind.APPROVED, 0, 0)

        edges += [
            Edge(scope, "exp.refund-eligible", "returns.window"),
            Edge(scope, "exp.refund-email", "exp.refund-eligible"),
            Edge(scope, "exp.banner-visible", "checkout.banner"),
            Edge(scope, "exp.order-history", "orders.list"),
        ]
        if scope.tenant.endswith("b"):
            edges.append(Edge(scope, "exp.order-history", "exp.refund-email"))
        if scope.product.endswith("2"):
            edges.append(Edge(scope, "exp.refund-receipt", "exp.refund-email"))
    checked = _checked(claims)
    return Corpus(checked, tuple(edges), tuple(_text(c) for c in checked))


_KINDS = (("policy", Kind.APPROVED), ("observed", Kind.OBSERVED), ("inferred", Kind.INFERRED))


def scaled_corpus(seed: int, subjects: int, expectations: int) -> Corpus:
    """Seeded corpus with identical subject and key names in every scope."""
    rng = random.Random(seed)
    vocabulary = [f"tok{i:03}" for i in range(256)]
    subject_tokens = {
        f"subject-{i:05}": " ".join(rng.sample(vocabulary, 4)) for i in range(subjects)
    }
    claims: list[Claim] = []
    texts: dict[tuple[Scope, str, int], str] = {}
    edges: list[Edge] = []
    for scope in SCOPES:
        for subject, tokens in subject_tokens.items():
            for prefix, kind in rng.sample(_KINDS, rng.randint(1, 3)):
                key = f"{prefix}.{subject}"
                recorded = rng.randint(0, 40)
                effective = recorded
                for revision in range(1, rng.randint(1, 3) + 1):
                    if revision > 1:
                        recorded += rng.randint(1, 30)
                        # Late corrections may become effective before the prior revision.
                        effective = max(0, recorded - rng.randint(0, 25))
                    expires = effective + rng.randint(1, 40) if rng.random() < 0.2 else None
                    value = f"value-{rng.randint(0, 2)}"
                    claim = Claim(
                        scope,
                        key,
                        revision,
                        subject,
                        value,
                        kind,
                        f"generator:{prefix}",
                        effective,
                        recorded,
                        expires,
                    )
                    claims.append(claim)
                    texts[(scope, key, revision)] = f"{tokens} {prefix} {value}"
        names = list(subject_tokens)
        for j in range(expectations):
            dependent = f"exp-{j:05}"
            prerequisites = set()
            for _ in range(rng.randint(1, 2)):
                if j and rng.random() < 0.6:  # earlier expectation: builds chains of depth
                    prerequisites.add(f"exp-{rng.randrange(max(0, j - 200), j):05}")
                else:
                    prerequisites.add(rng.choice(names))
            for prerequisite in sorted(prerequisites):
                edges.append(Edge(scope, dependent, prerequisite))
    checked = _checked(claims)
    return Corpus(
        checked,
        tuple(edges),
        tuple(texts[(c.scope, c.key, c.revision)] for c in checked),
    )


@dataclass(frozen=True, slots=True)
class Workload:
    views: tuple[tuple[Scope, str, int, int], ...]
    disputes: tuple[tuple[Scope, int, int], ...]
    dependents: tuple[tuple[Scope, str], ...]
    vectors: tuple[tuple[Scope, str, int, int], ...]  # scope, query text, effective, recorded


def workload(corpus: Corpus, seed: int, views: int, roots: int, vectors: int) -> Workload:
    """Seeded query sample; drawn before any store is created."""
    rng = random.Random(seed)
    subjects = sorted({c.subject for c in corpus.claims})
    prerequisites = sorted({e.prerequisite for e in corpus.edges})
    texts = sorted(set(corpus.texts))
    cutoffs = ((25, 40), (60, 60), (100, 100), (30, 90))
    return Workload(
        views=tuple(
            (rng.choice(SCOPES), rng.choice(subjects), rng.randint(0, 110), rng.randint(0, 110))
            for _ in range(views)
        ),
        disputes=tuple((scope, e, r) for scope in SCOPES for e, r in cutoffs),
        dependents=tuple((rng.choice(SCOPES), rng.choice(prerequisites)) for _ in range(roots)),
        vectors=tuple(
            (rng.choice(SCOPES), " ".join(rng.choice(texts).split()[:4]), 60, 100)
            for _ in range(vectors)
        ),
    )


def _claim_record(claim: Claim) -> list[Any]:
    return [
        claim.scope.tenant,
        claim.scope.product,
        claim.key,
        claim.revision,
        claim.subject,
        claim.value,
        claim.kind.value,
        claim.source,
        claim.effective,
        claim.recorded,
        claim.expires,
    ]


def digest(corpus: Corpus) -> str:
    """SHA-256 over a canonical JSON form of claims, texts and edges."""
    body = {
        "claims": [_claim_record(c) for c in corpus.claims],
        "texts": list(corpus.texts),
        "edges": [
            [e.scope.tenant, e.scope.product, e.dependent, e.prerequisite] for e in corpus.edges
        ],
    }
    encoded = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()
