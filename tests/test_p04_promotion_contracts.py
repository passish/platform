"""Contract tests for verified repair promotion (#119).

They use the generic #111 port double only, never the two evaluation targets, so the
promotion interfaces could be frozen before any measurement on those targets.
"""

import ast
import hashlib
import inspect
import json
import unittest
from dataclasses import replace
from pathlib import Path

from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Procedure
from experiments.p04_promotion.authority import Grants
from experiments.p04_promotion.evidence import (
    EvidenceRecord,
    Ledger,
    Observer,
    Order,
    Verdict,
    attest,
    record_from_document,
    record_to_document,
)
from experiments.p04_promotion.gate import (
    Approval,
    VerifiedGate,
    approve,
    facts_from_record,
    facts_from_run,
    order_for,
)
from experiments.p04_replay.evaluation.faults import DoubleDelivery
from experiments.p04_replay.evaluation.recorder import Recorder, records
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.repair import Gate, Proposal, Review, diagnose
from experiments.p04_replay.replay import Request, Run, Status
from tests.test_p04_replay_contracts import EXPECT, QTY, SCOPE, Harness, Shelf

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_promotion"
CORE = ("evidence.py", "authority.py", "gate.py")
REVIEWER = "reviewer-a"
OTHER = Scope("tenant-double-other", "product-double")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Bench:
    """The #111 double harness plus an evaluator ledger, grants and the verified gate."""

    def __init__(self) -> None:
        self.harness = Harness()
        self.ledger = Ledger()
        self.grants = Grants()
        self.gate = VerifiedGate(self.harness.gate, self.ledger, self.grants)

    def run(
        self,
        p: Plan,
        app: Shelf,
        dataset: str,
        *,
        order: Order | None = None,
        wrap: bool = False,
        record: bool = True,
    ) -> tuple[Run, EvidenceRecord]:
        port = DoubleDelivery(app, "Store") if wrap else app
        observer = Observer(port)
        recorder = Recorder(observer, lambda: records(app))
        references = recorder.references()
        mark, seen = recorder.mark(), observer.mark()
        run = self.harness.replayer.run(p, recorder, Request(SCOPE, p.role, dataset))
        run = self.harness.replayer.cleanup(recorder, run)
        evidence = attest(
            order or order_for(p, dataset),
            run.record(),
            recorder.since(mark),
            observer.since(seen),
            references,
            EXPECT,
        )
        if record:
            self.ledger.append(evidence)
        return run, evidence

    def proposal(self) -> tuple[Proposal, Shelf]:
        filing = self.harness.plans[0]
        app = Shelf(release="shelf 2", labels={"Save": "Store"})
        run, evidence = self.run(filing, app, "fresh-10")
        assert evidence.verdict is Verdict.AUTOMATION, evidence
        self.harness.session.explore(app)
        proposal = diagnose(filing, run, self.harness.session)
        assert isinstance(proposal, Proposal)
        return proposal, app

    def state(self) -> tuple[object, ...]:
        return (
            self.ledger.seals(),
            frozenset(self.harness.gate.consumed),
            len(self.harness.gate.promotions),
            len(self.gate.promotions),
        )


def _evidence() -> tuple[Bench, Proposal, Shelf, Run, Run, Approval]:
    bench = Bench()
    proposal, app = bench.proposal()
    one, _ = bench.run(proposal.candidate, app, "fresh-11")
    two, _ = bench.run(proposal.candidate, app, "fresh-12")
    bench.grants.grant(SCOPE, proposal.repair.candidate.key, REVIEWER)
    approval = approve(
        REVIEWER, proposal, proposal.plan.procedure, (one, two), bench.ledger, bench.grants
    )
    return bench, proposal, app, one, two, approval


