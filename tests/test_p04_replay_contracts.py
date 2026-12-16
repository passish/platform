"""Contract tests for fresh-data replay and governed repair (#111).

They use a tiny generic port double, never the two evaluation targets, so the replay
interfaces could be frozen before any measurement on those targets.
"""

import ast
import hashlib
import json
import random
import unittest
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from experiments.p04_discovery.knowledge import Bound
from experiments.p04_discovery.learner import Demonstration, Session, Statement
from experiments.p04_discovery.port import (
    Control,
    Element,
    InputKind,
    Locator,
    LocatorError,
    Observation,
    Profile,
)
from experiments.p04_learning.claims import Scope
from experiments.p04_replay.evaluation.expectations import Expectation, Sent
from experiments.p04_replay.evaluation.faults import DoubleDelivery
from experiments.p04_replay.evaluation.recorder import Recorder, Snapshot, records
from experiments.p04_replay.evaluation.verifier import distinct, verify
from experiments.p04_replay.maturity import Stage, measure
from experiments.p04_replay.plan import Plan, SlotKind, plan
from experiments.p04_replay.repair import Gate, Proposal, Review, diagnose
from experiments.p04_replay.replay import Policy, Replayer, Request, Run, Status

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_replay"
CORE = ("plan.py", "replay.py", "repair.py", "maturity.py")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


SCOPE = Scope("tenant-double", "product-double")
B, R, L = Control.BUTTON, Control.ROW, Control.LINK


@dataclass(slots=True)
class _Item:
    name: str
    count: int


@dataclass(slots=True)
class _Entry:
    item: int
    qty: int
    kind: str
    status: str = "open"


@dataclass(slots=True)
class _State:
    items: list[_Item] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    entries: list[_Entry] = field(default_factory=list)


class Shelf:
    """Generic double: writers file entries against items; checkers mark entries."""

    def __init__(
        self, *, release: str = "shelf 1", labels: Mapping[str, str] | None = None,
        limit: int = 4, check_works: bool = True,
    ) -> None:  # fmt: skip
        self._release, self._labels = release, dict(labels or {})
        self._limit, self._check_works = limit, check_works
        self._state, self._role, self._route, self._alert = _State(), "writer", "/items", ""

    def profile(self) -> Profile:
        return Profile(("writer", "checker"), ("empty", "sample"))

    def reset(self, *, dataset: str, role: str) -> Observation:
        state = _State()
        if dataset.startswith("fresh-"):
            rng = random.Random(int(dataset.removeprefix("fresh-")))
            names = sorted({f"Item {rng.choice('KLMNOP')}{rng.randint(1, 99)}" for _ in range(3)})
            state.items = [_Item(n, rng.randint(5, 9)) for n in names]
            state.kinds = sorted({rng.choice(("Teal", "Ochre", "Slate", "Plum")) for _ in range(3)})
            state.entries = [_Entry(1, 1, state.kinds[0])]
        elif dataset == "sample":
            state.items = [_Item("Alpha", 5), _Item("Beta", 6)]
            state.kinds = ["Red", "Blue"]
            state.entries = [_Entry(2, 1, "Blue")]
        self._state, self._role, self._route, self._alert = state, role, "/items", ""
        return self._render()

    def _l(self, text: str) -> str:
        return str(self._labels.get(text, text))

    def _render(self) -> Observation:
        parts = self._route.strip("/").split("/")
        body: list[Element] = [
            Element(L, self._l("Items"), target="/items"),
            Element(L, self._l("Entries"), target="/entries"),
        ]
        if parts == ["items"]:
            body += [
                Element(R, i.name, target=f"/items/{n + 1}")
                for n, i in enumerate(self._state.items)
            ]
        elif parts[0] == "items" and len(parts) == 2:
            body.append(
                Element(
                    Control.TEXT, "Count", value=str(self._state.items[int(parts[1]) - 1].count)
                )
            )
            if self._role == "writer":
                body.append(Element(B, self._l("Open")))
        elif parts[0] == "items":
            body += [
                Element(Control.FIELD, "Qty", name="qty", input=InputKind.NUMBER),
                Element(Control.FIELD, "Kind", name="kind", input=InputKind.CHOICE,
                        options=tuple(self._state.kinds)),
                Element(B, self._l("Save")),
            ]  # fmt: skip
        elif parts == ["entries"]:
            body += [
                Element(R, f"Entry {n + 1}", target=f"/entries/{n + 1}")
                for n in range(len(self._state.entries))
            ]
        else:
            entry = self._state.entries[int(parts[1]) - 1]
            body.append(Element(Control.TEXT, "Status", value=entry.status))
            if self._role == "checker" and entry.status == "open":
                body.append(Element(B, self._l("Check")))
        if self._alert:
            body.append(Element(Control.ALERT, self._alert))
        return Observation(self._route, self._release, self._role, tuple(body))

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        found = [
            e for e in self._render().elements
            if e.control is locator.control and e.label == locator.label
        ]  # fmt: skip
        if len(found) != 1:
            raise LocatorError(f"{locator} matched {len(found)} visible elements")
        element, self._alert = found[0], ""
        if element.control in (L, R):
            self._route = element.target
            return self._render()
        action = {self._l(t): t for t in ("Open", "Save", "Check")}[element.label]
        parts = self._route.strip("/").split("/")
        if action == "Open":
            self._route += "/form"
        elif action == "Save":
            qty = inputs.get("qty", "")
            item = self._state.items[int(parts[1]) - 1]
            if not qty.isdigit() or not 1 <= int(qty) <= min(self._limit, item.count):
                self._alert = "Not saved"
            else:
                item.count -= int(qty)
                self._state.entries.append(_Entry(int(parts[1]), int(qty), inputs.get("kind", "")))
                self._route = f"/entries/{len(self._state.entries)}"
        elif self._check_works:
            self._state.entries[int(parts[1]) - 1].status = "checked"
        return self._render()


