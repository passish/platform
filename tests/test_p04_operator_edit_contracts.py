"""Contract tests for attributed operator input edits (#127).

They use the generic #111 port double only, never the two public evaluation targets,
so the edit interfaces were frozen before any measurement on those targets.
"""

from __future__ import annotations

import ast
import hashlib
import json
import unittest
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path

from experiments.p04_clarification.ledger import Clarifications
from experiments.p04_discovery.port import Application, Locator, Observation, Profile
from experiments.p04_integration.attempts import AttemptBook, admit
from experiments.p04_integration.gate import IntegratedGate, approve_admitted
from experiments.p04_integration.pipeline import Executed, Pipeline
from experiments.p04_operator_edit.edit import (
    MAX_LENGTH,
    Edit,
    EditKind,
    Operators,
    commitment,
    current_value,
    validate,
)
from experiments.p04_operator_edit.session import EditedExecution, EditedReplay, EditLog
from experiments.p04_promotion.authority import Grants
from experiments.p04_promotion.evidence import Ledger, record_to_document
from experiments.p04_promotion.gate import VerifiedGate, approve
from experiments.p04_replay.evaluation.recorder import records
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.repair import Gate, Proposal, diagnose
from experiments.p04_replay.replay import Policy, Request, Run
from experiments.p04_resilient_replay.attempt import (
    Completion,
    Delivery,
    InterventionKind,
    Outcome,
    Phase,
)
from experiments.p04_resilient_replay.evaluation.faults import Interrupting
from experiments.p04_resilient_replay.resilient import ResilientReplayer
from tests.test_p04_replay_contracts import EXPECT, QTY, SCOPE, Harness, Shelf

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_operator_edit"
CORE = ("edit.py", "session.py")
OPERATOR = "operator-a"
REVIEWER = "reviewer-a"
RELABEL = {"Save": "Store"}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Counting:
    """Counts every port call, to show a refusal never reaches the target."""

    def __init__(self, app: Application) -> None:
        self._app = app
        self.calls = 0

    def profile(self) -> Profile:
        self.calls += 1
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        self.calls += 1
        return self._app.reset(dataset=dataset, role=role)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        self.calls += 1
        return self._app.act(locator, inputs)


class Bench:
    """The #111 double composed with #120, #121, #119, the integrated gate and edits."""

    def __init__(self) -> None:
        self.harness = Harness()
        knowledge = self.harness.session.knowledge
        self.clarifications = Clarifications(knowledge)
        self.replayer = self.harness.replayer
        self.layer = ResilientReplayer(self.replayer)
        self.ledger, self.book, self.grants = Ledger(), AttemptBook(), Grants()
        self.frozen = self.harness.gate
        self.verified = VerifiedGate(self.frozen, self.ledger, self.grants)
        self.gate = IntegratedGate(self.verified, self.book, self.clarifications)
        self.pipeline = Pipeline(self.clarifications, self.layer, self.ledger, self.book, EXPECT)
        self.operators = Operators()
        self.edits = EditedReplay(self.pipeline, self.operators, EditLog())
        self.filing = self.harness.plans[0]

    def request(self, p: Plan, dataset: str, **changes: object) -> Request:
        return replace(Request(SCOPE, p.role, dataset), **changes)  # type: ignore[arg-type]

    def edit(self, p: Plan, at: str, **changes: object) -> Edit:
        base = Edit(SCOPE, p.procedure.key, p.digest, p.role, at, 2, "s2.qty", "2", "3",
                    OPERATOR)  # fmt: skip
        return replace(base, **changes)  # type: ignore[arg-type]

    def grant(self, p: Plan) -> None:
        self.operators.grant(SCOPE, p.procedure.key, p.role, OPERATOR)

    def plain(self, p: Plan, app: Application, dataset: str) -> Executed:
        result = self.pipeline.execute(p, app, self.request(p, dataset), read=lambda: records(app))
        assert isinstance(result, Executed), result
        return result

    def edited(
        self,
        p: Plan,
        app: Shelf,
        dataset: str,
        *,
        wrap: Callable[[Application], Application] | None = None,
        **changes: object,
    ) -> EditedExecution:
        result = self.edits.execute(
            p, app, self.request(p, dataset), self.edit(p, dataset, **changes),
            read=lambda: records(app), wrap=wrap,
        )  # fmt: skip
        assert isinstance(result, EditedExecution), result
        return result

    def state(self) -> tuple[object, ...]:
        return (
            self.ledger.seals(),
            len(self.book),
            len(self.edits.log),
            frozenset(self.frozen.consumed),
            len(self.frozen.promotions),
            len(self.verified.promotions),
            len(self.gate.promotions),
            len(self.replayer.runs),
            len(self.layer.attempts),
            len(self.layer.journal.entries),
        )

    def proposal(self) -> tuple[Proposal, Run]:
        app = Shelf(release="shelf 2", labels=RELABEL)
        original = self.plain(self.filing, app, "fresh-10").attempt.run
        self.harness.session.explore(app)
        proposal = diagnose(self.filing, original, self.harness.session)
        assert isinstance(proposal, Proposal), proposal
        return proposal, original


