"""Contract tests for bounded numeric discovery (#126), on a generic port double only.

The double below is not one of the public evaluation targets. It has forms with
different numeric limits, two disjoint ranges, two coupled fields, a visible hint, no
solution, a silent write and a write followed by an interruption. It logs every
submission and every write per reset, so duplicate writes are counted outside the
learner.
"""

import ast
import functools
import hashlib
import json
import unittest
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from experiments.p04_discovery.learner import Demonstration, Session
from experiments.p04_discovery.limits import Limits
from experiments.p04_discovery.port import (
    Control,
    Element,
    InputKind,
    Locator,
    Observation,
    Profile,
)
from experiments.p04_learning.claims import Scope
from experiments.p04_numeric_discovery.datasets import Datasets
from experiments.p04_numeric_discovery.search import (
    LADDER,
    Search,
    SearchLimits,
    SearchOutcome,
    TrialOutcome,
    assignments,
    candidates,
    classify,
)
from experiments.p04_numeric_discovery.session import CONTRACT, NumericSession

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_numeric_discovery"
FROZEN = ("__init__.py", "search.py", "session.py", "datasets.py", "protocol.json")
SCOPE = Scope("tenant-synthetic-n", "product-synthetic-forms")

Ranges = tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class Form:
    """One synthetic form: accepted ranges per number field and its write behaviour."""

    name: str
    fields: Mapping[str, Ranges]
    mode: str = "visible"  # visible | silent | interrupt
    trigger: frozenset[int] = frozenset()
    hint: str = ""
    choice: tuple[str, ...] = ()


FORMS = (
    Form("plain", {"count": ((1, 9),)}),
    Form("split", {"slot": ((4, 6), (30, 40))}),
    Form("pair", {"left": ((2, 3),), "right": ((8, 20),)}),
    Form("hinted", {"level": ((40, 42),)}, hint="41"),
    Form("never", {"size": ((1000, 1000),)}),
    Form("quiet", {"amount": ((2, 99),)}, mode="silent"),
    Form("flaky", {"units": ((3, 5),)}, mode="interrupt", trigger=frozenset({2})),
    Form("picked", {"width": ((5, 7),)}, choice=("north", "south")),
)


@dataclass
class Log:
    epoch: int = 0
    submissions: list[tuple[int, str, str, dict[str, str]]] = field(default_factory=list)
    writes: list[tuple[int, str, str, dict[str, str]]] = field(default_factory=list)


