"""Public measurement of p04-numeric-discovery-1 on both synthetic targets (#126).

Written after the freeze commit. Runs M1-M6 of ``protocol.json`` against the frozen
``Session`` as control. The harbor runs use no demonstrations and no sample data
unless a run says otherwise. Writes are counted by a test-side port wrapper from
visible effects, outside the learner. Failures and gaps are asserted as observed.
"""

import json
import unittest
from collections import Counter
from collections.abc import Mapping
from typing import override

from experiments.p04_discovery.learner import Session, template
from experiments.p04_discovery.port import (
    Application,
    Control,
    Locator,
    Observation,
    Profile,
)
from experiments.p04_discovery.targets.harbor import Harbor
from experiments.p04_discovery.targets.seed_library import SeedLibrary
from experiments.p04_learning.claims import Scope
from experiments.p04_numeric_discovery.datasets import Datasets
from experiments.p04_numeric_discovery.search import SearchOutcome, TrialOutcome, classify
from experiments.p04_numeric_discovery.session import NumericSession
from tests.test_p04_discovery import HARBOR_BOOK, HARBOR_SCOPE, SEED_DEMOS, SEED_SCOPE

SCOPE = Scope("tenant-synthetic-b", "product-synthetic-harbor")
RESERVATIONS = "entity:reservations"
DETAIL = "screen:/reservations/{id}"
BOOK = "action:/berths/{id}/reserve|button|create|/reservations/{id}"
REJECT = "action:/berths/{id}/reserve|button|reject|/berths/{id}/reserve"
CANCEL = "action:/reservations/{id}|button|update|/reservations/{id}"
EDGES = {
    "references:attribute:reservations.berth->entity:berths",
    "references:attribute:reservations.vessel->entity:vessels",
}


class Writes:
    """Counts accepted form submissions per reset copy from visible effects only."""

    def __init__(self, app: Application) -> None:
        self._app = app
        self._epoch = 0
        self._last: Observation | None = None
        self.accepted: Counter[tuple[int, str, str]] = Counter()
        self.sent: Counter[tuple[int, str, str]] = Counter()

    def profile(self) -> Profile:
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        self._epoch += 1
        self._last = self._app.reset(dataset=dataset, role=role)
        return self._last

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        before = self._last
        after = self._app.act(locator, inputs)
        self._last = after
        if before is not None and locator.control is Control.BUTTON and inputs:
            key = (self._epoch, template(before.route), locator.label)
            self.sent[key] += 1
            if classify(before, after) is TrialOutcome.ACCEPTED:
                self.accepted[key] += 1
        return after


def run[S: Session](session: S, app: Application, datasets: tuple[str, ...]) -> tuple[S, Writes]:
    writes = Writes(Datasets(app, datasets))
    session.explore(writes)
    return session, writes


def concepts(session: Session) -> set[str]:
    return {c.key for c in session.model.concepts()}


def relationships(session: Session) -> set[str]:
    return {r.key for r in session.model.relationships()}


def without_numeric(session: NumericSession) -> dict[str, object]:
    record = session.export()
    del record["numeric"]
    return record


