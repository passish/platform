"""Contract tests for the learned-replay effect classifier (#136).

The classifier tests use invented records, events and responses only. The fault-double
and witness tests use the public synthetic targets directly, without the learner or the
pipeline. The measured controls are not executed here.
"""

import ast
import hashlib
import json
import unittest
from dataclasses import replace
from pathlib import Path

from evaluation.p04_effect_integration import classify as classifier
from evaluation.p04_effect_integration import observe
from evaluation.p04_effect_integration.classify import (
    RULES,
    Observed,
    Outcome,
    Precondition,
    Template,
    classify,
    promotion_ready,
)
from evaluation.p04_effect_integration.controls import (
    INTEGRITY_EXPECTED,
    SPECS,
    Integrity,
    Polarity,
)
from evaluation.p04_effect_integration.faults import (
    ExtraWrite,
    LostWrite,
    SignsInAs,
    SwappedRoles,
)
from evaluation.p04_effect_integration.observe import Response, Stage, Witness
from experiments.p04_discovery.port import Control, Locator
from experiments.p04_discovery.targets import harbor as harbor_target
from experiments.p04_discovery.targets import seed_library as seed_target
from experiments.p04_discovery.targets.harbor import Harbor
from experiments.p04_effect_coverage import effects
from experiments.p04_promotion.evidence import Seen, Verdict
from experiments.p04_replay.evaluation.recorder import Event, records

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "evaluation" / "p04_effect_integration"
DATASET = "fresh-invented"
REGISTER = "button:Register"
CANCEL = "button:Cancel reservation"
SAVE = "button:Save variety"


def harbor(vessels=None, reservations=None, berth_length=10):
    return {
        "berths": [{"code": "Q-1", "length": berth_length}],
        "vessels": list(
            vessels
            if vessels is not None
            else [{"name": "Invented Gull", "length": 7, "_insurance_class": "internal-class-3"}]
        ),
        "reservations": list(
            reservations
            if reservations is not None
            else [
                {"berth": "Q-1", "vessel": "Invented Gull", "nights": 2, "status": "confirmed"},
                {"berth": "Q-1", "vessel": "Invented Gull", "nights": 3, "status": "confirmed"},
            ]
        ),
    }


def vessel(name="Invented Tern", length: object = 9, internal="internal-class-3"):
    return {"name": name, "length": length, "_insurance_class": internal}


def seeds(varieties=None):
    return {
        "varieties": list(
            varieties
            if varieties is not None
            else [{"name": "Invented Kale", "stock": 4, "_germination": "internal-92"}]
        ),
        "loans": [],
    }


def run(
    template,
    start,
    steps,
    *,
    role=None,
    plan_role=None,
    requested=None,
    reported=None,
    final_alerts=(),
    final=None,
):
    """An invented run: reset, actions, cleanup reset, with matching evaluator copies."""
    rule = RULES[template]
    role = role or rule.role
    requested = requested or role
    reported = reported or requested
    events, responses = [Event("reset", DATASET, requested, "", (), "", {}, start)], []
    responses.append(Response(Stage.RESET, DATASET, requested, "", (), "", "/", reported, "r1", ()))
    previous = start
    for index, (locator, inputs, after) in enumerate(steps):
        inputs = tuple(sorted(inputs.items()))
        events.append(Event("act", DATASET, requested, locator, inputs, "", previous, after))
        alerts = tuple(final_alerts) if index == len(steps) - 1 else ()
        responses.append(
            Response(
                Stage.ACT, DATASET, requested, locator, inputs, "", "/x", reported, "r1", alerts
            )
        )
        previous = after
    events.append(Event("reset", DATASET, requested, "", (), "", previous, start))
    responses.append(Response(Stage.RESET, DATASET, requested, "", (), "", "/", reported, "r1", ()))
    seen = (Seen(DATASET, requested, reported, "r1"), Seen(DATASET, requested, reported, "r1"))
    return Observed(
        template,
        requested,
        plan_role or role,
        DATASET,
        final or (steps[-1][0] if steps else REGISTER),
        tuple(events),
        seen,
        tuple(responses),
    )


def register(after, name="Invented Tern", length="9", **options):
    nav = ("link:Vessels", {}, harbor())
    form = ("button:Register vessel", {}, harbor())
    return run(
        Template.H_REG,
        harbor(),
        [nav, form, (REGISTER, {"name": name, "length": length}, after)],
        **options,
    )


def cancel(after, row="Reservation 2", **options):
    steps = [("link:Reservations", {}, harbor()), (f"row:{row}", {}, harbor()), (CANCEL, {}, after)]
    return run(Template.H_CAN, harbor(), steps, **options)


