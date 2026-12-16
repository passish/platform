"""Contract tests for the frozen P04 discovery learner, model, port and limits (#110).

The port double below is a deliberately tiny generic application used only to check
the learner contract. It is not one of the two evaluation targets.
"""

import hashlib
import json
import unittest
from collections.abc import Mapping
from pathlib import Path

from experiments.p04_discovery.knowledge import (
    AnswerOutcome,
    Bound,
    HypothesisStatus,
    Knowledge,
    QuestionStatus,
    Verdict,
)
from experiments.p04_discovery.learner import (
    Demonstration,
    Session,
    Statement,
    template,
    to_procedure,
)
from experiments.p04_discovery.limits import Budget, BudgetExhausted, Limits
from experiments.p04_discovery.model import (
    ConceptKind,
    Model,
    Ref,
    RelationKind,
    StaleRevision,
)
from experiments.p04_discovery.port import (
    Control,
    Element,
    InputKind,
    Locator,
    LocatorError,
    Observation,
    Profile,
)
from experiments.p04_learning.claims import Kind, Scope

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_discovery"
SCOPE = Scope("tenant-synthetic-a", "product-synthetic-toy")


class Toy:
    """Generic port double: a list, a form with a hidden cap and a detail screen."""

    def __init__(self, *, save: str = "Save", release: str = "toy 1", cap: int = 4) -> None:
        self._save = save
        self._release = release
        self._cap = cap
        self._items: list[dict[str, str]] = []
        self._route = "/things"
        self._alert = ""

    def profile(self) -> Profile:
        return Profile(roles=("user",), datasets=("none", "some"))

    def reset(self, *, dataset: str, role: str) -> Observation:
        if role != "user":
            raise ValueError("unknown role")
        size = 3 if dataset == "some" else 0
        self._items = [
            {"title": f"Thing {n}", "size": "1", "state": "open", "_hidden": "x"}
            for n in range(1, size)
        ]
        self._route = "/things"
        self._alert = ""
        return self._render()

    def _render(self) -> Observation:
        nav = (Element(Control.LINK, "All things", target="/things"),)
        if self._route == "/things":
            rows = tuple(
                Element(Control.ROW, item["title"], target=f"/things/{n + 1}")
                for n, item in enumerate(self._items)
            )
            elements = (
                Element(Control.HEADING, "Things"),
                *nav,
                *rows,
                Element(Control.BUTTON, "New thing"),
            )
        elif self._route == "/things/new":
            elements = (
                Element(Control.HEADING, "New thing"),
                *nav,
                Element(Control.FIELD, "Title", name="title", input=InputKind.TEXT),
                Element(Control.FIELD, "Size", name="size", input=InputKind.NUMBER),
                Element(Control.BUTTON, self._save),
            )
            if self._alert:
                elements = (*elements, Element(Control.ALERT, self._alert))
        else:
            item = self._items[int(self._route.rsplit("/", 1)[1]) - 1]
            buttons = (Element(Control.BUTTON, "Mark done"),) if item["state"] == "open" else ()
            elements = (
                Element(Control.HEADING, item["title"]),
                *nav,
                Element(Control.TEXT, "Size", value=item["size"]),
                Element(Control.TEXT, "State", value=item["state"]),
                *buttons,
            )
        return Observation(self._route, self._release, "user", elements)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        current = self._render()
        matches = [
            e for e in current.elements if e.control is locator.control and e.label == locator.label
        ]
        if len(matches) != 1:
            raise LocatorError(f"{locator} matched {len(matches)} elements")
        element = matches[0]
        self._alert = ""
        if element.control in (Control.LINK, Control.ROW):
            self._route = element.target
        elif element.label == "New thing":
            self._route = "/things/new"
        elif element.label == "Mark done":
            self._items[int(self._route.rsplit("/", 1)[1]) - 1]["state"] = "done"
        elif element.label == self._save:
            size = inputs.get("size", "")
            if not size.isdigit() or not 1 <= int(size) <= self._cap:
                self._alert = "Check the size"
            else:
                self._items.append(
                    {"title": inputs.get("title", ""), "size": size, "state": "open"}
                )
                self._route = f"/things/{len(self._items)}"
        return self._render()