class ValidEditTests(unittest.TestCase):
    def test_edit_replaces_one_input_and_makes_the_attempt_assisted(self) -> None:
        bench = Bench()
        bench.grant(bench.filing)
        before = (bench.filing.digest, tuple(s.assertion for s in bench.filing.procedure.steps))
        reference = bench.plain(bench.filing, Shelf(), "fresh-30")
        result = bench.edited(bench.filing, Shelf(), "fresh-31")
        attempt, binding = result.executed.attempt, result.binding
        self.assertIs(attempt.outcome, Outcome.PASSED)
        self.assertIs(attempt.completion, Completion.ASSISTED)
        (intervention,) = attempt.interventions
        self.assertEqual((intervention.actor, intervention.step), (OPERATOR, 2))
        self.assertIs(intervention.kind, InterventionKind.APPROVED)
        self.assertIn(binding.record.id, intervention.reason)
        self.assertEqual(dict(attempt.run.bindings)["s2.qty"], "3")
        sent = [d.inputs for d in attempt.dispatches if d.phase is Phase.INTENT and d.step == 2]
        self.assertEqual(dict(sent[0])["qty"], "3")
        self.assertEqual(attempt.dispatches[-2].actor, OPERATOR)
        self.assertEqual(
            before, (bench.filing.digest, tuple(s.assertion for s in bench.filing.procedure.steps))
        )
        self.assertTrue(binding.dispatched)
        self.assertIs(binding.completion, Completion.ASSISTED)
        record = binding.record
        self.assertIs(record.kind, EditKind.REPLACE_INPUT)
        self.assertEqual((record.actor, record.step, record.slot), (OPERATOR, 2, "s2.qty"))
        self.assertEqual(record.before, commitment(record.id, "s2.qty", "2"))
        self.assertEqual(record.after, commitment(record.id, "s2.qty", "3"))
        document = record.document()
        self.assertNotIn("2", document.values())
        self.assertNotIn("3", document.values())
        self.assertEqual(json.loads(json.dumps(document)), document)
        # the evaluator record is attested independently and carries no edit fields
        evidence = record_to_document(result.executed.evidence)
        plain = record_to_document(reference.evidence)
        self.assertEqual(set(evidence), set(plain))
        self.assertEqual(str(result.executed.evidence.verdict), "verified")
        self.assertIsNone(bench.edits.log.for_run(reference.attempt.run.id))

    def test_current_value_is_what_the_replayer_dispatches(self) -> None:
        bench = Bench()
        p = bench.filing
        slot = next(s for s in p.slots if s.name == "s2.qty")
        for dataset, policy in (("fresh-40", Policy.DEMONSTRATED), ("fresh-41", Policy.BOUNDARY)):
            request = bench.request(p, dataset, policy=policy)
            app = Shelf()
            result = bench.pipeline.execute(p, app, request, read=lambda app=app: records(app))
            assert isinstance(result, Executed)
            run = result.attempt.run
            self.assertEqual(dict(run.bindings)["s2.qty"], current_value(p, slot, request))

    def test_boundary_policy_requires_the_boundary_value_as_expected(self) -> None:
        bench = Bench()
        bench.grant(bench.filing)
        request = bench.request(bench.filing, "fresh-42", policy=Policy.BOUNDARY)
        edit = bench.edit(bench.filing, "fresh-42", expected="4", replacement="1")
        validated = validate(
            edit, bench.filing, request, operators=bench.operators,
            knowledge=bench.harness.session.knowledge, edit_id="edit-0001",
        )  # fmt: skip
        self.assertEqual(validated.request.overrides, (("s2.qty", "1"),))
        self.assertIs(validated.request.policy, Policy.BOUNDARY)
        with self.assertRaisesRegex(ValueError, "stale edit"):
            validate(
                bench.edit(bench.filing, "fresh-42"), bench.filing, request,
                operators=bench.operators, knowledge=bench.harness.session.knowledge,
                edit_id="edit-0001",
            )  # fmt: skip