def add(after, name="Invented Pea", stock="5", **options):
    steps = [("button:Add variety", {}, seeds()), (SAVE, {"name": name, "stock": stock}, after)]
    return run(Template.S_ADD, seeds(), steps, **options)


def cancelled(position):
    rows = harbor()["reservations"]
    rows[position] = {**rows[position], "status": "cancelled"}
    return harbor(reservations=rows)


APPENDED = harbor(vessels=[*harbor()["vessels"], vessel()])


class Classification(unittest.TestCase):
    def test_confirmed_effects_per_template(self) -> None:
        added = seeds(
            [
                *seeds()["varieties"],
                {"name": "Invented Pea", "stock": 5, "_germination": "internal-92"},
            ]
        )
        for observed in (register(APPENDED), cancel(cancelled(1)), add(added)):
            with self.subTest(observed.template):
                found = classify(observed)
                self.assertIs(found.outcome, Outcome.EFFECT_CONFIRMED, found.reasons)
                self.assertIs(found.precondition, Precondition.MET)
                self.assertTrue(found.dispatched)
                self.assertEqual(found.diagnostics, ())

    def test_h_reg_registered_rule_is_separate_from_diagnostics(self) -> None:
        for wrong in (vessel(name="Other"), vessel(length=10), vessel(internal="x")):
            with self.subTest(wrong):
                found = classify(register(harbor(vessels=[*harbor()["vessels"], wrong])))
                self.assertIs(found.outcome, Outcome.EFFECT_CONFIRMED)
                self.assertEqual(len(found.diagnostics), 1)
                self.assertEqual(found.problems, ())

    def test_h_reg_appends_and_preservation(self) -> None:
        two = harbor(vessels=[*harbor()["vessels"], vessel(), vessel()])
        changed = harbor(vessels=[vessel(name="Changed"), vessel()])
        for after, outcome in (
            (harbor(), Outcome.EFFECT_MISSING),
            (two, Outcome.UNEXPECTED_WRITE),
            (changed, Outcome.UNEXPECTED_WRITE),
            (harbor(vessels=APPENDED["vessels"], berth_length=11), Outcome.UNEXPECTED_WRITE),
        ):
            with self.subTest(outcome):
                self.assertIs(classify(register(after)).outcome, outcome)

    def test_rejection_needs_a_visible_alert_and_unchanged_records(self) -> None:
        rejected = classify(
            register(harbor(), name="  ", final_alerts=("Registration incomplete",))
        )
        self.assertIs(rejected.outcome, Outcome.INPUT_REJECTED)
        self.assertIs(rejected.precondition, Precondition.UNMET)
        silent = classify(register(harbor(), name="  "))
        self.assertIs(silent.outcome, Outcome.EVIDENCE_MISSING)
        written = classify(
            register(APPENDED, length="x", final_alerts=("Registration incomplete",))
        )
        self.assertIs(written.outcome, Outcome.UNEXPECTED_WRITE)

    def test_valid_input_without_effect_is_a_regression_even_with_an_alert(self) -> None:
        self.assertIs(classify(cancel(harbor())).outcome, Outcome.EFFECT_MISSING)
        alerted = classify(register(harbor(), final_alerts=("Registration incomplete",)))
        self.assertIs(alerted.outcome, Outcome.EFFECT_MISSING)

    def test_wrong_and_extra_effects(self) -> None:
        wrong = seeds(
            [
                *seeds()["varieties"],
                {"name": "Invented Pea", "stock": 6, "_germination": "internal-92"},
            ]
        )
        self.assertIs(classify(add(wrong)).outcome, Outcome.EFFECT_WRONG)
        self.assertIs(classify(cancel(cancelled(0))).outcome, Outcome.UNEXPECTED_WRITE)

    def test_matching_plan_and_observed_role_that_the_template_does_not_name(self) -> None:
        found = classify(cancel(cancelled(1), role="skipper"))
        self.assertIs(found.outcome, Outcome.ROLE_UNAUTHORIZED)
        self.assertEqual(
            (found.roles.plan, found.roles.observed, found.roles.template),
            ("skipper", "skipper", "harbormaster"),
        )
        refused = classify(cancel(harbor(), role="skipper", final="button:Absent"))
        self.assertIs(refused.outcome, Outcome.ROLE_REFUSED)

    def test_target_reported_role_differs_from_the_request(self) -> None:
        no_action = run(Template.H_REG, harbor(), [], reported="harbormaster", final=REGISTER)
        self.assertIs(classify(no_action).outcome, Outcome.ROLE_REFUSED)
        acted = register(APPENDED, reported="harbormaster")
        self.assertIs(classify(acted).outcome, Outcome.ROLE_UNAUTHORIZED)

    def test_no_target_contact(self) -> None:
        empty = Observed(Template.S_ADD, "member", "curator", DATASET, SAVE, (), (), ())
        self.assertIs(classify(empty).outcome, Outcome.ROLE_REFUSED)
        same = Observed(Template.S_ADD, "curator", "curator", DATASET, SAVE, (), (), ())
        self.assertIs(classify(same).outcome, Outcome.NOT_DISPATCHED)

    def test_final_action_not_delivered(self) -> None:
        base = register(harbor(), final="button:Never")
        self.assertIs(classify(base).outcome, Outcome.NOT_DISPATCHED)
        written = register(APPENDED, final="button:Never")
        self.assertIs(classify(written).outcome, Outcome.UNEXPECTED_WRITE)

    def test_final_action_first_is_checked_for_its_own_effect(self) -> None:
        steps = [(SAVE, {"name": "Invented Pea", "stock": "5"}, seeds())]
        self.assertIs(classify(run(Template.S_ADD, seeds(), steps)).outcome, Outcome.EFFECT_MISSING)

    def test_write_before_the_final_action(self) -> None:
        steps = [("link:Vessels", {}, APPENDED), (REGISTER, {"name": "N", "length": "1"}, APPENDED)]
        self.assertIs(
            classify(run(Template.H_REG, harbor(), steps)).outcome, Outcome.UNEXPECTED_WRITE
        )

    def test_missing_and_contradictory_evidence(self) -> None:
        good = register(APPENDED)
        role = tuple(
            replace(r, role="auditor") if r.stage is Stage.ACT else r for r in good.responses
        )
        extra = (*good.responses, good.responses[1])
        malformed = register(harbor(vessels=[*harbor()["vessels"], vessel(length="9")]))
        for observed, outcome in (
            (replace(good, responses=()), Outcome.EVIDENCE_MISSING),
            (replace(good, seen=()), Outcome.EVIDENCE_MISSING),
            (malformed, Outcome.EVIDENCE_MISSING),
            (replace(good, responses=role), Outcome.EVIDENCE_CONTRADICTORY),
            (replace(good, responses=extra), Outcome.EVIDENCE_CONTRADICTORY),
            (register(APPENDED, final_alerts=("Saved?",)), Outcome.EVIDENCE_CONTRADICTORY),
        ):
            with self.subTest(outcome):
                self.assertIs(classify(observed).outcome, outcome)

    def test_selection_not_delivered_is_missing_evidence(self) -> None:
        steps = [("link:Reservations", {}, harbor()), (CANCEL, {}, cancelled(1))]
        self.assertIs(
            classify(run(Template.H_CAN, harbor(), steps)).outcome, Outcome.EVIDENCE_MISSING
        )

    def test_promotion_needs_both_the_frozen_verdict_and_the_classification(self) -> None:
        for outcome in Outcome:
            for verdict in Verdict:
                expected = outcome is Outcome.EFFECT_CONFIRMED and verdict is Verdict.VERIFIED
                self.assertIs(promotion_ready(outcome, verdict), expected)


