"""Offline discovery tests on two unrelated synthetic targets (#110).

The learner, targets and evaluator are separate modules. Demonstrations below are the
only human input: visible journeys and explanations, never hidden domain keys.
"""

import ast
import json
import unittest
from pathlib import Path

from experiments.p04_discovery.evaluation.evaluator import evaluate
from experiments.p04_discovery.evaluation.expectations import HARBOR, SEED_LIBRARY
from experiments.p04_discovery.knowledge import (
    AnswerOutcome,
    Bound,
    Confidence,
    HypothesisStatus,
    QuestionStatus,
    Verdict,
)
from experiments.p04_discovery.learner import (
    Demonstration,
    ParameterKind,
    Session,
    Statement,
    template,
    to_procedure,
)
from experiments.p04_discovery.limits import Limits
from experiments.p04_discovery.port import Control, Locator
from experiments.p04_discovery.targets.harbor import Harbor
from experiments.p04_discovery.targets.seed_library import SAMPLE, SeedLibrary
from experiments.p04_learning.claims import Kind, Scope
from experiments.p04_learning.procedures import Failure, propose

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_discovery"
FROZEN = ("port.py", "limits.py", "model.py", "knowledge.py", "learner.py")
SEED_SCOPE = Scope("tenant-synthetic-a", "product-synthetic-seed")
HARBOR_SCOPE = Scope("tenant-synthetic-b", "product-synthetic-harbor")

B, R, L = Control.BUTTON, Control.ROW, Control.LINK
SEED_REQUEST = Demonstration(
    source="member-guide",
    role="member",
    dataset="sample",
    steps=(
        (Locator(R, "Amber Tomato"), ()),
        (Locator(B, "Request packets"), ()),
        (Locator(B, "Submit request"), (("packets", "2"),)),
    ),
    statements=(Statement("member-guide", 2, "packets", Bound.MAX, 5),),
)
SEED_APPROVE = Demonstration(
    source="curator-walkthrough",
    role="curator",
    dataset="sample",
    steps=(
        (Locator(L, "Loans"), ()),
        (Locator(R, "Loan 1"), ()),
        (Locator(B, "Approve loan"), ()),
    ),
)
HARBOR_BOOK = Demonstration(
    source="harbor-guide",
    role="skipper",
    dataset="sample",
    steps=(
        (Locator(R, "B-07"), ()),
        (Locator(B, "Reserve berth"), ()),
        (Locator(B, "Confirm reservation"), (("nights", "3"), ("vessel", "Northern Tern"))),
    ),
    statements=(
        Statement("harbor-guide", 2, "nights", Bound.MIN, 2),
        Statement("dock-volunteer", 2, "nights", Bound.MIN, 1),
    ),
)
PACKETS = "field:/varieties/{id}/request#packets"
NIGHTS = "field:/berths/{id}/reserve#nights"
LOAN = "action:/varieties/{id}/request|button|create|/loans/{id}"
APPROVE = "action:/loans/{id}|button|update|/loans/{id}"
BOOK = "action:/berths/{id}/reserve|button|create|/reservations/{id}"
SEED_DEMOS = (SEED_REQUEST, SEED_APPROVE)


def seed(app: SeedLibrary | None = None, limits: Limits | None = None) -> Session:
    session = Session(SEED_SCOPE, limits)
    session.explore(app or SeedLibrary(), SEED_DEMOS)
    return session


def harbor(app: Harbor | None = None) -> Session:
    session = Session(HARBOR_SCOPE)
    session.explore(app or Harbor(), (HARBOR_BOOK,))
    return session


def verdicts(session: Session, app: SeedLibrary | Harbor) -> dict[str, Verdict]:
    return {result.assertion: result.verdict for result in session.verify(app)}