SAVE_STEP = (Locator(Control.BUTTON, "Save"), (("size", "2"), ("title", "Demo")))
DEMO = Demonstration(
    source="guide",
    role="user",
    dataset="some",
    steps=((Locator(Control.BUTTON, "New thing"), ()), SAVE_STEP),
    statements=(Statement("guide", 1, "size", Bound.MAX, 9),),
)
SUBJECT = "field:/things/new#size"
SUBMIT = "action:/things/new|button|create|/things/{id}"


def discovered(app: Toy | None = None, limits: Limits | None = None) -> Session:
    session = Session(SCOPE, limits or Limits())
    session.explore(app or Toy(), (DEMO,))
    return session


class PortTests(unittest.TestCase):
    def test_elements_reject_misplaced_attributes(self) -> None:
        with self.assertRaises(ValueError):
            Element(Control.BUTTON, "Go", name="x")
        with self.assertRaises(ValueError):
            Element(Control.FIELD, "Size", name="size")
        with self.assertRaises(ValueError):
            Element(Control.LINK, "Home", target="relative")
        with self.assertRaises(ValueError):
            Locator(Control.TEXT, "Size")
        with self.assertRaises(ValueError):
            Profile(roles=("a", "a"), datasets=("d",))

    def test_template_generalizes_only_identifier_segments(self) -> None:
        self.assertEqual(template("/things/12"), "/things/{id}")
        self.assertEqual(template("/docks/D-4/book"), "/docks/{id}/book")
        self.assertEqual(template("/things/new"), "/things/new")


class LimitsTests(unittest.TestCase):
    def test_budget_stops_before_exceeding(self) -> None:
        budget = Budget(2)
        budget.spend()
        budget.spend()
        with self.assertRaises(BudgetExhausted):
            budget.spend()
        self.assertEqual(budget.used, 2)
        with self.assertRaises(ValueError):
            Limits(max_actions=0)


class ModelTests(unittest.TestCase):
    def test_revisions_are_immutable_and_stale_writes_rejected(self) -> None:
        model = Model(SCOPE)
        first = model.revise(
            kind=ConceptKind.ACTION,
            key="action:a",
            label="Save",
            attributes=(("label", "Save"),),
            evidence=("ev-1",),
            expected=0,
        )
        same = model.revise(
            kind=ConceptKind.ACTION,
            key="action:a",
            label="Save",
            attributes=(("label", "Save"),),
            evidence=("ev-2",),
            expected=1,
        )
        self.assertIs(first, same)
        self.assertEqual(model.support("action:a"), ("ev-1", "ev-2"))
        self.assertEqual(first.evidence, ("ev-1",))
        with self.assertRaises(StaleRevision):
            model.revise(
                kind=ConceptKind.ACTION,
                key="action:a",
                label="Store",
                attributes=(("label", "Store"),),
                evidence=("ev-3",),
                expected=0,
            )
        with self.assertRaises(ValueError):
            model.revise(
                kind=ConceptKind.SCREEN,
                key="action:a",
                label="x",
                attributes=(),
                evidence=("ev-3",),
                expected=1,
            )

    def test_relationships_pin_exact_revisions_and_typed_endpoints(self) -> None:
        model = Model(SCOPE)
        screen = model.revise(
            kind=ConceptKind.SCREEN,
            key="screen:/s",
            label="/s",
            attributes=(),
            evidence=("ev-1",),
            expected=0,
        )
        action = model.revise(
            kind=ConceptKind.ACTION,
            key="action:a",
            label="Save",
            attributes=(),
            evidence=("ev-1",),
            expected=0,
        )
        offers = model.relate(
            kind=RelationKind.OFFERS,
            source=screen.ref,
            target=action.ref,
            evidence=("ev-1",),
            expected=0,
        )
        baseline = model.baseline()
        renamed = model.revise(
            kind=ConceptKind.ACTION,
            key="action:a",
            label="Store",
            attributes=(),
            evidence=("ev-2",),
            expected=1,
        )
        self.assertEqual(model.at(offers.target).label, "Save")
        self.assertIn(Ref("action:a", 1), baseline.concepts)
        self.assertEqual(model.at(Ref("action:a", 1)).label, "Save")
        moved = model.relate(
            kind=RelationKind.OFFERS,
            source=screen.ref,
            target=renamed.ref,
            evidence=("ev-2",),
            expected=1,
        )
        self.assertEqual(moved.revision, 2)
        self.assertEqual(model.relationship_history(offers.key)[0].target.revision, 1)
        with self.assertRaises(ValueError):
            model.relate(
                kind=RelationKind.CREATES,
                source=screen.ref,
                target=action.ref,
                evidence=("ev-1",),
                expected=0,
            )
        with self.assertRaises(ValueError):
            model.relate(
                kind=RelationKind.OFFERS,
                source=screen.ref,
                target=Ref("action:a", 9),
                evidence=("ev-1",),
                expected=2,
            )