class LedgerTests(unittest.TestCase):
    def test_round_trip_through_both_mappers_preserves_the_record(self) -> None:
        bench, _, _, one, _, _ = _evidence()
        record, seal = bench.ledger.get(one.id)
        self.assertEqual(record_from_document(record_to_document(record)), record)
        self.assertEqual(len(seal), 64)
        self.assertIsInstance(record.verdict, Verdict)
        self.assertIsNot(bench.ledger.get(one.id)[0], record)

    def test_append_is_once_per_run_and_edits_break_the_seal(self) -> None:
        bench, _, _, one, _, _ = _evidence()
        record, seal = bench.ledger.get(one.id)
        with self.assertRaises(ValueError):
            bench.ledger.append(replace(record, role="checker"))
        self.assertEqual(bench.ledger.get(one.id), (record, seal))
        bench.ledger._documents[one.id] = bench.ledger._documents[one.id].replace(
            '"role":"writer"', '"role":"checker"'
        )
        with self.assertRaises(LookupError):
            bench.ledger.get(one.id)
        with self.assertRaises(LookupError):
            bench.ledger.get("run-9999")

    def test_malformed_documents_are_refused(self) -> None:
        bench, _, _, one, _, _ = _evidence()
        document = record_to_document(bench.ledger.get(one.id)[0])
        broken = {
            "schema": {**document, "schema": "other"},
            "revision as text": {**document, "revision": "2"},
            "revision as bool": {**document, "revision": True},
            "swapped pin pair": {**document, "pins": [[1, QTY]]},
            "check value as text": {**document, "checks": [["effect", "true"]]},
            "unknown verdict": {**document, "verdict": "fine"},
            "missing role": {k: v for k, v in document.items() if k != "role"},
        }
        for name, value in broken.items():
            with self.subTest(name), self.assertRaises(ValueError):
                record_from_document(value)


class GrantTests(unittest.TestCase):
    def test_grants_are_exact_revisioned_and_revocable(self) -> None:
        grants = Grants()
        first = grants.grant(SCOPE, "procedure:x", REVIEWER)
        self.assertEqual((first.revision, first.active), (1, True))
        self.assertIsNone(grants.current(OTHER, "procedure:x", REVIEWER))
        self.assertIsNone(grants.current(SCOPE, "procedure:y", REVIEWER))
        self.assertIsNone(grants.current(SCOPE, "procedure:x", "Reviewer-A"))
        revoked = grants.revoke(SCOPE, "procedure:x", REVIEWER)
        self.assertEqual((revoked.revision, revoked.active), (2, False))
        again = grants.grant(SCOPE, "procedure:x", REVIEWER)
        self.assertEqual(again.revision, 3)
        self.assertEqual(len(grants.history(SCOPE, "procedure:x", REVIEWER)), 3)

    def test_automation_blank_and_padded_reviewers_cannot_be_granted(self) -> None:
        grants = Grants()
        for name in ("replayer", "Replayer", " ", f" {REVIEWER}"):
            with self.subTest(name), self.assertRaises(ValueError):
                grants.grant(SCOPE, "procedure:x", name)
        with self.assertRaises(ValueError):
            grants.revoke(SCOPE, "procedure:x", REVIEWER)