class EvaluationTests(unittest.TestCase):
    def test_both_targets_meet_evaluator_expectations(self) -> None:
        for session, expected in ((seed(), SEED_LIBRARY), (harbor(), HARBOR)):
            with self.subTest(target=expected.target):
                score = evaluate(session.export(), expected)
                self.assertTrue(score.passed, score)
                self.assertEqual(score.found["relationships"], len(expected.relationships))
                self.assertTrue(session.coverage[-1].complete)

    def test_canonical_screen_identity_keeps_states_separate(self) -> None:
        session = seed()
        routes = {
            item.after.route
            for item in session.evidence()
            if template(item.after.route) == "/varieties/{id}"
        }
        self.assertGreaterEqual(len(routes), 2)
        screens = [c for c in session.model.concepts() if c.key == "screen:/varieties/{id}"]
        self.assertEqual(len(screens), 1)
        empty = session.model.support("state:/loans:data=empty")
        populated = session.model.support("state:/loans:data=populated")
        self.assertTrue(empty and populated)
        self.assertFalse(set(empty) & set(populated))

    def test_every_revision_cites_recorded_evidence(self) -> None:
        session = harbor()
        recorded = {item.id: item for item in session.evidence()}
        for concept in session.model.concepts():
            for revision in session.model.history(concept.key):
                self.assertTrue(set(revision.evidence) <= set(recorded), concept.key)
            if concept.key.startswith("screen:"):
                for evidence_id in concept.evidence:
                    item = recorded[evidence_id]
                    seen = {template(item.after.route)}
                    if item.before is not None:
                        seen.add(template(item.before.route))
                    self.assertIn(concept.label, seen)
        for relation in session.model.relationships():
            self.assertTrue(set(relation.evidence) <= set(recorded), relation.key)
            self.assertEqual(session.model.at(relation.source).key, relation.source.key)

    def test_export_is_json_and_scoped(self) -> None:
        session = seed()
        exported = json.loads(json.dumps(session.export()))
        self.assertEqual(exported["scope"]["product"], SEED_SCOPE.product)
        self.assertTrue(all(c.scope == SEED_SCOPE for c in session.model.concepts()))


class ClarificationTests(unittest.TestCase):
    def test_competing_explanations_carry_sources_impact_and_confidence(self) -> None:
        session = harbor()
        question = session.knowledge.open_for(NIGHTS)
        assert question is not None
        self.assertEqual(question.sources, ("dock-volunteer", "harbor-guide"))
        self.assertEqual(question.impact, (f"assertion:{NIGHTS}",))
        self.assertIs(question.confidence, Confidence.OBSERVATION_FAVORS_ONE)
        statuses = {h.origin: h.status for h in session.knowledge.hypotheses(NIGHTS)}
        self.assertEqual(
            statuses,
            {
                "harbor-guide": HypothesisStatus.SUPPORTED,
                "dock-volunteer": HypothesisStatus.REFUTED,
            },
        )
        tested = session.knowledge.hypotheses(NIGHTS)[0].conditions
        self.assertIn("release=harbor-desk 4.2", tested)
        alternatives = {c.key: c.kind for c in session.knowledge.alternatives(NIGHTS)}
        self.assertEqual(alternatives[f"statement:{NIGHTS}:harbor-guide"], Kind.INFERRED)
        self.assertEqual(alternatives[f"statement:{NIGHTS}:dock-volunteer"], Kind.INFERRED)

    def test_unresolved_rule_blocks_only_its_dependent_assertion(self) -> None:
        session = harbor()
        results = verdicts(session, Harbor())
        self.assertIs(results[f"assertion:{NIGHTS}"], Verdict.BLOCKED)
        self.assertIs(results["assertion:demonstration-0:postcondition"], Verdict.PASSED)
        maturity = session.maturity(BOOK, "skipper")
        self.assertEqual(maturity.automation, "draft")
        self.assertEqual(maturity.understanding, "contested")
        self.assertEqual(maturity.verification, "blocked")
        self.assertEqual(maturity.reproducibility, "single")

    def test_only_subject_authority_can_approve(self) -> None:
        session = harbor()
        knowledge = session.knowledge
        knowledge.grant("harbor-office", NIGHTS)
        knowledge.grant("registry-clerk", "field:/vessels/new#length")
        question = knowledge.open_for(NIGHTS)
        assert question is not None
        by_origin = {h.origin: h.key for h in knowledge.hypotheses(NIGHTS)}
        for actor in ("dock-volunteer", "registry-clerk"):
            answer = knowledge.answer(
                question.key, by_origin["dock-volunteer"], actor=actor, read=0
            )
            self.assertIs(answer.outcome, AnswerOutcome.FEEDBACK)
        self.assertIs(knowledge.question(question.key).status, QuestionStatus.OPEN)
        self.assertIs(verdicts(session, Harbor())[f"assertion:{NIGHTS}"], Verdict.BLOCKED)
        approved = knowledge.answer(
            question.key, by_origin["harbor-guide"], actor="harbor-office", read=0
        )
        self.assertIs(approved.outcome, AnswerOutcome.APPROVED)
        self.assertEqual(knowledge.queue, [f"assertion:{NIGHTS}"])
        self.assertIs(verdicts(session, Harbor())[f"assertion:{NIGHTS}"], Verdict.PASSED)
        self.assertEqual(session.maturity(BOOK, "skipper").verification, "verified")
        draft = session.drafts()[0]
        self.assertEqual(draft.constraints, (f"decision:{NIGHTS}",))

    def test_approved_rule_contradicted_by_the_application_fails(self) -> None:
        session = seed()
        knowledge = session.knowledge
        knowledge.grant("library-board", "*")
        question = knowledge.open_for(PACKETS)
        assert question is not None
        stated = next(h.key for h in knowledge.hypotheses(PACKETS) if h.origin == "member-guide")
        knowledge.answer(question.key, stated, actor="library-board", read=0)
        result = next(
            r for r in session.verify(SeedLibrary()) if r.assertion == f"assertion:{PACKETS}"
        )
        self.assertIs(result.verdict, Verdict.FAILED)
        self.assertEqual(result.reasons, ("5 rejected",))
        self.assertEqual(knowledge.decision(PACKETS), (Bound.MAX, 5))
        observed = [c for c in knowledge.alternatives(PACKETS) if c.kind is Kind.OBSERVED]
        self.assertEqual([c.value for c in observed], ["max 3"])

    def test_late_correction_requires_the_current_revision(self) -> None:
        session = seed()
        knowledge = session.knowledge
        knowledge.grant("library-board", PACKETS)
        question = knowledge.open_for(PACKETS)
        assert question is not None
        keys = {h.origin: h.key for h in knowledge.hypotheses(PACKETS)}
        knowledge.answer(question.key, keys["member-guide"], actor="library-board", read=0)
        with self.assertRaises(ValueError):
            knowledge.answer(question.key, keys["probe"], actor="library-board", read=0)
        knowledge.answer(question.key, keys["probe"], actor="library-board", read=1)
        self.assertEqual(knowledge.decision(PACKETS), (Bound.MAX, 3))
        history = knowledge.question_history(question.key)
        self.assertEqual([q.status for q in history][0], QuestionStatus.OPEN)
        self.assertEqual([q.decision for q in history][1:], [keys["member-guide"], keys["probe"]])
        self.assertIs(verdicts(session, SeedLibrary())[f"assertion:{PACKETS}"], Verdict.PASSED)