FILE = Demonstration(
    source="writer-notes",
    role="writer",
    dataset="sample",
    steps=(
        (Locator(R, "Alpha"), ()),
        (Locator(B, "Open"), ()),
        (Locator(B, "Save"), (("kind", "Red"), ("qty", "2"))),
    ),
    statements=(Statement("writer-notes", 2, "qty", Bound.MAX, 5),),
)
CHECK = Demonstration(
    source="checker-notes",
    role="checker",
    dataset="sample",
    steps=((Locator(L, "Entries"), ()), (Locator(R, "Entry 1"), ()), (Locator(B, "Check"), ())),
)
SAVE = "action:/items/{id}/form|button|create|/entries/{id}"
CHECKED = "action:/entries/{id}|button|update|/entries/{id}"
QTY = "field:/items/{id}/form#qty"


def _file(sent: Sent, before: Snapshot, after: Snapshot) -> list[str]:
    names = [i["name"] for i in before["items"]]
    if not sent.rows or sent.rows[0] not in names or "qty" not in sent.inputs:
        return ["item or quantity not delivered"]
    added = after["entries"][len(before["entries"]) :]
    want = {"item": names.index(sent.rows[0]) + 1, "qty": int(sent.inputs["qty"]),
            "kind": sent.inputs["kind"], "status": "open"}  # fmt: skip
    return [] if added == [want] else [f"added {added}"]


def _check(sent: Sent, before: Snapshot, after: Snapshot) -> list[str]:
    index = int(sent.rows[0].removeprefix("Entry ")) - 1 if sent.rows else -1
    want = [dict(e) for e in before["entries"]]
    if 0 <= index < len(want):
        want[index]["status"] = "checked"
    return [] if after["entries"] == want and want != before["entries"] else ["not checked"]


EXPECT = {SAVE: Expectation(SAVE, {"entries": 1}, _file), CHECKED: Expectation(CHECKED, {}, _check)}