class AttestTests(unittest.TestCase):
    def test_honest_run_is_verified_with_observed_role_and_release(self) -> None:
        bench, proposal, _, one, _, _ = _evidence()
        record, _ = bench.ledger.get(one.id)
        self.assertIs(record.verdict, Verdict.VERIFIED)
        self.assertEqual((record.role, record.release), ("writer", "shelf 2"))
        self.assertTrue(all(value for _, value in record.checks))
        self.assertEqual(facts_from_record(record), facts_from_run(one))
        self.assertEqual(record.digest, proposal.candidate.digest)

    def test_order_and_claim_mismatches_are_disputed(self) -> None:
        bench = Bench()
        proposal, app = bench.proposal()
        candidate = proposal.candidate
        order = order_for(candidate, "fresh-13")
        _, other_role = bench.run(
            candidate, app, "fresh-13", order=replace(order, role="checker"), record=False
        )
        self.assertIs(other_role.verdict, Verdict.DISPUTED)
        self.assertFalse(other_role.check("role"))
        _, other_revision = bench.run(
            candidate,
            app,
            "fresh-14",
            order=order_for(proposal.plan, "fresh-14"),
            record=False,
        )
        self.assertIs(other_revision.verdict, Verdict.DISPUTED)
        self.assertFalse(other_revision.check("order"))
        _, doubled = bench.run(candidate, app, "fresh-15", wrap=True, record=False)
        self.assertIs(doubled.verdict, Verdict.DISPUTED)
        self.assertFalse(doubled.check("single_write"))

    def test_release_claim_must_match_the_target_observation(self) -> None:
        bench = Bench()
        proposal, app = bench.proposal()
        observer = Observer(app)
        recorder = Recorder(observer, lambda: records(app))
        references = recorder.references()
        mark, seen = recorder.mark(), observer.mark()
        run = bench.harness.replayer.run(
            proposal.candidate, recorder, Request(SCOPE, "writer", "fresh-16")
        )
        run = bench.harness.replayer.cleanup(recorder, run)
        claim = {**run.record(), "release": "shelf 9"}
        record = attest(
            order_for(proposal.candidate, "fresh-16"),
            claim,
            recorder.since(mark),
            observer.since(seen),
            references,
            EXPECT,
        )
        self.assertIs(record.verdict, Verdict.DISPUTED)
        self.assertFalse(record.check("release"))