class Forms:
    """Generic resettable port double. Only ``writer`` may submit."""

    def __init__(self, forms: tuple[Form, ...] = FORMS, *, reverse: bool = False) -> None:
        self._forms = {form.name: form for form in forms}
        self._reverse = reverse
        self.log = Log()
        self._role = "writer"
        self._dataset = "blank"
        self._route = "/forms"
        self._alert = ""
        self._records: list[tuple[str, dict[str, str]]] = []

    def profile(self) -> Profile:
        return Profile(roles=("writer", "reader"), datasets=("blank",))

    def reset(self, *, dataset: str, role: str) -> Observation:
        if role not in ("writer", "reader") or dataset not in ("blank", "other"):
            raise ValueError("unknown role or dataset")
        self.log.epoch += 1
        self._role, self._dataset = role, dataset
        self._route, self._alert, self._records = "/forms", "", []
        return self._render()

    def _render(self) -> Observation:
        nav = (Element(Control.LINK, "All forms", target="/forms"),)
        parts = self._route.strip("/").split("/")
        body: list[Element] = []
        if parts == ["forms"]:
            body.append(Element(Control.HEADING, "Forms"))
            body += [
                Element(Control.LINK, f"Open {name}", target=f"/forms/{name}")
                for name in self._forms
            ]
        elif parts[0] == "forms":
            form = self._forms[parts[1]]
            body.append(Element(Control.HEADING, form.name))
            if form.hint:
                body.append(Element(Control.TEXT, "Reference", value=form.hint))
            if form.choice:
                body.append(
                    Element(
                        Control.FIELD, "Side", name="side", input=InputKind.CHOICE,
                        options=form.choice,
                    )
                )  # fmt: skip
            body += [
                Element(Control.FIELD, name.title(), name=name, input=InputKind.NUMBER)
                for name in form.fields
            ]
            if self._role == "writer":
                body.append(Element(Control.BUTTON, "Submit"))
        else:
            name, values = self._records[int(parts[1]) - 1]
            body.append(Element(Control.HEADING, "Record"))
            body.append(Element(Control.TEXT, "Form", value=name))
            body += [Element(Control.TEXT, k.title(), value=v) for k, v in sorted(values.items())]
        if self._alert:
            body.append(Element(Control.ALERT, self._alert))
        elements = (*nav, *body)
        if self._reverse:
            elements = tuple(reversed(elements))
        return Observation(self._route, "forms 1", self._role, elements)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        current = self._render()
        matches = [
            e for e in current.elements if e.control is locator.control and e.label == locator.label
        ]
        if len(matches) != 1:
            from experiments.p04_discovery.port import LocatorError

            raise LocatorError(f"{locator} matched {len(matches)}")
        element = matches[0]
        self._alert = ""
        if element.control is Control.LINK:
            self._route = element.target
            return self._render()
        form = self._forms[self._route.split("/")[2]]
        values = {name: inputs.get(name, "") for name in form.fields}
        self.log.submissions.append((self.log.epoch, self._dataset, form.name, dict(inputs)))
        accepted = all(
            value.isdigit() and any(lo <= int(value) <= hi for lo, hi in form.fields[name])
            for name, value in values.items()
        )
        triggered = form.mode == "interrupt" and any(
            value.isdigit() and int(value) in form.trigger for value in values.values()
        )
        if triggered:
            self.log.writes.append((self.log.epoch, self._dataset, form.name, values))
            raise ConnectionError("response lost after the write")
        if not accepted:
            self._alert = "Not accepted"
            return self._render()
        self.log.writes.append((self.log.epoch, self._dataset, form.name, values))
        if form.mode == "silent":
            return self._render()
        self._records.append((form.name, values))
        self._route = f"/records/{len(self._records)}"
        return self._render()


def explore(
    app: Forms | None = None,
    *,
    limits: Limits | None = None,
    search: SearchLimits | None = None,
    demonstrations: tuple[Demonstration, ...] = (),
) -> tuple[NumericSession, Forms]:
    app = app or Forms()
    session = NumericSession(SCOPE, limits, search)
    session.explore(app, demonstrations)
    return session, app


def searched(session: NumericSession, screen: str, role: str = "writer") -> Search:
    found = [s for s in session.searches if s.screen == screen and s.role == role]
    assert len(found) == 1, found
    return found[0]


@functools.cache
def baseline() -> tuple[NumericSession, Forms]:
    """One shared exploration of the default double; tests only read it."""
    return explore()


def numeric(record: dict[str, object]) -> dict[str, Any]:
    section = record["numeric"]
    assert isinstance(section, dict)
    return section