class Harness:
    """Wires one session, replayer, gate and recorder around a double instance."""

    def __init__(self, approve: str | None = "max 4") -> None:
        self.session = Session(SCOPE)
        self.session.explore(Shelf(), (FILE, CHECK))
        if approve is not None:
            knowledge = self.session.knowledge
            knowledge.grant("owner", QTY)
            question = knowledge.open_for(QTY)
            assert question is not None
            chosen = next(h.key for h in knowledge.hypotheses(QTY) if h.claim == approve)
            knowledge.answer(question.key, chosen, actor="owner", read=0)
        seen = frozenset(e.dataset for e in self.session.evidence())
        self.replayer = Replayer(self.session.knowledge, seen)
        self.gate = Gate(self.session.knowledge)
        self.plans = [plan(self.session, d, SCOPE) for d in self.session.drafts()]

    def run(
        self,
        p: Plan,
        app: Shelf,
        dataset: str,
        *,
        role: str | None = None,
        policy: Policy = Policy.DEMONSTRATED,
        overrides: tuple[tuple[str, str], ...] = (),
    ) -> tuple[Run, str]:
        recorder = Recorder(app, lambda: records(app))
        references = recorder.references()
        mark = recorder.mark()
        request = Request(SCOPE, role or p.role, dataset, policy, overrides)
        run = self.replayer.run(p, recorder, request)
        run = self.replayer.cleanup(recorder, run)
        verification = verify(run.record(), recorder.since(mark), references, EXPECT)
        return run, verification.verdict


class PlanTests(unittest.TestCase):
    def test_rows_become_positional_slots_and_values_examples(self) -> None:
        harness = Harness()
        filing = harness.plans[0]
        self.assertEqual(filing.procedure.steps[0].locator, "row:{row-0}")
        self.assertNotIn("Alpha", str(filing.procedure))
        kinds = {s.name: (s.kind, s.demonstrated, s.ordinal) for s in filing.slots}
        self.assertEqual(kinds["{row-0}"], (SlotKind.ROW, "Alpha", 0))
        self.assertEqual(kinds["s2.kind"], (SlotKind.CHOICE, "Red", 0))
        self.assertEqual(kinds["s2.qty"], (SlotKind.NUMBER, "2", None))
        (pinned,) = filing.constraints
        self.assertEqual((pinned.subject, pinned.revision, pinned.value), (QTY, 1, 4))
        self.assertEqual(filing.demonstration_dataset, "sample")

    def test_unapproved_subject_pins_revision_zero(self) -> None:
        (pinned,) = Harness(approve=None).plans[0].constraints
        self.assertEqual((pinned.revision, pinned.bound), (0, None))


class ReplayTests(unittest.TestCase):
    def test_fresh_replays_bind_visible_rows_and_verify_effects(self) -> None:
        harness = Harness()
        filing = harness.plans[0]
        first, verdict_one = harness.run(filing, Shelf(), "fresh-1")
        second, verdict_two = harness.run(filing, Shelf(), "fresh-2", policy=Policy.BOUNDARY)
        self.assertEqual((first.status, verdict_one), (Status.PASSED, "verified"))
        self.assertEqual((second.status, verdict_two), (Status.PASSED, "verified"))
        self.assertNotEqual(dict(first.bindings)["{row-0}"], dict(second.bindings)["{row-0}"])
        self.assertEqual(dict(second.bindings)["s2.qty"], "4")
        self.assertTrue(first.cleaned and second.cleaned)

    def test_refusals_happen_before_any_interaction(self) -> None:
        harness = Harness()
        filing = harness.plans[0]
        harness.run(filing, Shelf(), "fresh-3")
        cases = (
            ("role", "fresh-4", "checker", ()),
            ("listed", "sample", None, ()),
            ("reused", "fresh-3", None, ()),
            ("violation", "fresh-4", None, (("s2.qty", "5"),)),
            ("unknown", "fresh-4", None, (("s9.x", "1"),)),
        )
        for name, dataset, role, overrides in cases:
            with self.subTest(name):
                run, verdict = harness.run(filing, Shelf(), dataset, role=role, overrides=overrides)
                self.assertEqual((run.status, verdict), (Status.REFUSED, "refused"))
        other = Request(Scope("tenant-other", "product-double"), "writer", "fresh-5")
        self.assertIs(harness.replayer.run(filing, Shelf(), other).status, Status.REFUSED)

    def test_late_correction_makes_the_plan_stale(self) -> None:
        harness = Harness()
        knowledge = harness.session.knowledge
        question = knowledge.question(f"question:{QTY}")
        other = next(h.key for h in knowledge.hypotheses(QTY) if h.claim != "max 4")
        knowledge.answer(question.key, other, actor="owner", read=1)
        run, _ = harness.run(harness.plans[0], Shelf(), "fresh-6")
        self.assertIs(run.status, Status.REFUSED)
        self.assertIn("stale decision", run.reason)

    def test_demonstrated_row_label_does_not_bind_on_fresh_data(self) -> None:
        harness = Harness()
        run, verdict = harness.run(
            harness.plans[0], Shelf(), "fresh-7", overrides=(("{row-0}", "Alpha"),)
        )
        self.assertEqual((run.status, verdict), (Status.INCONCLUSIVE, "automation"))