class VerifiedGateTests(unittest.TestCase):
    def _refused(
        self,
        bench: Bench,
        proposal: Proposal,
        runs: tuple[Run, ...],
        approval: Approval | None,
        *,
        current: Procedure | None = None,
        gate: VerifiedGate | None = None,
    ) -> None:
        before = bench.state()
        with self.assertRaises(ValueError):
            (gate or bench.gate).promote(
                proposal,
                current=current or proposal.plan.procedure,
                runs=runs,
                approval=approval,
            )
        self.assertEqual(bench.state(), before)

    def test_genuine_evidence_promotes_once_and_keeps_the_original(self) -> None:
        bench, proposal, _, one, two, approval = _evidence()
        result = bench.gate.promote(
            proposal, current=proposal.plan.procedure, runs=(one, two), approval=approval
        )
        original = proposal.plan.procedure
        self.assertEqual(result.promotion.procedure, proposal.repair.candidate)
        self.assertEqual(result.original, original)
        self.assertEqual(result.failure, proposal.repair.failure)
        self.assertEqual(result.failure.reason, proposal.run.reason)
        self.assertEqual(result.promotion.failed_run, proposal.run)
        self.assertEqual(result.assertions, tuple(s.assertion for s in original.steps))
        self.assertEqual(bench.harness.gate.consumed, {one.id, two.id})
        self.assertEqual(len(bench.gate.promotions), 1)
        self._refused(bench, proposal, (one, two), approval)
        self._refused(bench, proposal, (one, two), approval, current=result.promotion.procedure)

    def test_no_caller_supplied_verification_input(self) -> None:
        parameters = inspect.signature(VerifiedGate.promote).parameters
        self.assertEqual(set(parameters), {"self", "proposal", "current", "runs", "approval"})

    def test_role_scope_authority_and_evidence_mismatches_are_refused(self) -> None:
        bench, proposal, app, one, two, approval = _evidence()
        candidate = proposal.candidate
        key = proposal.repair.candidate.key
        double, _ = bench.run(candidate, app, "fresh-21", wrap=True)
        foreign, _ = bench.run(
            candidate, app, "fresh-22", order=replace(order_for(candidate, "fresh-22"), scope=OTHER)
        )
        missing, _ = bench.run(candidate, app, "fresh-23", record=False)
        bench.grants.grant(OTHER, key, "reviewer-other")
        bench.grants.grant(SCOPE, "procedure:other", "reviewer-elsewhere")
        seals = bench.ledger.seals()

        def shown(*runs: Run) -> Approval:
            return replace(approval, evidence=tuple((r.id, seals.get(r.id, "0")) for r in runs))

        def as_role(run: Run) -> Run:
            return replace(run, request=replace(run.request, role="checker"))

        cases = {
            "role altered": ((one, as_role(two)), approval),
            "scope altered": ((one, replace(two, request=replace(two.request, scope=OTHER))),
                              approval),
            "dataset altered": ((one, replace(two, request=replace(two.request, dataset="x"))),
                                approval),
            "release altered": ((one, replace(two, release="shelf 9")), approval),
            "no grant": ((one, two), replace(approval, reviewer="reviewer-none")),
            "grant in another scope": ((one, two), replace(approval, reviewer="reviewer-other")),
            "grant for another procedure": (
                (one, two), replace(approval, reviewer="reviewer-elsewhere")
            ),
            "automation reviewer": ((one, two), replace(approval, reviewer="replayer")),
            "padded reviewer": ((one, two), replace(approval, reviewer=f" {REVIEWER}")),
            "approval for another scope": ((one, two), replace(approval, scope=OTHER)),
            "approval for another procedure": ((one, two), replace(approval, procedure="p:x")),
            "unapproved": ((one, two), replace(approval, approved=False)),
            "no approval": ((one, two), None),
            "other candidate": ((one, two), replace(approval, candidate=proposal.plan.digest)),
            "stale base": ((one, two), replace(approval, base=candidate.digest)),
            "stale grant revision": ((one, two), replace(approval, grant=2)),
            "seal mismatch": ((one, two), replace(approval, evidence=((one.id, "0"),
                                                                       (two.id, "0")))),
            "disputed run": ((one, double), shown(one, double)),
            "foreign scope evidence": ((one, foreign), shown(one, foreign)),
            "unrecorded run": ((one, missing), shown(one, missing)),
            "one reproduction": ((one,), shown(one)),
            "duplicate ids": ((one, replace(two, id=one.id)), shown(one, one)),
            "original failure as evidence": (
                (one, replace(two, id=proposal.run.id)), shown(one, proposal.run)
            ),
        }  # fmt: skip
        for name, (runs, given) in cases.items():
            with self.subTest(name):
                self._refused(bench, proposal, runs, given)
        unrecorded = replace(proposal, run=replace(proposal.run, id="run-9999"))
        self._refused(bench, unrecorded, (one, two), approval)
        promoted = bench.gate.promote(
            proposal, current=proposal.plan.procedure, runs=(one, two), approval=approval
        )
        self.assertEqual(promoted.promotion.procedure, proposal.repair.candidate)

    def test_revocation_and_regrant_make_the_approval_stale(self) -> None:
        bench, proposal, _, one, two, approval = _evidence()
        key = proposal.repair.candidate.key
        bench.grants.revoke(SCOPE, key, REVIEWER)
        self._refused(bench, proposal, (one, two), approval)
        with self.assertRaises(ValueError):
            approve(REVIEWER, proposal, proposal.plan.procedure, (one, two), bench.ledger,
                    bench.grants)  # fmt: skip
        bench.grants.grant(SCOPE, key, REVIEWER)
        self._refused(bench, proposal, (one, two), approval)
        fresh = approve(
            REVIEWER, proposal, proposal.plan.procedure, (one, two), bench.ledger, bench.grants
        )
        self.assertEqual(fresh.grant, 3)
        result = bench.gate.promote(
            proposal, current=proposal.plan.procedure, runs=(one, two), approval=fresh
        )
        self.assertEqual(result.grant.revision, 3)

    def test_edited_evidence_document_is_refused(self) -> None:
        bench, proposal, _, one, two, approval = _evidence()
        edited = Ledger()
        edited._documents = dict(bench.ledger._documents)
        edited._seals = dict(bench.ledger._seals)
        edited._documents[two.id] = edited._documents[two.id].replace(
            '"role":"writer"', '"role":"checker"'
        )
        gate = VerifiedGate(bench.harness.gate, edited, bench.grants)
        self._refused(bench, proposal, (one, two), approval, gate=gate)

    def test_delegated_refusal_rolls_back_and_valid_evidence_promotes_once(self) -> None:
        bench, proposal, _, one, two, approval = _evidence()
        knowledge = bench.harness.session.knowledge
        question = knowledge.question(f"question:{QTY}")
        other = next(h.key for h in knowledge.hypotheses(QTY) if h.claim != "max 4")
        knowledge.answer(question.key, other, actor="owner", read=1)
        self._refused(bench, proposal, (one, two), approval)

        bench, proposal, _, one, two, approval = _evidence()
        bench.harness.gate.consumed.add(one.id)
        self._refused(bench, proposal, (one, two), approval)
        bench.harness.gate.consumed.clear()
        bench.gate.promote(
            proposal, current=proposal.plan.procedure, runs=(one, two), approval=approval
        )
        self.assertEqual(len(bench.gate.promotions), 1)
        self.assertEqual(len(bench.harness.gate.promotions), 1)

    def test_frozen_gate_accepts_what_the_verified_gate_refuses(self) -> None:
        """Negative control: the #112 tamper kinds pass the frozen 1.1 gate."""
        bench, proposal, _, one, two, _ = _evidence()
        tampered = replace(two, request=replace(two.request, role="checker"))
        for runs, reviewer in (((one, tampered), REVIEWER), ((one, two), "reviewer-none")):
            gate = Gate(bench.harness.session.knowledge)
            promoted = gate.promote(
                proposal,
                current=proposal.plan.procedure,
                runs=runs,
                verified={one.id: True, two.id: True},
                review=Review(reviewer, proposal.candidate.digest, (one.id, two.id), True),
            )
            self.assertIs(promoted.failed_run.status, Status.INCONCLUSIVE)


