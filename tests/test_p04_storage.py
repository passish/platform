"""Offline checks for the precommitted V006 storage corpus, workload and oracle (#109).

Synthetic data only; nothing here starts a database or touches the network.
"""

import json
import unittest
from pathlib import Path
from typing import override

from experiments.p04_learning.claims import Kind, Scope
from experiments.p04_storage.corpus import (
    CORE_CUTOFFS,
    SCOPES,
    core_corpus,
    digest,
    embed,
    scaled_corpus,
    workload,
)
from experiments.p04_storage.oracle import Oracle

ROOT = Path(__file__).resolve().parents[1] / "experiments" / "p04_storage"
PROTOCOL = json.loads((ROOT / "protocol.json").read_text())
EXPECTED = json.loads((ROOT / "expected_core.json").read_text())


def scaled():
    spec = PROTOCOL["corpus"]["scaled"]
    return scaled_corpus(spec["seed"], spec["subjects_per_scope"], spec["expectations_per_scope"])


class PrecommitTests(unittest.TestCase):
    def test_corpus_digests_match_the_protocol(self):
        self.assertEqual(digest(core_corpus()), PROTOCOL["corpus"]["core"]["sha256"])
        self.assertEqual(digest(scaled()), PROTOCOL["corpus"]["scaled"]["sha256"])

    def test_workload_is_deterministic(self):
        corpus = scaled()
        spec = PROTOCOL["workload"]
        args = (spec["seed"], spec["views"], spec["dependency_roots"], spec["vector_queries"])
        self.assertEqual(workload(corpus, *args), workload(corpus, *args))

    def test_expected_scopes_match_the_corpus_scopes(self):
        self.assertEqual(
            {tuple(v) for v in EXPECTED["scopes"].values()}, {(s.tenant, s.product) for s in SCOPES}
        )


class CorpusShapeTests(unittest.TestCase):
    def test_identifiers_overlap_across_tenants_and_products(self):
        for corpus in (core_corpus(), scaled()):
            keys = {scope: {c.key for c in corpus.claims if c.scope == scope} for scope in SCOPES}
            self.assertTrue(set.intersection(*keys.values()))
            dependents = {s: {e.dependent for e in corpus.edges if e.scope == s} for s in SCOPES}
            self.assertTrue(set.intersection(*dependents.values()))

    def test_scaled_corpus_has_every_kind_late_corrections_and_expiry(self):
        claims = scaled().claims
        self.assertEqual({c.kind for c in claims}, set(Kind))
        self.assertTrue(any(c.expires is not None for c in claims))
        by_key = {}
        for claim in claims:
            by_key.setdefault((claim.scope, claim.key), []).append(claim)
        late = [
            pair
            for history in by_key.values()
            for pair in zip(history, history[1:], strict=False)
            if pair[1].effective < pair[0].effective
        ]
        self.assertTrue(late)

    def test_embedding_is_deterministic_unit_length_and_rejects_empty_text(self):
        vector = embed("returns window policy")
        self.assertEqual(vector, embed("Returns WINDOW policy"))
        self.assertAlmostEqual(sum(v * v for v in vector), 1.0, places=4)
        with self.assertRaises(ValueError):
            embed("   ")


class OracleTests(unittest.TestCase):
    @override
    def setUp(self):
        self.oracle = Oracle(core_corpus())
        self.scopes = {tag: Scope(*pair) for tag, pair in EXPECTED["scopes"].items()}

    def test_views_equal_hand_derived_answers(self):
        for tag, cutoffs in EXPECTED["views"].items():
            scope = self.scopes[tag]
            for cutoff, subjects in cutoffs.items():
                effective, recorded = map(int, cutoff.split(","))
                for subject, rows in subjects.items():
                    want = sorted((scope.tenant, scope.product, *row) for row in rows)
                    got = self.oracle.view(scope, subject, effective, recorded)
                    self.assertEqual([tuple(r) for r in want], got, (tag, cutoff, subject))

    def test_disputes_and_dependents_equal_hand_derived_answers(self):
        self.assertEqual({f"{e},{r}" for e, r in CORE_CUTOFFS}, set(EXPECTED["disputed"]))
        for scope in self.scopes.values():
            for cutoff, subjects in EXPECTED["disputed"].items():
                effective, recorded = map(int, cutoff.split(","))
                self.assertEqual(subjects, self.oracle.disputed(scope, effective, recorded))
        for tag, roots in EXPECTED["dependents"].items():
            for root, dependents in roots.items():
                self.assertEqual(dependents, self.oracle.dependents(self.scopes[tag], root))

    def test_late_correction_preserves_the_contradiction(self):
        rows = self.oracle.view(self.scopes["a1"], "returns.window", 8, 12)
        self.assertEqual({r[5] for r in rows}, {"approved", "observed", "inferred"})
        self.assertEqual({r[4] for r in rows}, {"14 days", "30 days"})

    def test_nearest_stays_inside_the_scope(self):
        scope = self.scopes["b2"]
        for found, _distance in self.oracle.nearest(scope, "returns window days", 50):
            self.assertEqual(found[:2], (scope.tenant, scope.product))


if __name__ == "__main__":
    unittest.main()