class SearchUnitTests(unittest.TestCase):
    def test_candidates_start_with_the_frozen_default_and_are_bounded(self) -> None:
        values = candidates((41, 3, 41), SearchLimits())
        self.assertEqual(values[0], 1)
        self.assertEqual(values, (1, *LADDER, 0, 41))
        self.assertEqual(len(candidates(range(100, 200), SearchLimits(max_values=5))), 5)
        self.assertEqual(candidates((), SearchLimits()), candidates((), SearchLimits()))

    def test_assignments_follow_position_diagonals_and_stop_at_the_cap(self) -> None:
        limits = SearchLimits(max_attempts=4)
        got = list(assignments(("a", "b"), (1, 2, 3), limits))
        self.assertEqual(
            got,
            [
                {"a": "1", "b": "1"},
                {"a": "1", "b": "2"},
                {"a": "2", "b": "1"},
                {"a": "1", "b": "3"},
            ],
        )
        self.assertEqual(len(list(assignments(("a",), (1, 2, 3), SearchLimits()))), 3)
        self.assertEqual(list(assignments((), (1,), SearchLimits())), [])

    def test_limits_reject_nonpositive_values(self) -> None:
        bad_values: tuple[Any, ...] = (0, -1, True, 1.5)
        for bad in bad_values:
            with self.assertRaises(ValueError):
                SearchLimits(max_values=bad)
            with self.assertRaises(ValueError):
                SearchLimits(max_attempts=bad)

    def test_classify_reads_only_visible_change(self) -> None:
        def obs(route: str, *extra: Element) -> Observation:
            return Observation(route, "r", "u", (Element(Control.HEADING, "H"), *extra))

        alert = Element(Control.ALERT, "No")
        self.assertIs(classify(obs("/a"), obs("/a", alert)), TrialOutcome.REJECTED)
        self.assertIs(classify(obs("/a"), obs("/a")), TrialOutcome.AMBIGUOUS)
        self.assertIs(classify(obs("/a"), obs("/b", alert)), TrialOutcome.AMBIGUOUS)
        self.assertIs(classify(obs("/a"), obs("/b")), TrialOutcome.ACCEPTED)
        text = Element(Control.TEXT, "Done", value="yes")
        self.assertIs(classify(obs("/a"), obs("/a", text)), TrialOutcome.ACCEPTED)