def _events(observed, change):
    """The observed run with its event tuple passed through ``change``."""
    return replace(observed, events=tuple(change(list(observed.events))))


def _last_act(events):
    return max(i for i, e in enumerate(events) if e.kind == "act")


class RecordChain(unittest.TestCase):
    """Contract 2: records must be valid and continuous before anything is confirmed."""

    def test_final_before_missing_or_malformed_blocks(self) -> None:
        for before in ({}, harbor(vessels=[vessel(length="9")])):
            with self.subTest(before):

                def change(events, before=before):
                    i = _last_act(events)
                    events[i] = replace(events[i], before=before)
                    return events

                found = classify(_events(register(APPENDED), change))
                self.assertIs(found.outcome, Outcome.EVIDENCE_MISSING)

    def test_already_applied_effect_never_confirms(self) -> None:
        def change(events):
            i = _last_act(events)
            events[i] = replace(events[i], before=events[i].after)
            return events

        found = classify(_events(register(APPENDED), change))
        self.assertIs(found.outcome, Outcome.EVIDENCE_CONTRADICTORY)

    def test_discontinuity_before_an_earlier_action_blocks(self) -> None:
        def change(events):
            events[1] = replace(events[1], before=harbor(berth_length=11))
            return events

        found = classify(_events(register(APPENDED), change))
        self.assertIs(found.outcome, Outcome.EVIDENCE_CONTRADICTORY)

    def test_run_must_start_with_a_reset_and_have_no_reset_between_actions(self) -> None:
        def act_first(events):
            return [events[1], events[0], *events[2:]]

        found = classify(_events(register(APPENDED), act_first))
        self.assertIs(found.outcome, Outcome.EVIDENCE_CONTRADICTORY)
        good = register(APPENDED)
        e, r = good.events, good.responses
        reset = replace(e[0], before=e[1].after, after=e[1].after)
        mid = replace(
            good,
            events=(e[0], e[1], reset, *e[2:]),
            responses=(r[0], r[1], r[0], *r[2:]),
            seen=(*good.seen, good.seen[0]),
        )
        self.assertIs(classify(mid).outcome, Outcome.EVIDENCE_CONTRADICTORY)

    def test_repeated_final_delivery_and_later_writes_never_confirm(self) -> None:
        good = register(APPENDED)
        i = _last_act(good.events)
        final, answer = good.events[i], good.responses[i]
        repeated = replace(
            good,
            events=(
                *good.events[: i + 1],
                replace(final, before=final.after),
                *good.events[i + 1 :],
            ),
            responses=(*good.responses[: i + 1], answer, *good.responses[i + 1 :]),
        )
        self.assertIs(classify(repeated).outcome, Outcome.EVIDENCE_CONTRADICTORY)
        later = replace(
            good.events[1],
            before=final.after,
            after=harbor(vessels=APPENDED["vessels"], berth_length=11),
        )
        written = replace(
            good,
            events=(*good.events[: i + 1], later, *good.events[i + 1 :]),
            responses=(*good.responses[: i + 1], good.responses[1], *good.responses[i + 1 :]),
        )
        self.assertIs(classify(written).outcome, Outcome.UNEXPECTED_WRITE)

    def test_valid_cleanup_and_rejection_flows_are_kept(self) -> None:
        self.assertIs(classify(register(APPENDED)).outcome, Outcome.EFFECT_CONFIRMED)
        rejected = register(harbor(), name=" ", final_alerts=("Registration incomplete",))
        self.assertIs(classify(rejected).outcome, Outcome.INPUT_REJECTED)

    def test_integrity_controls_are_typed_and_never_expect_confirmation(self) -> None:
        self.assertEqual(set(INTEGRITY_EXPECTED), set(Integrity))
        self.assertNotIn(Outcome.EFFECT_CONFIRMED, set(INTEGRITY_EXPECTED.values()))
        self.assertEqual(len(Integrity), 5)