class RefusalTests(unittest.TestCase):
    def test_every_refusal_happens_before_dispatch_and_changes_nothing(self) -> None:
        bench = Bench()
        p = bench.filing
        bench.grant(p)
        bench.operators.grant(SCOPE, p.procedure.key, "checker", "operator-checker")
        bench.operators.grant(SCOPE, p.procedure.key, p.role, "operator-revoked")
        bench.operators.revoke(SCOPE, p.procedure.key, p.role, "operator-revoked")
        other = replace(SCOPE, tenant="tenant-double-other")
        d = "fresh-50"
        cases: dict[str, tuple[Request, Edit, str]] = {
            "stale expected value": (bench.request(p, d), bench.edit(p, d, expected="1"), "stale"),
            "unknown input": (bench.request(p, d), bench.edit(p, d, slot="s2.colour"), "unknown"),
            "input on another step": (bench.request(p, d), bench.edit(p, d, step=1), "another"),
            "step out of range": (bench.request(p, d), bench.edit(p, d, step=9), "step"),
            "boolean step": (bench.request(p, d), bench.edit(p, d, step=True), "step"),
            "row input": (
                bench.request(p, d),
                bench.edit(p, d, step=0, slot="{row-0}"),
                "unresolved",
            ),
            "choice input": (
                bench.request(p, d),
                bench.edit(p, d, slot="s2.kind", expected="Red"),
                "unresolved",
            ),
            "kind as text": (bench.request(p, d), bench.edit(p, d, kind="replace_input"), "kind"),
            "ungranted actor": (bench.request(p, d), bench.edit(p, d, actor="operator-x"), "grant"),
            "automation identity": (bench.request(p, d), bench.edit(p, d, actor="Replayer"), "aut"),
            "padded actor": (bench.request(p, d), bench.edit(p, d, actor=f" {OPERATOR}"), "padd"),
            "grant for another role": (
                bench.request(p, d),
                bench.edit(p, d, actor="operator-checker"),
                "grant",
            ),
            "revoked grant": (
                bench.request(p, d),
                bench.edit(p, d, actor="operator-revoked"),
                "grant",
            ),
            "another procedure": (
                bench.request(p, d),
                bench.edit(p, d, procedure="procedure:other"),
                "procedure",
            ),
            "stale plan digest": (
                bench.request(p, d),
                bench.edit(p, d, digest="0" * 16),
                "stale plan",
            ),
            "edit for another tenant": (
                bench.request(p, d),
                bench.edit(p, d, scope=other),
                "scope",
            ),
            "request in another role": (
                bench.request(p, d, role="checker"),
                bench.edit(p, d, role="checker"),
                "role",
            ),
            "another dataset": (bench.request(p, d), bench.edit(p, d, dataset="fresh-51"), "data"),
            "request already overridden": (
                bench.request(p, d, overrides=(("s2.qty", "1"),)),
                bench.edit(p, d),
                "limit",
            ),
            "same value": (bench.request(p, d), bench.edit(p, d, replacement="2"), "equals"),
            "outside approved bound": (
                bench.request(p, d),
                bench.edit(p, d, replacement="5"),
                "violates",
            ),
            "signed number": (bench.request(p, d), bench.edit(p, d, replacement="-1"), "decimal"),
            "leading zero": (bench.request(p, d), bench.edit(p, d, replacement="03"), "decimal"),
            "decimal point": (bench.request(p, d), bench.edit(p, d, replacement="3.0"), "decimal"),
            "padded value": (bench.request(p, d), bench.edit(p, d, replacement=" 3"), "padded"),
            "too long": (
                bench.request(p, d),
                bench.edit(p, d, replacement="1" * (MAX_LENGTH + 1)),
                "most",
            ),
            "not text": (bench.request(p, d), bench.edit(p, d, replacement=3), "text"),
        }
        for name, (request, edit, message) in cases.items():
            with self.subTest(name):
                app = Counting(Shelf())
                before = bench.state()
                with self.assertRaisesRegex(ValueError, message) as caught:
                    bench.edits.execute(p, app, request, edit, read=lambda: records(Shelf()))
                self.assertEqual(app.calls, 0)
                self.assertEqual(bench.state(), before)
                for raw in ("3", "5", "-1", "03", "3.0"):
                    self.assertNotIn(f"'{raw}'", str(caught.exception))
        # the same evidence slot then accepts a valid edit once
        result = bench.edited(p, Shelf(), d)
        self.assertIs(result.executed.attempt.completion, Completion.ASSISTED)

    def test_a_corrected_decision_leaves_the_dependency_unresolved(self) -> None:
        bench = Bench()
        p = bench.filing
        bench.grant(p)
        knowledge = bench.harness.session.knowledge
        question = knowledge.question(f"question:{QTY}")
        other = next(h.key for h in knowledge.hypotheses(QTY) if h.claim != "max 4")
        knowledge.answer(question.key, other, actor="owner", read=1)
        before, app = bench.state(), Counting(Shelf())
        with self.assertRaisesRegex(ValueError, "unresolved dependency"):
            bench.edits.execute(
                p, app, bench.request(p, "fresh-52"), bench.edit(p, "fresh-52"),
                read=lambda: records(Shelf()),
            )  # fmt: skip
        self.assertEqual((app.calls, bench.state()), (0, before))