class KnowledgeTests(unittest.TestCase):
    def test_only_authorized_answers_approve_and_corrections_name_their_read(self) -> None:
        session = discovered()
        knowledge = session.knowledge
        question = knowledge.open_for(SUBJECT)
        assert question is not None
        stated, observed = sorted(question.explanations)
        self.assertNotEqual(stated, observed)
        knowledge.grant("owner", SUBJECT)
        knowledge.grant("other-owner", "field:/elsewhere#x")
        feedback = knowledge.answer(question.key, observed, actor="other-owner", read=0)
        self.assertIs(feedback.outcome, AnswerOutcome.FEEDBACK)
        self.assertIs(feedback.claim.kind, Kind.OBSERVED)
        self.assertIs(knowledge.question(question.key).status, QuestionStatus.OPEN)
        self.assertIsNone(knowledge.decision(SUBJECT))
        approved = knowledge.answer(question.key, observed, actor="owner", read=0)
        self.assertIs(approved.outcome, AnswerOutcome.APPROVED)
        self.assertEqual(knowledge.decision(SUBJECT), (Bound.MAX, 4))
        with self.assertRaises(ValueError):
            knowledge.answer(question.key, stated, actor="owner", read=0)
        knowledge.answer(question.key, stated, actor="owner", read=1)
        self.assertEqual(knowledge.decision(SUBJECT), (Bound.MAX, 9))
        kinds = {claim.key.split(":")[0]: claim.kind for claim in knowledge.alternatives(SUBJECT)}
        self.assertEqual(kinds["statement"], Kind.INFERRED)
        self.assertEqual(kinds["observation"], Kind.OBSERVED)
        self.assertEqual(kinds["decision"], Kind.APPROVED)
        with self.assertRaises(ValueError):
            knowledge.answer(question.key, "hypothesis:invented", actor="owner", read=2)

    def test_non_approved_claims_cannot_bypass_answer(self) -> None:
        knowledge = Knowledge(SCOPE)
        with self.assertRaises(ValueError):
            knowledge.claim(key="k", subject="s", value="v", kind=Kind.APPROVED, source="x")