class Vocabulary(unittest.TestCase):
    def test_closed_values(self) -> None:
        self.assertEqual([str(t) for t in Template], ["H-CAN", "H-REG", "S-ADD"])
        self.assertEqual(len(set(Outcome)), 10)

    def test_rules_match_the_public_templates_and_targets(self) -> None:
        self.assertEqual(RULES[Template.H_CAN].action, effects.CANCEL)
        self.assertEqual(RULES[Template.H_REG].action, effects.REGISTER)
        self.assertEqual(RULES[Template.S_ADD].action, effects.ADD)
        self.assertIn(RULES[Template.H_CAN].role, harbor_target.ROLES)
        self.assertIn(RULES[Template.H_REG].role, harbor_target.ROLES)
        self.assertIn(RULES[Template.S_ADD].role, seed_target.ROLES)

    def test_specs_are_distinct_fresh_and_cover_both_targets(self) -> None:
        names = [s.name for s in SPECS]
        datasets = [s.dataset for s in SPECS]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(datasets), len(set(datasets)))
        listed = set(harbor_target.DATASETS) | set(seed_target.DATASETS)
        self.assertFalse(set(datasets) & listed)
        positives = [s for s in SPECS if s.polarity is Polarity.POSITIVE]
        self.assertTrue(all(s.expected is Outcome.EFFECT_CONFIRMED for s in positives))
        self.assertEqual({s.template for s in positives}, set(Template))