class InterruptionTests(unittest.TestCase):
    def test_interruption_after_the_edited_dispatch_is_recorded_and_incomplete(self) -> None:
        bench = Bench()
        bench.grant(bench.filing)
        result = bench.edited(
            bench.filing, Shelf(), "fresh-60",
            wrap=lambda port: Interrupting(port, "Save", delivered=True),
        )  # fmt: skip
        attempt, binding = result.executed.attempt, result.binding
        self.assertIs(attempt.outcome, Outcome.INTERRUPTED)
        self.assertIs(attempt.delivery, Delivery.UNCONFIRMED)
        self.assertIs(attempt.completion, Completion.INCOMPLETE)
        self.assertTrue(binding.dispatched)
        self.assertEqual(len(attempt.interventions), 1)
        self.assertIs(binding.outcome, Outcome.INTERRUPTED)

    def test_interruption_before_the_edited_step_never_dispatches_the_edit(self) -> None:
        bench = Bench()
        bench.grant(bench.filing)
        result = bench.edited(
            bench.filing, Shelf(), "fresh-61",
            wrap=lambda port: Interrupting(port, "Open", delivered=False),
        )  # fmt: skip
        attempt, binding = result.executed.attempt, result.binding
        self.assertIs(attempt.outcome, Outcome.INTERRUPTED)
        self.assertFalse(binding.dispatched)
        self.assertEqual(attempt.interventions, ())
        self.assertNotIn("3", [v for d in attempt.dispatches for _, v in d.inputs])