class LearnerSmokeTests(unittest.TestCase):
    def test_screens_states_entities_and_actions(self) -> None:
        session = discovered()
        model = session.model
        screens = {c.label for c in model.concepts(ConceptKind.SCREEN)}
        self.assertEqual(screens, {"/things", "/things/new", "/things/{id}"})
        states = {c.key for c in model.concepts(ConceptKind.STATE)}
        self.assertIn("state:/things:data=empty", states)
        self.assertIn("state:/things:data=populated", states)
        self.assertIn("state:/things/new:alert=shown", states)
        self.assertEqual({c.key for c in model.concepts(ConceptKind.ENTITY)}, {"entity:things"})
        relations = {(r.kind, r.source.key, r.target.key) for r in model.relationships()}
        self.assertIn((RelationKind.CREATES, SUBMIT, "entity:things"), relations)
        self.assertIn(
            (
                RelationKind.UPDATES,
                "action:/things/{id}|button|update|/things/{id}",
                "entity:things",
            ),
            relations,
        )
        self.assertIn((RelationKind.INPUTS, SUBMIT, SUBJECT), relations)
        exported = json.dumps(session.export())
        self.assertNotIn("_hidden", exported)

    def test_bounded_probe_opens_question_and_gates_only_dependent_assertion(self) -> None:
        session = discovered()
        hypotheses = {h.origin: h for h in session.knowledge.hypotheses(SUBJECT)}
        self.assertIs(hypotheses["guide"].status, HypothesisStatus.REFUTED)
        self.assertEqual(hypotheses["probe"].value, 4)
        results = {r.assertion: r for r in session.verify(Toy())}
        self.assertIs(results[f"assertion:{SUBJECT}"].verdict, Verdict.BLOCKED)
        self.assertIs(results["assertion:demonstration-0:postcondition"].verdict, Verdict.PASSED)
        question = session.knowledge.open_for(SUBJECT)
        assert question is not None
        session.knowledge.grant("owner", "*")
        session.knowledge.answer(question.key, hypotheses["probe"].key, actor="owner", read=0)
        self.assertEqual(session.knowledge.queue, [f"assertion:{SUBJECT}"])
        results = {r.assertion: r for r in session.verify(Toy())}
        self.assertIs(results[f"assertion:{SUBJECT}"].verdict, Verdict.PASSED)
        self.assertEqual(session.knowledge.queue, [])

    def test_relabel_revises_the_same_action_and_keeps_the_failure(self) -> None:
        session = discovered()
        draft = session.drafts()[0]
        self.assertEqual(draft.steps[-1].action, SUBMIT)
        self.assertEqual(draft.constraints, ())
        self.assertEqual(
            {(p.name, p.demonstrated) for p in draft.steps[-1].parameters},
            {("size", "2"), ("title", "Demo")},
        )
        procedure = to_procedure(draft, SCOPE)
        self.assertEqual(procedure.steps[-1].locator, "button:Save")
        session.explore(Toy(save="Store", release="toy 2"), (DEMO,))
        self.assertEqual(
            [(c.action, c.before, c.after) for c in session.label_changes],
            [(SUBMIT, "Save", "Store")],
        )
        self.assertEqual([f.locator for f in session.failures], [SAVE_STEP[0]])
        self.assertEqual(session.model.history(SUBMIT)[0].attribute("label"), "Save")
        maturity = session.maturity(SUBMIT, "user")
        self.assertEqual(maturity.freshness, "fresh")
        self.assertEqual(maturity.verification, "unverified")

    def test_exhausted_budget_is_reported_incomplete(self) -> None:
        session = Session(SCOPE, Limits(max_actions=5))
        coverage = session.explore(Toy(), (DEMO,))
        self.assertFalse(coverage.complete)
        self.assertGreater(coverage.unexplored, 0)
        self.assertEqual(coverage.used, 5)

    def test_exploration_is_deterministic(self) -> None:
        self.assertEqual(discovered().export(), discovered().export())


class FreezeTests(unittest.TestCase):
    def test_frozen_learner_files_match_the_manifest(self) -> None:
        manifest = json.loads((PACKAGE / "freeze.json").read_text())
        for name, digest in manifest["files"].items():
            actual = hashlib.sha256((PACKAGE / name).read_bytes()).hexdigest()
            self.assertEqual(actual, digest, name)


if __name__ == "__main__":
    unittest.main()
