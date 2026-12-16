"""Contract tests for the #119, #120 and #121 composition without any target.

They build runs, attempts and records by hand to pin the admission rules field by
field, and check that the composed components are still their frozen versions.
"""

from __future__ import annotations

import ast
import hashlib
import json
import unittest
from dataclasses import replace
from pathlib import Path

from experiments.p04_clarification.gate import Gate, Hold, HoldReason, ReplayDecision
from experiments.p04_integration.attempts import (
    AttemptBook,
    AttemptRecord,
    admit,
    bind,
    fingerprint,
    journal_matches,
    original_failure,
)
from experiments.p04_learning.claims import Scope
from experiments.p04_promotion.evidence import EvidenceRecord, Verdict
from experiments.p04_replay.evaluation.recorder import Event
from experiments.p04_replay.replay import Request, Run, Status
from experiments.p04_resilient_replay.attempt import (
    AUTOMATION,
    Attempt,
    Cleanup,
    Completion,
    Delivery,
    Dispatch,
    Intervention,
    InterventionKind,
    Outcome,
    Phase,
)

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_integration"
CORE = ("attempts.py", "pipeline.py", "gate.py")
VOCABULARY = ("seed", "harbor", "berth", "loan", "packet", "vessel", "reservation", "variet")
SCOPE = Scope("tenant-x", "product-x")
LOCATOR = "button:Submit"
INPUTS = (("field", "1"),)


def _run(**changes: object) -> Run:
    base = Run(
        id="run-0002",
        key="procedure:x",
        goal="action:x",
        revision=2,
        digest="digest-2",
        request=Request(SCOPE, "role-x", "fresh-1"),
        release="release-1",
        status=Status.PASSED,
        reason="",
        failed_step=None,
        steps=(),
        bindings=(),
        decisions=(("subject-x", 1),),
        cleaned=True,
    )
    return replace(base, **changes)


def _dispatches(*phases: Phase, rejected: bool = False) -> tuple[Dispatch, ...]:
    entries = []
    for sequence, phase in enumerate(phases, start=1):
        entries.append(
            Dispatch("attempt-0001", sequence, Phase.INTENT, 0, "a", LOCATOR, INPUTS, AUTOMATION)
        )
        final = Phase.REJECTED if rejected else phase
        if phase is not Phase.INTENT:
            entries.append(
                Dispatch("attempt-0001", sequence, final, 0, "a", LOCATOR, INPUTS, AUTOMATION)
            )
    return tuple(entries)


def _event(raised: str = "") -> Event:
    return Event("act", "fresh-1", "role-x", LOCATOR, INPUTS, raised, {}, {})


PROCEED = ReplayDecision(Gate.PROCEED, "procedure:x", "digest-2", ("subject-x",), (), ())


def _attempt(run: Run, **changes: object) -> Attempt:
    base = Attempt(
        id="attempt-0001",
        run=run,
        outcome=Outcome.PASSED,
        stop_reason="",
        actor=AUTOMATION,
        delivery=Delivery.CONFIRMED,
        cleanup=Cleanup.CLEANED,
        dispatches=_dispatches(Phase.RETURNED),
        interventions=(),
    )
    return replace(base, **changes)


def _evidence(run: str = "run-0002", verdict: Verdict = Verdict.VERIFIED) -> EvidenceRecord:
    return EvidenceRecord(
        run=run,
        scope=SCOPE,
        procedure="procedure:x",
        revision=2,
        digest="digest-2",
        role="role-x",
        dataset="fresh-1",
        release="release-1",
        pins=(("subject-x", 1),),
        status="passed",
        failed_step=None,
        verdict=verdict,
        checks=(),
        initial="initial",
        problems=(),
    )


def _record(**changes: object) -> AttemptRecord:
    record = bind(_attempt(_run()), PROCEED, (_event(),), _evidence(), "seal-1")
    return replace(record, **changes)


class AdmissionTests(unittest.TestCase):
    def test_a_verified_autonomous_cleaned_attempt_is_admitted(self) -> None:
        record = _record()
        self.assertIs(record.completion, Completion.AUTONOMOUS)
        self.assertTrue(record.journal)
        self.assertEqual(admit(record), record.run)

    def test_every_other_attempt_is_refused_with_its_reason(self) -> None:
        human = Intervention("helper", 0, InterventionKind.APPROVED, "checked")
        cases = {
            "completion assisted": _record(completion=Completion.ASSISTED, interventions=(human,)),
            "outcome paused": _record(outcome=Outcome.PAUSED, completion=Completion.INCOMPLETE),
            "outcome interrupted": _record(outcome=Outcome.INTERRUPTED),
            "run failed": _record(run=_run(status=Status.FAILED)),
            "delivery unconfirmed": _record(delivery=Delivery.UNCONFIRMED),
            "cleanup skipped": _record(cleanup=Cleanup.SKIPPED),
            "cleanup cleaned": _record(run=_run(cleaned=False)),
            "evaluator verdict disputed": _record(verdict=Verdict.DISPUTED),
            "evaluator verdict regression": _record(verdict=Verdict.REGRESSION),
            "journal differs from the recorder": _record(journal=False),
        }
        for reason, record in cases.items():
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                admit(record)

    def test_interventions_alone_refuse_even_if_completion_says_autonomous(self) -> None:
        human = Intervention("helper", 0, InterventionKind.PERFORMED, "typed it")
        with self.assertRaisesRegex(ValueError, "helper"):
            admit(_record(interventions=(human,)))

    def test_assisted_attempt_maps_to_assisted_record(self) -> None:
        human = Intervention("helper", 0, InterventionKind.APPROVED, "checked")
        record = bind(
            _attempt(_run(), interventions=(human,)), PROCEED, (_event(),), _evidence(), "s"
        )
        self.assertIs(record.completion, Completion.ASSISTED)
        with self.assertRaisesRegex(ValueError, "completion assisted"):
            admit(record)