class ChangeTests(unittest.TestCase):
    RELABEL = {"Submit request": "Send request", "Approve loan": "Confirm loan"}

    def test_changed_labels_revise_the_same_actions_and_keep_the_failure(self) -> None:
        session = seed()
        baseline = session.model.baseline()
        original = session.drafts()[0]
        relabelled = SeedLibrary(release="seed-library 1.1", labels=self.RELABEL)
        session.explore(relabelled, SEED_DEMOS)
        changes = {c.action: (c.before, c.after) for c in session.label_changes}
        self.assertEqual(
            changes,
            {LOAN: ("Submit request", "Send request"), APPROVE: ("Approve loan", "Confirm loan")},
        )
        self.assertEqual(
            {(f.demonstration, f.step, str(f.locator)) for f in session.failures},
            {(2, 2, "button:Submit request"), (3, 2, "button:Approve loan")},
        )
        pinned = next(ref for ref in baseline.concepts if ref.key == LOAN)
        self.assertEqual(session.model.at(pinned).attribute("label"), "Submit request")
        self.assertEqual(session.drafts()[0], original)
        results = {r.assertion: r for r in session.verify(relabelled)}
        postcondition = results["assertion:demonstration-0:postcondition"]
        self.assertIs(postcondition.verdict, Verdict.INCONCLUSIVE)
        self.assertTrue(postcondition.reasons[0].startswith("automation:"))

    def test_label_change_feeds_a_locator_only_repair_proposal(self) -> None:
        session = seed()
        procedure = to_procedure(session.drafts()[0], SEED_SCOPE)
        session.explore(SeedLibrary(release="seed-library 1.1", labels=self.RELABEL))
        change = next(c for c in session.label_changes if c.action == LOAN)
        failure = Failure(procedure, 2, "locator matched no visible element")
        repair = propose(failure, f"button:{change.after}")
        self.assertEqual(repair.candidate.steps[2].locator, "button:Send request")
        self.assertEqual(repair.candidate.steps[2].assertion, procedure.steps[2].assertion)

    def test_genuine_regression_is_not_a_label_change(self) -> None:
        session = seed()
        broken = SeedLibrary(release="seed-library 1.1", approval_works=False)
        session.explore(broken)
        self.assertEqual(session.label_changes, [])
        regressed = session.model.concept("action:/loans/{id}|button|none|/loans/{id}")
        assert regressed is not None
        self.assertEqual(regressed.attribute("label"), "Approve loan")
        self.assertEqual(session.maturity(APPROVE, "curator").freshness, "stale")
        results = verdicts(session, broken)
        self.assertIs(results["assertion:demonstration-1:postcondition"], Verdict.FAILED)

    def test_old_evidence_does_not_verify_a_new_release(self) -> None:
        session = harbor()
        session.knowledge.grant("harbor-office", NIGHTS)
        question = session.knowledge.open_for(NIGHTS)
        assert question is not None
        guide = next(
            h.key for h in session.knowledge.hypotheses(NIGHTS) if h.origin == "harbor-guide"
        )
        session.knowledge.answer(question.key, guide, actor="harbor-office", read=0)
        session.verify(Harbor())
        self.assertEqual(session.maturity(BOOK, "skipper").verification, "verified")
        session.explore(Harbor(release="harbor-desk 4.3"))
        self.assertEqual(session.maturity(BOOK, "skipper").verification, "unverified")
        stricter = Harbor(release="harbor-desk 4.3", minimum_nights=3)
        results = {r.assertion: r for r in session.verify(stricter)}
        self.assertIs(results[f"assertion:{NIGHTS}"].verdict, Verdict.FAILED)
        self.assertEqual(results[f"assertion:{NIGHTS}"].reasons, ("2 rejected",))
        self.assertEqual(session.maturity(BOOK, "skipper").verification, "failed")