class SessionContractTests(unittest.TestCase):
    @property
    def session(self) -> NumericSession:
        return baseline()[0]

    @property
    def app(self) -> Forms:
        return baseline()[1]

    def test_is_a_session_and_keeps_the_frozen_defaults(self) -> None:
        self.assertIsInstance(self.session, Session)
        self.assertEqual(self.session.limits, Limits())
        self.assertEqual(self.session.search, SearchLimits())
        self.assertTrue(self.session.coverage[-1].complete)
        self.assertEqual(numeric(self.session.export())["contract"], CONTRACT)

    def test_finds_values_in_each_range_shape(self) -> None:
        expected = {
            "/forms/plain": {"count": "1"},
            "/forms/split": {"slot": "5"},
            "/forms/pair": {"left": "2", "right": "8"},
            "/forms/hinted": {"level": "41"},
            "/forms/picked": {"width": "5"},
        }
        for screen, values in expected.items():
            search = searched(self.session, screen)
            self.assertIs(search.outcome, SearchOutcome.FOUND, screen)
            accepted = search.accepted
            assert accepted is not None
            self.assertLessEqual(values.items(), dict(accepted.inputs).items(), screen)
            self.assertIs(search.trials[-1], accepted, screen)

    def test_a_form_with_no_solution_is_exhausted_within_its_limit(self) -> None:
        search = searched(self.session, "/forms/never")
        self.assertIs(search.outcome, SearchOutcome.EXHAUSTED)
        self.assertEqual(len(search.trials), len(candidates((), SearchLimits())))
        self.assertTrue(all(t.outcome is TrialOutcome.REJECTED for t in search.trials))
        self.assertTrue(all(t.evidence for t in search.trials))

    def test_rejections_are_kept_as_evidence_and_as_actions(self) -> None:
        search = searched(self.session, "/forms/split")
        rejected = [t for t in search.trials if t.outcome is TrialOutcome.REJECTED]
        self.assertEqual([dict(t.inputs)["slot"] for t in rejected], ["1", "2", "3"])
        for trial in rejected:
            assert trial.evidence is not None
            (item,) = self.session.evidence(trial.evidence)
            self.assertEqual(dict(item.inputs), dict(trial.inputs))
        # The frozen derivation folds rejections of a button into its successful action.
        keys = {c.key for c in self.session.model.concepts()}
        create = "action:/forms/split|button|create|/records/{id}"
        self.assertIn(create, keys)
        self.assertNotIn("action:/forms/split|button|reject|/forms/split", keys)
        support = set(self.session.model.support(create))
        self.assertLessEqual({t.evidence for t in rejected}, support)
        self.assertIn("state:/forms/split:alert=shown", keys)
        self.assertIn("action:/forms/never|button|reject|/forms/never", keys)

    def test_ambiguous_and_interrupted_submissions_stop_the_search(self) -> None:
        quiet = searched(self.session, "/forms/quiet")
        self.assertIs(quiet.outcome, SearchOutcome.AMBIGUOUS)
        self.assertEqual([dict(t.inputs)["amount"] for t in quiet.trials], ["1", "2"])
        flaky = searched(self.session, "/forms/flaky")
        self.assertIs(flaky.outcome, SearchOutcome.INTERRUPTED)
        self.assertEqual([dict(t.inputs)["units"] for t in flaky.trials], ["1", "2"])
        self.assertIsNone(flaky.trials[-1].evidence)
        self.assertIn("ConnectionError", flaky.trials[-1].detail)
        submitted = {
            name: [s[3] for s in self.app.log.submissions if s[2] == name]
            for name in ("quiet", "flaky")
        }
        self.assertNotIn({"units": "3"}, submitted["flaky"])
        self.assertEqual(len(submitted["quiet"]), 2)
        self.assertEqual(len(submitted["flaky"]), 2)

    def test_no_duplicate_write_on_any_reset_copy(self) -> None:
        per_copy: dict[tuple[int, str], int] = {}
        for epoch, _, name, _ in self.app.log.writes:
            per_copy[(epoch, name)] = per_copy.get((epoch, name), 0) + 1
        self.assertTrue(per_copy)
        self.assertEqual(max(per_copy.values()), 1)

    def test_no_submission_after_an_acceptance_in_the_same_search(self) -> None:
        for search in self.session.searches:
            outcomes = [t.outcome for t in search.trials]
            self.assertTrue(all(o is TrialOutcome.REJECTED for o in outcomes[:-1]), search)

    def test_roles_are_kept(self) -> None:
        self.assertEqual({s.role for s in self.session.searches}, {"writer"})
        keys = {r.key for r in self.session.model.relationships()}
        self.assertTrue(any(k.startswith("permits:role:writer->") for k in keys))
        self.assertFalse(
            any(k.startswith("permits:role:reader->action:/forms/split|button") for k in keys)
        )

    def test_choice_fields_keep_the_frozen_value(self) -> None:
        search = searched(self.session, "/forms/picked")
        self.assertEqual(search.fields, ("width",))
        self.assertTrue(all(dict(t.inputs)["side"] == "north" for t in search.trials))

    def test_export_is_json_and_deterministic(self) -> None:
        record = self.session.export()
        self.assertEqual(json.loads(json.dumps(record)), record)
        self.assertEqual(explore()[0].export(), record)

        def shape(session: NumericSession) -> tuple[set[str], set[str]]:
            return (
                {c.key for c in session.model.concepts()},
                {r.key for r in session.model.relationships()},
            )

        self.assertEqual(shape(explore(Forms(reverse=True))[0]), shape(self.session))