class PromotionTests(unittest.TestCase):
    def test_edited_reproduction_is_refused_and_genuine_runs_then_promote(self) -> None:
        bench = Bench()
        proposal, _ = bench.proposal()
        candidate = proposal.candidate
        bench.grant(candidate)
        app = Shelf(release="shelf 2", labels=RELABEL)
        genuine = bench.plain(candidate, app, "fresh-11").attempt.run
        edited = bench.edited(candidate, app, "fresh-12").executed
        self.assertIs(edited.attempt.outcome, Outcome.PASSED)
        self.assertEqual(str(edited.evidence.verdict), "verified")
        mixed = (genuine, edited.attempt.run)
        bench.grants.grant(SCOPE, candidate.procedure.key, REVIEWER)
        approval = approve(
            REVIEWER, proposal, proposal.plan.procedure, mixed, bench.ledger, bench.grants
        )
        throwaway = VerifiedGate(Gate(bench.harness.session.knowledge), bench.ledger, bench.grants)
        throwaway.promote(proposal, current=proposal.plan.procedure, runs=mixed, approval=approval)
        before = bench.state()
        with self.assertRaisesRegex(ValueError, "completion assisted"):
            approve_admitted(
                REVIEWER, proposal, proposal.plan.procedure, mixed, book=bench.book,
                ledger=bench.ledger, grants=bench.grants, clarifications=bench.clarifications,
            )  # fmt: skip
        with self.assertRaisesRegex(ValueError, "completion assisted"):
            bench.gate.promote(
                proposal, current=proposal.plan.procedure, runs=mixed, approval=approval
            )
        self.assertEqual(bench.state(), before)
        second = bench.plain(candidate, app, "fresh-13").attempt.run
        runs = (genuine, second)
        approval = approve_admitted(
            REVIEWER, proposal, proposal.plan.procedure, runs, book=bench.book,
            ledger=bench.ledger, grants=bench.grants, clarifications=bench.clarifications,
        )  # fmt: skip
        result = bench.gate.promote(
            proposal, current=proposal.plan.procedure, runs=runs, approval=approval
        )
        self.assertEqual(result.promotion.promotion.procedure, proposal.repair.candidate)
        self.assertEqual(bench.frozen.consumed, {genuine.id, second.id})
        self.assertNotIn(edited.attempt.run.id, bench.frozen.consumed)

    def test_edited_original_failure_is_not_an_original_failure(self) -> None:
        bench = Bench()
        bench.grant(bench.filing)
        app = Shelf(release="shelf 2", labels=RELABEL)
        original = bench.edited(bench.filing, app, "fresh-10").executed
        self.assertIs(original.attempt.outcome, Outcome.INCONCLUSIVE)
        self.assertTrue(original.attempt.interventions)
        bench.harness.session.explore(app)
        proposal = diagnose(bench.filing, original.attempt.run, bench.harness.session)
        assert isinstance(proposal, Proposal)
        runs = tuple(
            bench.plain(proposal.candidate, app, d).attempt.run for d in ("fresh-11", "fresh-12")
        )
        bench.grants.grant(SCOPE, proposal.candidate.procedure.key, REVIEWER)
        before = bench.state()
        with self.assertRaisesRegex(ValueError, "assisted"):
            approve_admitted(
                REVIEWER, proposal, proposal.plan.procedure, runs, book=bench.book,
                ledger=bench.ledger, grants=bench.grants, clarifications=bench.clarifications,
            )  # fmt: skip
        self.assertEqual(bench.state(), before)