class ControlTests(unittest.TestCase):
    def test_learner_has_no_target_vocabulary(self) -> None:
        # "member" is omitted: the frozen sources use it generically ("enum members").
        vocabulary = (
            "variet", "packet", "loan", "curator", "seed", "tomato",
            "berth", "vessel", "harbor", "skipper", "reservation", "night", "tide",
        )  # fmt: skip
        for name in FROZEN:
            source = (PACKAGE / name).read_text().lower()
            for token in vocabulary:
                self.assertNotIn(token, source, f"{token} in {name}")

    def test_import_boundaries(self) -> None:
        def imports(path: Path) -> set[str]:
            tree = ast.parse(path.read_text())
            return {
                node.module
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module is not None
            } | {
                alias.name
                for node in ast.walk(tree)
                if isinstance(node, ast.Import)
                for alias in node.names
            }

        for name in FROZEN:
            for module in imports(PACKAGE / name):
                self.assertNotIn("targets", module, name)
                self.assertNotIn("evaluation", module, name)
        for path in (PACKAGE / "targets").glob("*.py"):
            internal = {m for m in imports(path) if m.startswith("experiments")}
            self.assertTrue(
                internal
                <= {"experiments.p04_discovery.port", "experiments.p04_discovery.targets.common"},
                path.name,
            )
        for path in (PACKAGE / "evaluation").glob("*.py"):
            internal = {m for m in imports(path) if m.startswith("experiments")}
            self.assertTrue(
                all(m.startswith("experiments.p04_discovery.evaluation") for m in internal),
                path.name,
            )

    def test_discovery_is_deterministic_and_order_independent(self) -> None:
        self.assertEqual(seed().export(), seed().export())

        def shape(session: Session) -> tuple[set[str], set[str]]:
            return (
                {f"{c.key}={c.label}" for c in session.model.concepts()},
                {r.key for r in session.model.relationships()},
            )

        self.assertEqual(shape(seed()), shape(seed(SeedLibrary(reverse=True))))
        self.assertEqual(shape(harbor()), shape(harbor(Harbor(reverse=True))))

    def test_budget_exhaustion_leaves_rules_inconclusive(self) -> None:
        session = seed(limits=Limits(max_actions=4))
        coverage = session.coverage[-1]
        self.assertFalse(coverage.complete)
        self.assertEqual(coverage.unexplored, 4)
        statuses = {h.status for h in session.knowledge.hypotheses(PACKETS)}
        self.assertEqual(statuses, {HypothesisStatus.INCONCLUSIVE})
        self.assertEqual(session.knowledge.questions(), ())

    def test_demonstration_values_are_parameters_not_constraints(self) -> None:
        for session, subject, value in ((seed(), PACKETS, "2"), (harbor(), NIGHTS, "3")):
            draft = session.drafts()[0]
            parameters = [p for step in draft.steps for p in step.parameters]
            self.assertTrue(all(p.kind is ParameterKind.DEMONSTRATED for p in parameters))
            self.assertIn(value, {p.demonstrated for p in parameters})
            self.assertEqual(draft.constraints, ())
            claimed = {c.value for c in session.knowledge.alternatives(subject)}
            self.assertFalse({f"max {value}", f"min {value}"} & claimed)

    def test_fresh_datasets_are_unseen_and_reproducible(self) -> None:
        for app, sample in ((SeedLibrary(), {name for name, _ in SAMPLE}), (Harbor(), set())):
            first = app.reset(dataset="fresh-7", role=app.profile().roles[0])
            again = app.reset(dataset="fresh-7", role=app.profile().roles[0])
            other = app.reset(dataset="fresh-8", role=app.profile().roles[0])
            rows = {e.label for e in first.elements if e.control is Control.ROW}
            self.assertEqual(first, again)
            self.assertNotEqual(first, other)
            self.assertTrue(rows)
            self.assertFalse(rows & sample)
            self.assertNotIn("fresh-7", app.profile().datasets)


if __name__ == "__main__":
    unittest.main()