class PreservationTests(unittest.TestCase):
    def test_identical_to_the_frozen_learner_when_one_is_accepted(self) -> None:
        forms = (Form("plain", {"count": ((1, 9),)}), Form("other", {"n": ((0, 4),)}))
        frozen = Session(SCOPE)
        frozen.explore(Forms(forms))
        searching, _ = explore(Forms(forms))
        record = searching.export()
        searches = numeric(record)["searches"]
        del record["numeric"]
        self.assertEqual(record, frozen.export())
        self.assertEqual({s["outcome"] for s in searches}, {"found"})
        self.assertTrue(all(len(s["trials"]) == 1 for s in searches))

    def test_demonstrated_values_are_never_searched_or_replaced(self) -> None:
        steps = (
            (Locator(Control.LINK, "Open split"), ()),
            (Locator(Control.BUTTON, "Submit"), (("slot", "31"),)),
        )
        rejected = (
            (Locator(Control.LINK, "Open plain"), ()),
            (Locator(Control.BUTTON, "Submit"), (("count", "70"),)),
        )
        session, app = explore(
            demonstrations=(
                Demonstration("guide", "writer", "blank", steps),
                Demonstration("guide", "writer", "blank", rejected),
            )
        )
        screens = {s.screen for s in session.searches}
        self.assertNotIn("/forms/split", screens)
        self.assertNotIn("/forms/plain", screens)
        split = [s[3] for s in app.log.submissions if s[2] == "split"]
        plain = [s[3] for s in app.log.submissions if s[2] == "plain"]
        self.assertTrue(split and all(v == {"slot": "31"} for v in split))
        self.assertTrue(plain and all(v == {"count": "70"} for v in plain))
        self.assertEqual(len(session.drafts()), 2)
        self.assertEqual(session.drafts()[0].steps[1].parameters[0].demonstrated, "31")

    def test_different_search_limits_bound_the_work(self) -> None:
        session, _ = explore(search=SearchLimits(max_attempts=3))
        split = searched(session, "/forms/split")
        self.assertIs(split.outcome, SearchOutcome.EXHAUSTED)
        self.assertEqual(len(split.trials), 3)
        narrow, _ = explore(search=SearchLimits(max_values=2))
        self.assertIs(searched(narrow, "/forms/hinted").outcome, SearchOutcome.EXHAUSTED)

    def test_budget_exhaustion_is_recorded_and_marks_coverage_incomplete(self) -> None:
        session, _ = explore(limits=Limits(max_actions=20))
        coverage = session.coverage[-1]
        self.assertFalse(coverage.complete)
        self.assertEqual(coverage.used, 20)
        self.assertIs(session.searches[-1].outcome, SearchOutcome.BUDGET)

    def test_dataset_adapter_exposes_and_enforces_only_named_datasets(self) -> None:
        app = Datasets(Forms(), ("other",))
        self.assertEqual(app.profile().datasets, ("other",))
        self.assertEqual(app.profile().roles, ("writer", "reader"))
        with self.assertRaises(ValueError):
            app.reset(dataset="blank", role="writer")
        session = NumericSession(SCOPE)
        session.explore(app)
        self.assertEqual({s.dataset for s in session.searches}, {"other"})


class FreezeTests(unittest.TestCase):
    def test_frozen_files_match_the_manifest(self) -> None:
        manifest = json.loads((PACKAGE / "freeze.json").read_text())
        self.assertEqual(manifest["contract"], CONTRACT)
        self.assertEqual(sorted(manifest["files"]), sorted(FROZEN))
        for name, digest in manifest["files"].items():
            self.assertEqual(hashlib.sha256((PACKAGE / name).read_bytes()).hexdigest(), digest)

    def test_protocol_matches_the_frozen_defaults(self) -> None:
        protocol = json.loads((PACKAGE / "protocol.json").read_text())
        self.assertEqual(protocol["contract"], CONTRACT)
        self.assertEqual(protocol["limits"]["search"]["max_values"], SearchLimits().max_values)
        self.assertEqual(protocol["limits"]["search"]["max_attempts"], SearchLimits().max_attempts)
        self.assertEqual(protocol["limits"]["discovery"]["max_actions"], Limits().max_actions)
        self.assertEqual(protocol["candidates"]["ladder"], list(LADDER))

    def test_no_target_vocabulary_and_narrow_imports(self) -> None:
        vocabulary = (
            "variet", "packet", "loan", "curator", "seed", "tomato",
            "berth", "vessel", "harbor", "skipper", "reservation", "night", "tide",
        )  # fmt: skip
        allowed = {
            "experiments.p04_discovery.learner",
            "experiments.p04_discovery.limits",
            "experiments.p04_discovery.port",
            "experiments.p04_learning.claims",
            "experiments.p04_numeric_discovery.search",
        }
        for path in PACKAGE.glob("*.py"):
            source = path.read_text()
            for token in vocabulary:
                self.assertNotIn(token, source.lower(), f"{token} in {path.name}")
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.ImportFrom) and node.module is not None:
                    if node.module.startswith("experiments"):
                        self.assertIn(node.module, allowed, path.name)
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith("experiments"), path.name)


if __name__ == "__main__":
    unittest.main()