class StrictIntegerTests(unittest.TestCase):
    """Regressions for 1.1: bool and float values equal to an int are not integers."""

    def _refused(
        self, bench: Bench, proposal: Proposal, runs: tuple[Run, ...], approval: Approval
    ) -> str:
        before = bench.state()
        with self.assertRaises(ValueError) as caught:
            bench.gate.promote(
                proposal, current=proposal.plan.procedure, runs=runs, approval=approval
            )
        self.assertEqual(bench.state(), before)
        return str(caught.exception)

    def test_non_integer_lookalikes_are_refused_and_valid_inputs_then_promote(self) -> None:
        def pins(run: Run, kind: type) -> Run:
            return replace(run, decisions=tuple((s, kind(r)) for s, r in run.decisions))

        cases = {
            "approval grant True": lambda p, a, one, two: (p, (one, two), replace(a, grant=True)),
            "approval grant 1.0": lambda p, a, one, two: (p, (one, two), replace(a, grant=1.0)),
            "run revision float": lambda p, a, one, two: (
                p, (replace(one, revision=float(one.revision)), two), a
            ),
            "run revision bool": lambda p, a, one, two: (
                p, (one, replace(two, revision=True)), a
            ),
            "run pin revision float": lambda p, a, one, two: (p, (pins(one, float), two), a),
            "run pin revision bool": lambda p, a, one, two: (p, (one, pins(two, bool)), a),
            "original revision float": lambda p, a, one, two: (
                replace(p, run=replace(p.run, revision=float(p.run.revision))), (one, two), a
            ),
            "original pin revision float": lambda p, a, one, two: (
                replace(p, run=pins(p.run, float)), (one, two), a
            ),
        }  # fmt: skip
        for name, build in cases.items():
            with self.subTest(name):
                bench, proposal, _, one, two, approval = _evidence()
                given, runs, chosen = build(proposal, approval, one, two)
                message = self._refused(bench, given, runs, chosen)
                self.assertIn("integer", message)
                result = bench.gate.promote(
                    proposal, current=proposal.plan.procedure, runs=(one, two), approval=approval
                )
                self.assertEqual(result.promotion.procedure, proposal.repair.candidate)
                self.assertEqual(len(bench.gate.promotions), 1)
                self.assertEqual(bench.harness.gate.consumed, {one.id, two.id})

    def test_mappers_refuse_non_integer_revisions_and_pins(self) -> None:
        bench, _, _, one, _, _ = _evidence()
        record, _ = bench.ledger.get(one.id)
        for value in (
            replace(one, revision=1.0),
            replace(one, revision=True),
            replace(one, decisions=tuple((s, float(r)) for s, r in one.decisions)),
        ):
            with self.assertRaises(ValueError):
                facts_from_run(value)
        for broken in (
            replace(record, revision=2.0),
            replace(record, pins=tuple((s, True) for s, _ in record.pins)),
        ):
            with self.assertRaises(ValueError):
                facts_from_record(broken)
        self.assertEqual(facts_from_run(one), facts_from_record(record))