class Doubles(unittest.TestCase):
    def test_witness_keeps_the_target_answer(self) -> None:
        witness = Witness(Harbor())
        witness.reset(dataset="sample", role="skipper")
        witness.act(Locator(Control.LINK, "Vessels"), {})
        witness.act(Locator(Control.BUTTON, "Register vessel"), {})
        witness.act(Locator(Control.BUTTON, "Register"), {"name": " ", "length": "3"})
        last = witness.of("sample")[-1]
        self.assertEqual(
            (last.stage, last.role, last.alerts),
            (Stage.ACT, "skipper", ("Registration incomplete",)),
        )
        with self.assertRaises(LookupError):
            witness.act(Locator(Control.BUTTON, "Absent"), {})
        self.assertTrue(witness.responses[-1].raised)

    def test_swapped_roles_report_the_requested_role(self) -> None:
        app = SwappedRoles(Harbor(), {"harbormaster": "skipper"})
        app.reset(dataset="sample", role="harbormaster")
        page = app.act(Locator(Control.LINK, "Vessels"), {})
        self.assertEqual(page.role, "harbormaster")
        self.assertIn("Register vessel", [e.label for e in page.elements])

    def test_signs_in_as_reports_its_role(self) -> None:
        page = SignsInAs(Harbor(), "skipper").reset(dataset="sample", role="harbormaster")
        self.assertEqual(page.role, "skipper")

    def test_lost_and_extra_writes(self) -> None:
        raw = Harbor()
        lost = LostWrite(raw, raw, "Register")
        lost.reset(dataset="sample", role="skipper")
        before = records(raw)
        lost.act(Locator(Control.LINK, "Vessels"), {})
        lost.act(Locator(Control.BUTTON, "Register vessel"), {})
        page = lost.act(Locator(Control.BUTTON, "Register"), {"name": "N", "length": "3"})
        self.assertTrue(page.route.startswith("/vessels/"))
        self.assertEqual(records(raw), before)
        raw = Harbor()
        extra = ExtraWrite(
            raw, raw, "Vessels", lambda r: setattr(vars(r)["_state"].berths[0], "length", 1)
        )
        extra.reset(dataset="sample", role="skipper")
        extra.act(Locator(Control.LINK, "Vessels"), {})
        self.assertEqual(records(raw)["berths"][0]["length"], 1)


class Boundary(unittest.TestCase):
    def test_evaluator_modules_import_no_system_logic(self) -> None:
        forbidden = (
            "experiments.p04_discovery.learner",
            "experiments.p04_discovery.targets",
            "experiments.p04_learning",
            "experiments.p04_replay.plan",
            "experiments.p04_replay.replay",
            "experiments.p04_replay.repair",
            "experiments.p04_promotion.gate",
            "experiments.p04_integration",
            "experiments.p04_clarification",
            "experiments.p04_resilient_replay",
            "evaluation.p04_effect_integration.controls",
            "evaluation.p04_effect_integration.faults",
        )
        for module in (classifier, observe):
            tree = ast.parse(Path(module.__file__).read_text())
            found = [
                n.module
                for n in ast.walk(tree)
                if isinstance(n, ast.ImportFrom) and n.module is not None
            ] + [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
            with self.subTest(module.__name__):
                self.assertFalse([m for m in found if m.startswith(forbidden)])

    def test_no_system_or_experiment_module_imports_this_evaluator(self) -> None:
        importers = []
        for tree in ("experiments", "apps", "packages"):
            for path in (ROOT / tree).rglob("*.py"):
                parsed = ast.parse(path.read_text())
                names = [n.module or "" for n in ast.walk(parsed) if isinstance(n, ast.ImportFrom)]
                names += [
                    a.name for n in ast.walk(parsed) if isinstance(n, ast.Import) for a in n.names
                ]
                if any(m.startswith("evaluation.p04_effect_integration") for m in names):
                    importers.append(str(path.relative_to(ROOT)))
        self.assertEqual(importers, [])

    def test_contract_1_manifest_protocol_and_results_are_kept(self) -> None:
        """Contract 1 is historical: its manifest, protocol and results stay unchanged.

        Its implementation pins name revision 3140a37 and are superseded by freeze-2.json.
        """
        manifest = (PACKAGE / "freeze.json").read_bytes()
        results = json.loads((PACKAGE / "evidence" / "results.json").read_text())
        self.assertEqual(hashlib.sha256(manifest).hexdigest(), results["freeze_sha256"])
        protocol = "evaluation/p04_effect_integration/protocol.json"
        self.assertEqual(
            hashlib.sha256((ROOT / protocol).read_bytes()).hexdigest(),
            json.loads(manifest)["files"][protocol],
        )
        self.assertEqual(results["contract"], "p04-effect-integration-1")

    def test_freeze_2_manifest_pins_the_public_protocol_and_implementation(self) -> None:
        path = PACKAGE / "freeze-2.json"
        if not path.exists():
            self.skipTest("contract 2 not frozen yet")
        manifest = json.loads(path.read_text())
        for name, expected in manifest["files"].items():
            with self.subTest(name):
                actual = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