class OriginalFailureTests(unittest.TestCase):
    def _failure(self, **changes: object) -> AttemptRecord:
        run = _run(status=Status.INCONCLUSIVE, reason="automation: missing", failed_step=0)
        attempt = _attempt(run, outcome=Outcome.INCONCLUSIVE)
        record = bind(attempt, PROCEED, (_event(),), _evidence(verdict=Verdict.AUTOMATION), "s")
        return replace(record, **changes)

    def test_an_unassisted_confirmed_automation_failure_is_kept(self) -> None:
        record = self._failure()
        self.assertEqual(original_failure(record), record.run)

    def test_other_failures_are_refused(self) -> None:
        human = Intervention("helper", 0, InterventionKind.PERFORMED, "typed it")
        cases = {
            "assisted": self._failure(interventions=(human,)),
            "outcome interrupted": self._failure(outcome=Outcome.INTERRUPTED),
            "outcome passed": self._failure(outcome=Outcome.PASSED),
            "delivery unconfirmed": self._failure(delivery=Delivery.UNCONFIRMED),
            "cleanup skipped": self._failure(cleanup=Cleanup.SKIPPED),
            "evaluator verdict regression": self._failure(verdict=Verdict.REGRESSION),
            "journal differs": self._failure(journal=False),
        }
        for reason, record in cases.items():
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                original_failure(record)


class BindingTests(unittest.TestCase):
    def test_fingerprint_separates_lookalike_values(self) -> None:
        run = _run()
        self.assertEqual(fingerprint(run), fingerprint(replace(run)))
        for lookalike in (
            replace(run, revision=2.0),
            replace(run, revision=True if run.revision == 1 else 2.0),
            replace(run, cleaned=1),
            replace(run, decisions=(("subject-x", True),)),
            replace(run, status="passed"),
            replace(run, reason="edited"),
        ):
            with self.subTest(lookalike):
                self.assertNotEqual(fingerprint(run), fingerprint(lookalike))
        with self.assertRaises(ValueError):
            fingerprint(object())  # ty: ignore[invalid-argument-type]

    def test_journal_must_equal_the_recorder(self) -> None:
        self.assertTrue(journal_matches(_dispatches(Phase.RETURNED), (_event(),)))
        self.assertTrue(
            journal_matches(_dispatches(Phase.REJECTED, rejected=True), (_event("missing"),))
        )
        self.assertTrue(journal_matches((), ()))
        self.assertFalse(journal_matches(_dispatches(Phase.LOST), ()))
        self.assertFalse(journal_matches(_dispatches(Phase.INTENT), (_event(),)))
        self.assertFalse(journal_matches(_dispatches(Phase.RETURNED), ()))
        self.assertFalse(journal_matches((), (_event(),)))
        self.assertFalse(journal_matches(_dispatches(Phase.RETURNED), (_event("raised"),)))
        self.assertFalse(
            journal_matches(_dispatches(Phase.RETURNED), (replace(_event(), inputs=()),))
        )

    def test_bind_refuses_a_held_or_foreign_decision_and_foreign_evidence(self) -> None:
        attempt = _attempt(_run())
        held = replace(
            PROCEED, gate=Gate.PAUSE, holds=(Hold("subject-x", "q", 1, HoldReason.REVIEW),)
        )
        cases = {
            "proceed": (held, _evidence(), "s"),
            "another procedure revision": (replace(PROCEED, digest="digest-1"), _evidence(), "s"),
            "another run": (PROCEED, _evidence(run="run-0003"), "s"),
            "seal": (PROCEED, _evidence(), ""),
        }
        for reason, (decision, evidence, seal) in cases.items():
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                bind(attempt, decision, (), evidence, seal)

    def test_book_is_append_only_by_run_and_attempt(self) -> None:
        book = AttemptBook()
        record = _record()
        book.append(record)
        with self.assertRaisesRegex(ValueError, "already recorded"):
            book.append(record)
        with self.assertRaisesRegex(ValueError, "attempt-0001 is already recorded"):
            book.append(replace(record, run=_run(id="run-0003")))
        with self.assertRaises(LookupError):
            book.get("run-0009")
        self.assertEqual(book.get("run-0002"), record)
        self.assertEqual(len(book), 1)


class BoundaryTests(unittest.TestCase):
    def test_core_has_no_target_vocabulary_or_target_imports(self) -> None:
        for name in CORE:
            text = (PACKAGE / name).read_text()
            lowered = text.lower()
            for word in VOCABULARY:
                self.assertNotIn(word, lowered, f"{name}: {word}")
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.ImportFrom) and node.module is not None:
                    self.assertNotIn("targets", node.module, name)
                    self.assertFalse(node.module.endswith(".run"), name)
                    self.assertFalse(node.module.endswith(".scenario"), name)

    def test_composed_components_are_their_frozen_versions(self) -> None:
        manifests = {
            "p04_clarification": "freeze-1.1.json",
            "p04_promotion": "freeze-1.1.json",
            "p04_resilient_replay": "freeze.json",
            "p04_replay": "freeze-1.1.json",
        }
        for package, manifest_name in manifests.items():
            folder = ROOT / "experiments" / package
            manifest = json.loads((folder / manifest_name).read_text())
            pinned = {**manifest["files"], **manifest.get("pins", {})}
            for name, expected in pinned.items():
                path = folder / name if (folder / name).exists() else ROOT / name
                with self.subTest(package=package, file=name):
                    self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), expected)


if __name__ == "__main__":
    unittest.main()