class KnownGapTests(unittest.TestCase):
    def test_raw_request_override_without_an_edit_is_still_admitted(self) -> None:
        """Recorded limitation: the frozen path cannot see an unattributed override."""
        bench = Bench()
        p = bench.filing
        app = Shelf()
        request = bench.request(p, "fresh-80", overrides=(("s2.qty", "3"),))
        result = bench.pipeline.execute(p, app, request, read=lambda: records(app))
        assert isinstance(result, Executed)
        self.assertIs(result.attempt.completion, Completion.AUTONOMOUS)
        self.assertEqual(admit(result.record), result.attempt.run)
        self.assertIsNone(bench.edits.log.for_run(result.attempt.run.id))


class LogTests(unittest.TestCase):
    def test_log_is_append_only_with_one_edit_per_attempt(self) -> None:
        bench = Bench()
        bench.grant(bench.filing)
        binding = bench.edited(bench.filing, Shelf(), "fresh-70").binding
        with self.assertRaisesRegex(ValueError, "already recorded"):
            bench.edits.log.append(binding)
        with self.assertRaisesRegex(ValueError, "at most one"):
            bench.edits.log.append(replace(binding, record=replace(binding.record, id="edit-9")))
        self.assertEqual(bench.edits.log.bindings(), (binding,))
        self.assertEqual(bench.edits.log.for_run(binding.run), binding)

    def test_operator_grants_refuse_wildcards_and_padding(self) -> None:
        operators = Operators()
        for name, args in {
            "padded operator": (SCOPE, "procedure:x", "writer", " a"),
            "automation": (SCOPE, "procedure:x", "writer", "replayer"),
            "blank role": (SCOPE, "procedure:x", "", "a"),
            "padded procedure": (SCOPE, " procedure:x", "writer", "a"),
        }.items():
            with self.subTest(name), self.assertRaises(ValueError):
                operators.grant(*args)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            operators.revoke(SCOPE, "procedure:x", "writer", "a")


class BoundaryTests(unittest.TestCase):
    def test_core_modules_have_no_target_vocabulary_or_target_imports(self) -> None:
        banned = ("seed", "harbor", "berth", "packet", "loan", "skipper", "curator", "scenario")
        for name in CORE:
            source = (PACKAGE / name).read_text()
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.ImportFrom):
                    module = node.module or ""
                    self.assertFalse(
                        any(b in module for b in (*banned, "targets", ".run")), (name, module)
                    )
            lowered = source.lower()
            for word in banned:
                self.assertNotIn(word, lowered, (name, word))

    def test_frozen_contracts_still_match_their_latest_manifests(self) -> None:
        manifests = {
            "p04_replay": "freeze-1.1.json",
            "p04_promotion": "freeze-1.1.json",
            "p04_clarification": "freeze-1.1.json",
            "p04_resilient_replay": "freeze.json",
        }
        for package, manifest_name in manifests.items():
            folder = ROOT / "experiments" / package
            manifest = json.loads((folder / manifest_name).read_text())
            pinned = {**manifest["files"], **manifest.get("pins", {})}
            for relative, digest in pinned.items():
                with self.subTest(f"{package}/{relative}"):
                    self.assertEqual(_sha(folder / relative), digest)
        combined = json.loads(
            (ROOT / "experiments" / "p04_acceptance_next" / "freeze-1.json").read_text()
        )
        for relative, digest in combined["sha256"].items():
            if relative.startswith("experiments/p04_integration/"):
                with self.subTest(relative):
                    self.assertEqual(_sha(ROOT / relative), digest)

    def test_this_contract_matches_its_freeze_manifest(self) -> None:
        manifest = PACKAGE / "freeze.json"
        if not manifest.exists():
            self.skipTest("not frozen yet")
        pinned = json.loads(manifest.read_text())["files"]
        for relative, digest in pinned.items():
            with self.subTest(relative):
                self.assertEqual(_sha(ROOT / relative), digest)


if __name__ == "__main__":
    unittest.main()