class HarborFreshTests(unittest.TestCase):
    """M1: harbor on fresh-1 only, both roles, no demonstrations."""

    frozen: Session
    numeric: NumericSession
    writes: Writes

    @classmethod
    @override
    def setUpClass(cls) -> None:
        cls.frozen, _ = run(Session(SCOPE), Harbor(), ("fresh-1",))
        cls.numeric, cls.writes = run(NumericSession(SCOPE), Harbor(), ("fresh-1",))

    def test_control_reproduces_the_missing_reservation(self) -> None:
        keys = concepts(self.frozen)
        self.assertNotIn(RESERVATIONS, keys)
        self.assertNotIn(DETAIL, keys)
        self.assertIn(REJECT, keys)
        self.assertFalse(EDGES & relationships(self.frozen))

    def test_reservation_is_discovered(self) -> None:
        keys = concepts(self.numeric)
        for key in (RESERVATIONS, DETAIL, BOOK, "state:/reservations:data=populated"):
            self.assertIn(key, keys)
        for name in ("berth", "vessel", "nights", "status"):
            self.assertIn(f"attribute:reservations.{name}", keys)
        rels = relationships(self.numeric)
        self.assertIn(f"creates:{BOOK}->{RESERVATIONS}", rels)
        self.assertIn(f"permits:role:skipper->{BOOK}", rels)
        self.assertNotIn(f"permits:role:harbormaster->{BOOK}", rels)

    def test_reference_edges_have_live_endpoints(self) -> None:
        by_key = {r.key: r for r in self.numeric.model.relationships()}
        self.assertLessEqual(EDGES, set(by_key))
        for key in EDGES:
            edge = by_key[key]
            for ref in (edge.source, edge.target):
                concept = self.numeric.model.concept(ref.key)
                assert concept is not None
                self.assertEqual(concept.revision, ref.revision)
        referencing = {k for k in by_key if k.startswith("references:attribute:reservations.")}
        self.assertEqual(referencing, EDGES)

    def test_search_trace_and_writes(self) -> None:
        (search,) = [s for s in self.numeric.searches if s.screen == "/berths/{id}/reserve"]
        self.assertEqual(search.role, "skipper")
        self.assertIs(search.outcome, SearchOutcome.FOUND)
        self.assertEqual([dict(t.inputs)["nights"] for t in search.trials], ["1", "2"])
        self.assertIs(search.trials[0].outcome, TrialOutcome.REJECTED)
        self.assertEqual(max(self.writes.accepted.values()), 1)
        self.assertEqual(max(self.writes.sent.values()), 1)

    def test_budget_and_coverage(self) -> None:
        coverage = self.numeric.coverage[-1]
        self.assertTrue(coverage.complete)
        self.assertEqual((self.frozen.coverage[-1].used, coverage.used), (102, 122))
        self.assertEqual(coverage.limit, 2000)

    def test_gap_cancellation_is_not_reached_on_fresh_data(self) -> None:
        # Only the skipper can create a reservation, and each role explores its own
        # reset copy, so the harbormaster never sees one on fresh data.
        self.assertNotIn(CANCEL, concepts(self.numeric))

    def test_no_hidden_field_in_the_export(self) -> None:
        self.assertNotIn("internal-class", json.dumps(self.numeric.export()))

    def test_deterministic_and_order_independent(self) -> None:
        again, _ = run(NumericSession(SCOPE), Harbor(), ("fresh-1",))
        self.assertEqual(again.export(), self.numeric.export())
        mirrored, _ = run(NumericSession(SCOPE), Harbor(reverse=True), ("fresh-1",))
        self.assertEqual(concepts(mirrored), concepts(self.numeric))
        self.assertEqual(relationships(mirrored), relationships(self.numeric))


class OtherRunTests(unittest.TestCase):
    def test_m2_two_fresh_datasets(self) -> None:
        session, writes = run(NumericSession(SCOPE), Harbor(), ("fresh-2", "fresh-3"))
        self.assertIn(RESERVATIONS, concepts(session))
        self.assertLessEqual(EDGES, relationships(session))
        outcomes = Counter(str(s.outcome) for s in session.searches)
        self.assertEqual(outcomes, Counter({"found": 4}))
        self.assertEqual(session.coverage[-1].used, 244)
        self.assertEqual(max(writes.accepted.values()), 1)

    def test_m3_public_datasets_replace_the_reject_action(self) -> None:
        frozen, _ = run(Session(SCOPE), Harbor(), ("empty", "sample"))
        session, writes = run(NumericSession(SCOPE), Harbor(), ("empty", "sample"))
        self.assertEqual(concepts(session) - concepts(frozen), {BOOK})
        self.assertEqual(concepts(frozen) - concepts(session), {REJECT})
        self.assertEqual((frozen.coverage[-1].used, session.coverage[-1].used), (190, 193))
        self.assertIn(CANCEL, concepts(session))
        self.assertEqual(max(writes.accepted.values()), 1)

    def test_m4_m5_seed_library_is_unchanged(self) -> None:
        for datasets in (("fresh-1",), ("empty", "sample")):
            frozen, _ = run(Session(SCOPE), SeedLibrary(), datasets)
            session, _ = run(NumericSession(SCOPE), SeedLibrary(), datasets)
            self.assertEqual(without_numeric(session), frozen.export(), datasets)
            self.assertTrue(all(len(s.trials) == 1 for s in session.searches))

    def test_m6_a_stricter_minimum_needs_one_more_trial(self) -> None:
        session, writes = run(NumericSession(SCOPE), Harbor(minimum_nights=3), ("fresh-1",))
        (search,) = [s for s in session.searches if s.screen == "/berths/{id}/reserve"]
        self.assertEqual([dict(t.inputs)["nights"] for t in search.trials], ["1", "2", "3"])
        self.assertIn(RESERVATIONS, concepts(session))
        self.assertEqual(max(writes.accepted.values()), 1)

    def test_public_demonstrations_give_the_frozen_export(self) -> None:
        cases = (
            (SEED_SCOPE, SeedLibrary, SEED_DEMOS),
            (HARBOR_SCOPE, Harbor, (HARBOR_BOOK,)),
        )
        for scope, make, demos in cases:
            frozen = Session(scope)
            frozen.explore(make(), demos)
            session = NumericSession(scope)
            session.explore(make(), demos)
            self.assertEqual(without_numeric(session), frozen.export(), make.__name__)
            self.assertNotIn(
                "/berths/{id}/reserve", {s.screen for s in session.searches}, make.__name__
            )


if __name__ == "__main__":
    unittest.main()