class BoundaryTests(unittest.TestCase):
    def test_core_has_no_target_vocabulary_or_target_imports(self) -> None:
        vocabulary = (
            "variet", "packet", "loan", "curator", "seed", "tomato", "berth", "vessel",
            "harbor", "skipper", "reservation", "night",
        )  # fmt: skip
        for name in CORE:
            source = (PACKAGE / name).read_text()
            for token in vocabulary:
                self.assertNotIn(token, source.lower(), f"{token} in {name}")
            modules = {
                n.module or "" for n in ast.walk(ast.parse(source))
                if isinstance(n, ast.ImportFrom)
            }  # fmt: skip
            for module in modules:
                self.assertNotIn("targets", module, name)

    def test_evidence_imports_neither_learner_nor_replayer(self) -> None:
        source = (PACKAGE / "evidence.py").read_text()
        modules = {
            n.module or "" for n in ast.walk(ast.parse(source))
            if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("experiments")
        }  # fmt: skip
        allowed = {
            "experiments.p04_discovery.port",
            "experiments.p04_learning.claims",
            "experiments.p04_learning.procedures",
            "experiments.p04_replay.plan",
        }
        for module in modules:
            self.assertTrue(
                module in allowed or module.startswith("experiments.p04_replay.evaluation"),
                module,
            )

    def test_frozen_files_match_the_current_manifest(self) -> None:
        manifest = json.loads((PACKAGE / "freeze-1.1.json").read_text())
        self.assertEqual(manifest["contract"], "p04-promotion-1.1")
        for name, expected in manifest["files"].items():
            self.assertEqual(_sha(PACKAGE / name), expected, name)
        self.assertEqual(set(manifest["files"]), {*CORE, "run.py", "protocol.json"})

    def test_original_freeze_and_results_are_kept_as_historical_records(self) -> None:
        current = json.loads((PACKAGE / "freeze-1.1.json").read_text())
        for name, expected in current["pins"].items():
            self.assertEqual(_sha(PACKAGE / name), expected, name)
        original = json.loads((PACKAGE / "freeze.json").read_text())
        self.assertEqual(original["contract"], "p04-promotion-1")
        self.assertEqual(set(original["files"]), set(current["files"]))
        changed = sorted(
            name for name, digest in original["files"].items()
            if current["files"][name] != digest
        )  # fmt: skip
        self.assertEqual(changed, current["changed_since_p04-promotion-1"])
        self.assertEqual(changed, ["evidence.py", "gate.py"])

    def test_harness_is_importable_without_running_a_measurement(self) -> None:
        from experiments.p04_promotion import run

        self.assertEqual(run.PROTOCOL, "p04-promotion-1")

    def test_protocol_defines_v1_to_v10(self) -> None:
        protocol = json.loads((PACKAGE / "protocol.json").read_text())
        self.assertEqual(protocol["id"], "p04-promotion-1")
        self.assertEqual(list(protocol["acceptance"]), [f"V{i}" for i in range(1, 11)])


if __name__ == "__main__":
    unittest.main()