class RepairTests(unittest.TestCase):
    RELABEL = {"Save": "Store"}

    def _broken(self) -> tuple[Harness, Plan, Run, Shelf]:
        harness = Harness()
        filing = harness.plans[0]
        app = Shelf(release="shelf 2", labels=self.RELABEL)
        run, verdict = harness.run(filing, app, "fresh-10")
        self.assertEqual((run.status, verdict), (Status.INCONCLUSIVE, "automation"))
        return harness, filing, run, app

    def _proposal(self) -> tuple[Harness, Proposal, Shelf]:
        harness, filing, run, app = self._broken()
        self.assertIsInstance(diagnose(filing, run, harness.session), str)
        harness.session.explore(app)
        proposal = diagnose(filing, run, harness.session)
        assert isinstance(proposal, Proposal)
        return harness, proposal, app

    def test_relabel_gives_a_locator_only_proposal_after_rediscovery(self) -> None:
        _, proposal, _ = self._proposal()
        before, after = proposal.plan.procedure, proposal.repair.candidate
        self.assertEqual(after.revision, before.revision + 1)
        self.assertEqual(after.steps[2].locator, "button:Store")
        self.assertEqual([s.assertion for s in after.steps], [s.assertion for s in before.steps])
        self.assertEqual(proposal.repair.failure.procedure, before)

    def test_promotion_requires_two_fresh_verified_reviewed_runs(self) -> None:
        harness, proposal, app = self._proposal()
        candidate, original = proposal.candidate, proposal.plan.procedure
        one, v1 = harness.run(candidate, app, "fresh-11")
        two, v2 = harness.run(candidate, app, "fresh-12")
        verified = {one.id: v1 == "verified", two.id: v2 == "verified"}
        good = Review("reviewer-a", candidate.digest, (one.id, two.id), True)
        both = (one, two)
        refusals = (
            ("unreviewed", both, verified, None),
            ("automation reviewer", both, verified, replace(good, reviewer="replayer")),
            ("other digest", both, verified, replace(good, digest=proposal.plan.digest)),
            ("single run", (one,), verified, replace(good, runs=(one.id,))),
            ("unverified", both, {one.id: True, two.id: False}, good),
            ("original evidence", (one, proposal.run), verified, good),
        )
        for name, runs, marks, review in refusals:
            with self.subTest(name), self.assertRaises(ValueError):
                harness.gate.promote(
                    proposal, current=original, runs=runs, verified=marks, review=review
                )
        promoted = harness.gate.promote(
            proposal, current=original, runs=(one, two), verified=verified, review=good
        )
        self.assertEqual(promoted.procedure, proposal.repair.candidate)
        self.assertEqual(promoted.failure.procedure, original)
        self.assertIs(promoted.failed_run.status, Status.INCONCLUSIVE)
        with self.assertRaises(ValueError):
            harness.gate.promote(
                proposal, current=promoted.procedure, runs=(one, two), verified=verified,
                review=good,
            )  # fmt: skip
        maturity = measure(
            harness.session, candidate, harness.replayer.runs,
            {one.id: v1, two.id: v2}, "shelf 2", Stage.PROMOTED,
        )  # fmt: skip
        self.assertEqual(maturity.reproducibility, "reproduced on 2 fresh datasets")
        self.assertEqual((maturity.automation, maturity.freshness), ("promoted", "fresh"))

    def test_genuine_regression_gets_no_proposal(self) -> None:
        harness = Harness()
        checking = harness.plans[1]
        broken = Shelf(release="shelf 3", check_works=False)
        run, verdict = harness.run(checking, broken, "fresh-20")
        self.assertEqual((run.status, verdict), (Status.FAILED, "regression"))
        harness.session.explore(broken)
        self.assertIsInstance(diagnose(checking, run, harness.session), str)


class GateHardeningTests(unittest.TestCase):
    """Regressions for the p04-replay-1.1 gate fix (forged or reused evidence)."""

    def _evidence(self) -> tuple[Harness, Proposal, Run, Run, Review]:
        harness, proposal, app = RepairTests()._proposal()
        one, _ = harness.run(proposal.candidate, app, "fresh-11")
        two, _ = harness.run(proposal.candidate, app, "fresh-12")
        review = Review("reviewer-a", proposal.candidate.digest, (one.id, two.id), True)
        return harness, proposal, one, two, review

    def _refused(
        self, harness: Harness, proposal: Proposal, runs: tuple[Run, ...],
        verified: dict[str, bool], review: Review,
    ) -> None:  # fmt: skip
        with self.assertRaises(ValueError):
            harness.gate.promote(
                proposal, current=proposal.plan.procedure, runs=runs, verified=verified,
                review=review,
            )  # fmt: skip
        self.assertEqual(harness.gate.consumed, set())
        self.assertEqual(harness.gate.promotions, [])

    def test_forged_evidence_is_refused_and_consumes_nothing(self) -> None:
        Case = tuple[tuple[Run, ...], dict[str, bool], Review]

        def duplicate(p: Proposal, one: Run, two: Run, r: Review) -> Case:
            return (one, replace(two, id=one.id)), {one.id: True}, replace(r, runs=(one.id, one.id))

        def blank(p: Proposal, one: Run, two: Run, r: Review) -> Case:
            return (
                (one, replace(two, id=" ")),
                {one.id: True, " ": True},
                replace(r, runs=(one.id, " ")),
            )

        def original(p: Proposal, one: Run, two: Run, r: Review) -> Case:
            runs = (one, replace(two, id=p.run.id))
            return runs, {one.id: True, p.run.id: True}, replace(r, runs=(one.id, p.run.id))

        def repeated_review(p: Proposal, one: Run, two: Run, r: Review) -> Case:
            return (
                (one, two),
                {one.id: True, two.id: True},
                replace(r, runs=(one.id, two.id, two.id)),
            )

        def missing_pin(p: Proposal, one: Run, two: Run, r: Review) -> Case:
            return (one, replace(two, decisions=())), {one.id: True, two.id: True}, r

        def extra_pin(p: Proposal, one: Run, two: Run, r: Review) -> Case:
            pins = (*two.decisions, ("field:/x#y", 0))
            return (one, replace(two, decisions=pins)), {one.id: True, two.id: True}, r

        def padded_reviewer(p: Proposal, one: Run, two: Run, r: Review) -> Case:
            return (one, two), {one.id: True, two.id: True}, replace(r, reviewer=" replayer ")

        cases = (
            ("duplicate run id", duplicate), ("blank run id", blank),
            ("original failure id", original), ("duplicate review id", repeated_review),
            ("missing decision pin", missing_pin), ("extra decision pin", extra_pin),
            ("padded automation reviewer", padded_reviewer),
        )  # fmt: skip
        for name, build in cases:
            with self.subTest(name):
                harness, proposal, one, two, review = self._evidence()
                self._refused(harness, proposal, *build(proposal, one, two, review))
        with self.subTest("decision changed after the runs"):
            harness, proposal, one, two, review = self._evidence()
            knowledge = harness.session.knowledge
            question = knowledge.question(f"question:{QTY}")
            other = next(h.key for h in knowledge.hypotheses(QTY) if h.claim != "max 4")
            knowledge.answer(question.key, other, actor="owner", read=1)
            self._refused(harness, proposal, (one, two), {one.id: True, two.id: True}, review)

    def test_genuine_evidence_still_promotes_after_refusals(self) -> None:
        harness, proposal, one, two, review = self._evidence()
        verified = {one.id: True, two.id: True}
        self._refused(harness, proposal, (one, replace(two, id=one.id)), {one.id: True},
                      replace(review, runs=(one.id, one.id)))  # fmt: skip
        promoted = harness.gate.promote(
            proposal, current=proposal.plan.procedure, runs=(one, two), verified=verified,
            review=review,
        )  # fmt: skip
        self.assertEqual(promoted.procedure, proposal.repair.candidate)
        self.assertEqual(harness.gate.consumed, {one.id, two.id})


class EvaluatorControlTests(unittest.TestCase):
    def test_duplicate_delivery_is_caught(self) -> None:
        harness = Harness()
        inner = Shelf()
        recorder = Recorder(DoubleDelivery(inner, "Save"), lambda: records(inner))
        references = recorder.references()
        mark = recorder.mark()
        run = harness.replayer.run(harness.plans[0], recorder, Request(SCOPE, "writer", "fresh-30"))
        run = harness.replayer.cleanup(recorder, run)
        self.assertIs(run.status, Status.PASSED)
        verification = verify(run.record(), recorder.since(mark), references, EXPECT)
        self.assertEqual(verification.verdict, "disputed")
        self.assertFalse(verification.checks["single_write"])

    def test_missing_cleanup_and_tampered_records_are_caught(self) -> None:
        harness = Harness()
        app = Shelf()
        recorder = Recorder(app, lambda: records(app))
        references = recorder.references()
        mark = recorder.mark()
        run = harness.replayer.run(harness.plans[0], recorder, Request(SCOPE, "writer", "fresh-31"))
        lying = {**run.record(), "cleaned": True}
        self.assertFalse(verify(lying, recorder.since(mark), references, EXPECT).checks["cleanup"])
        harness.replayer.cleanup(recorder, run)
        first = replace(run.steps[0], locator="row:Other")
        tampered = replace(run, steps=(first, *run.steps[1:]), cleaned=True).record()
        result = verify(tampered, recorder.since(mark), references, EXPECT)
        self.assertEqual(result.verdict, "disputed")
        self.assertFalse(result.checks["consistent"])

    def test_distinct_start_records_are_required(self) -> None:
        harness = Harness()
        app = Shelf()
        recorder = Recorder(app, lambda: records(app))
        references = recorder.references()
        found = []
        for dataset in ("fresh-40", "fresh-41"):
            mark = recorder.mark()
            run = harness.replayer.run(
                harness.plans[0], recorder, Request(SCOPE, "writer", dataset)
            )
            run = harness.replayer.cleanup(recorder, run)
            found.append(verify(run.record(), recorder.since(mark), references, EXPECT))
        self.assertTrue(distinct(found))
        self.assertFalse(distinct([found[0], found[0]]))


class BoundaryTests(unittest.TestCase):
    def test_frozen_files_match_the_current_manifest(self) -> None:
        manifest = json.loads((PACKAGE / "freeze-1.1.json").read_text())
        self.assertEqual(manifest["contract"], "p04-replay-1.1")
        for name, expected in manifest["files"].items():
            self.assertEqual(_sha(PACKAGE / name), expected, name)

    def test_original_freeze_and_results_are_kept_as_historical_records(self) -> None:
        current = json.loads((PACKAGE / "freeze-1.1.json").read_text())
        for name, expected in current["pins"].items():
            self.assertEqual(_sha(PACKAGE / name), expected, name)
        original = json.loads((PACKAGE / "freeze.json").read_text())
        self.assertEqual(original["contract"], "p04-replay-1")
        changed = sorted(
            name for name, digest in original["files"].items()
            if current["files"][name] != digest
        )  # fmt: skip
        self.assertEqual(set(original["files"]), set(current["files"]))
        self.assertEqual(changed, current["changed_since_p04-replay-1"])
        self.assertEqual(changed, ["repair.py"])

    def test_core_has_no_target_vocabulary_or_target_imports(self) -> None:
        vocabulary = (
            "variet", "packet", "loan", "curator", "seed", "tomato", "berth", "vessel",
            "harbor", "skipper", "reservation", "night", "tide",
        )  # fmt: skip
        for name in CORE:
            source = (PACKAGE / name).read_text()
            for token in vocabulary:
                self.assertNotIn(token, source.lower(), f"{token} in {name}")
            modules = {
                n.module for n in ast.walk(ast.parse(source))
                if isinstance(n, ast.ImportFrom) and n.module is not None
            }  # fmt: skip
            for module in modules:
                self.assertNotIn("targets", module, name)
                self.assertNotIn("evaluation", module, name)

    def test_evaluator_imports_only_the_port_and_itself(self) -> None:
        for path in (PACKAGE / "evaluation").glob("*.py"):
            modules = {
                n.module or "" for n in ast.walk(ast.parse(path.read_text()))
                if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("experiments")
            }  # fmt: skip
            allowed = {"experiments.p04_discovery.port"}
            for module in modules:
                self.assertTrue(
                    module in allowed or module.startswith("experiments.p04_replay.evaluation"),
                    f"{path.name} imports {module}",
                )


if __name__ == "__main__":
    unittest.main()
