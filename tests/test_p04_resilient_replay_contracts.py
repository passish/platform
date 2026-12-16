"""Contract tests for resilient replay (#121) on a generic port double.

They never use the two evaluation targets, so the interfaces could be frozen before
the measurement on those targets. The frozen #111 replay, learner and evaluator are
used unchanged.
"""

import ast
import hashlib
import json
import random
import unittest
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, override

from experiments.p04_discovery.learner import Demonstration, Session
from experiments.p04_discovery.port import (
    Application,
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
from experiments.p04_replay.evaluation.recorder import Recorder, Snapshot, records
from experiments.p04_replay.evaluation.verifier import verify
from experiments.p04_replay.plan import Plan, plan
from experiments.p04_replay.repair import diagnose
from experiments.p04_replay.replay import Replayer, Request, Run, Status
from experiments.p04_resilient_replay.attempt import (
    AUTOMATION,
    Attempt,
    Cleanup,
    Completion,
    Delivery,
    Intervention,
    InterventionKind,
    Outcome,
    Phase,
    autonomous,
)
from experiments.p04_resilient_replay.evaluation.faults import Interrupting
from experiments.p04_resilient_replay.evaluation.fixtures import (
    Provisioned,
    RecordInspector,
    reader,
)
from experiments.p04_resilient_replay.hook import Decision, Hook, Pending, Verdict
from experiments.p04_resilient_replay.isolation import (
    Candidate,
    EvaluatorVerdict,
    Finding,
    classify,
    isolate,
    reproduce,
)
from experiments.p04_resilient_replay.mapping import parse_resilience, record, run_status
from experiments.p04_resilient_replay.preconditions import Requirement, unmet
from experiments.p04_resilient_replay.resilient import ResilientReplayer

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_resilient_replay"
CORE = (
    "attempt.py",
    "hook.py",
    "journal.py",
    "preconditions.py",
    "mapping.py",
    "resilient.py",
    "isolation.py",
)
SCOPE = Scope("tenant-double", "product-double")
B, R, L = Control.BUTTON, Control.ROW, Control.LINK


@dataclass(slots=True)
class _Item:
    name: str


@dataclass(slots=True)
class _Ticket:
    item: int
    qty: int
    status: str = "open"


@dataclass(slots=True)
class _State:
    items: list[_Item] = field(default_factory=list)
    tickets: list[_Ticket] = field(default_factory=list)


class Desk:
    """Generic double: writers open tickets against items; checkers close tickets."""

    def __init__(
        self,
        *,
        release: str = "desk 1",
        labels: Mapping[str, str] | None = None,
        close_works: bool = True,
    ) -> None:
        self._release, self._labels, self._close_works = release, dict(labels or {}), close_works
        self._state, self._role, self._route, self._alert = _State(), "writer", "/items", ""

    def profile(self) -> Profile:
        return Profile(roles=("writer", "checker"), datasets=("empty", "sample"))

    def reset(self, *, dataset: str, role: str) -> Observation:
        state = _State()
        if dataset.startswith("fresh-"):
            rng = random.Random(int(dataset.removeprefix("fresh-")))
            state.items = [_Item(f"Item {rng.randint(100, 999)}") for _ in range(3)]
        elif dataset == "sample":
            state.items = [_Item("Bolt"), _Item("Nut")]
            state.tickets = [_Ticket(1, 2)]
        self._state, self._role, self._route, self._alert = state, role, "/items", ""
        return self._render()

    def _l(self, text: str) -> str:
        return str(self._labels.get(text, text))

    def _render(self) -> Observation:
        parts = self._route.strip("/").split("/")
        body: list[Element] = [
            Element(L, "Items", target="/items"),
            Element(L, "Tickets", target="/tickets"),
        ]
        if parts == ["items"]:
            body += [
                Element(R, i.name, target=f"/items/{n + 1}")
                for n, i in enumerate(self._state.items)
            ]
        elif parts[0] == "items" and len(parts) == 2:
            body.append(Element(Control.HEADING, self._state.items[int(parts[1]) - 1].name))
            if self._role == "writer":
                body.append(Element(B, self._l("Open ticket")))
        elif parts[0] == "items":
            body += [
                Element(Control.FIELD, "Quantity", name="qty", input=InputKind.NUMBER),
                Element(B, self._l("File ticket")),
            ]
        elif parts == ["tickets"]:
            body += [
                Element(R, f"Ticket {n + 1}", target=f"/tickets/{n + 1}")
                for n in range(len(self._state.tickets))
            ]
        else:
            ticket = self._state.tickets[int(parts[1]) - 1]
            body.append(Element(Control.TEXT, "Status", value=ticket.status))
            if self._role == "checker" and ticket.status == "open":
                body.append(Element(B, self._l("Close ticket")))
        if self._alert:
            body.append(Element(Control.ALERT, self._alert))
        return Observation(self._route, self._release, self._role, tuple(body))

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        matches = [
            e
            for e in self._render().elements
            if e.control is locator.control and e.label == locator.label
        ]
        if len(matches) != 1:
            raise LocatorError(f"{locator} matched {len(matches)}")
        element = matches[0]
        self._alert = ""
        if element.control in (L, R):
            self._route = element.target
            return self._render()
        action = {self._l(t): t for t in ("Open ticket", "File ticket", "Close ticket")}.get(
            element.label
        )
        if action == "Open ticket":
            self._route += "/open"
        elif action == "File ticket":
            qty = inputs.get("qty", "")
            if not qty.isdigit() or not 1 <= int(qty) <= 5:
                self._alert = "Invalid quantity"
            else:
                self._state.tickets.append(_Ticket(int(self._route.split("/")[2]), int(qty)))
                self._route = f"/tickets/{len(self._state.tickets)}"
        elif action == "Close ticket" and self._close_works:
            self._state.tickets[int(self._route.split("/")[2]) - 1].status = "closed"
        return self._render()


def _open(sent: Sent, before: Snapshot, after: Snapshot) -> list[str]:
    added = after["tickets"][len(before["tickets"]) :]
    return [] if len(added) == 1 and added[0]["status"] == "open" else ["no ticket opened"]


def _close(sent: Sent, before: Snapshot, after: Snapshot) -> list[str]:
    number = int(sent.rows[0].removeprefix("Ticket ")) - 1 if sent.rows else -1
    if not 0 <= number < len(after["tickets"]) or after["tickets"][number]["status"] != "closed":
        return ["ticket not closed"]
    return []


OPEN = "action:/items/{id}/open|button|create|/tickets/{id}"
CLOSE = "action:/tickets/{id}|button|update|/tickets/{id}"
EXPECT = {OPEN: Expectation(OPEN, {"tickets": 1}, _open), CLOSE: Expectation(CLOSE, {}, _close)}
DEMOS = (
    Demonstration(
        "writer-guide",
        "writer",
        "sample",
        (
            (Locator(R, "Bolt"), ()),
            (Locator(B, "Open ticket"), ()),
            (Locator(B, "File ticket"), (("qty", "2"),)),
        ),
    ),
    Demonstration(
        "checker-guide",
        "checker",
        "sample",
        (
            (Locator(L, "Tickets"), ()),
            (Locator(R, "Ticket 1"), ()),
            (Locator(B, "Close ticket"), ()),
        ),
    ),
)
TICKETS = (Requirement("tickets", 1, (("status", "open"),)),)


def _seed_ticket(target: Application) -> None:
    vars(target)["_state"].tickets.append(_Ticket(1, 1))


def _reason(found: Candidate | str) -> str:
    if isinstance(found, str):
        return found
    raise AssertionError(f"expected a reason, got a candidate for {found.locator}")


class World:
    """One discovery session on the double, a #111 replayer and the resilient layer."""

    def __init__(self) -> None:
        self.session = Session(SCOPE)
        self.session.explore(Desk(), DEMOS)
        self.seen = frozenset(e.dataset for e in self.session.evidence())
        self.replayer = Replayer(self.session.knowledge, self.seen)
        self.layer = ResilientReplayer(self.replayer)
        drafts = {d.role: d for d in self.session.drafts()}
        self.open: Plan = plan(self.session, drafts["writer"], SCOPE)
        self.close: Plan = plan(self.session, drafts["checker"], SCOPE)

    def run(
        self,
        p: Plan,
        dataset: str,
        *,
        target: Desk | None = None,
        wrap: Callable[[Application], Application] | None = None,
        provision: bool = False,
        **options: Any,
    ) -> tuple[Attempt, Recorder, dict[str, Snapshot]]:
        desk = target or Desk()
        base: Application = Provisioned(desk, _seed_ticket) if provision else desk
        recorder = Recorder(base, reader(desk))
        references = recorder.references()
        app = wrap(recorder) if wrap else recorder
        attempt = self.layer.run(p, app, Request(SCOPE, p.role, dataset), **options)
        return attempt, recorder, references

    def verdict(self, attempt: Attempt, recorder: Recorder, refs: dict[str, Snapshot]) -> str:
        return verify(attempt.run.record(), recorder.events, refs, EXPECT).verdict


def _approve(actor: str, kind: InterventionKind = InterventionKind.APPROVED) -> Any:
    return lambda pending: Decision(Verdict.ALLOW, actor, "checked the amount", kind)


class InterruptionTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.world = World()

    def test_intent_is_journalled_before_the_port_is_called(self) -> None:
        seen: list[tuple[Phase, ...]] = []
        layer = self.world.layer

        class Spy:
            def __init__(self, app: Application) -> None:
                self._app = app

            def profile(self) -> Profile:
                return self._app.profile()

            def reset(self, *, dataset: str, role: str) -> Observation:
                return self._app.reset(dataset=dataset, role=role)

            def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
                seen.append(tuple(e.phase for e in layer.journal.entries))
                return self._app.act(locator, inputs)

        attempt, *_ = self.world.run(self.world.open, "fresh-11", wrap=Spy)
        self.assertEqual(attempt.outcome, Outcome.PASSED)
        self.assertEqual(len(seen), 3)
        for count, phases in enumerate(seen):
            self.assertEqual(phases[-1], Phase.INTENT)
            self.assertEqual(len(phases), 2 * count + 1)

    def test_interruption_before_delivery_is_recorded_and_cleaned(self) -> None:
        wrap = lambda app: Interrupting(app, "File ticket", delivered=False)  # noqa: E731
        attempt, recorder, refs = self.world.run(self.world.open, "fresh-12", wrap=wrap)
        self.assertEqual(attempt.outcome, Outcome.INTERRUPTED)
        self.assertIn("ConnectionError", attempt.stop_reason)
        self.assertEqual(attempt.actor, AUTOMATION)
        self.assertEqual(attempt.delivery, Delivery.UNCONFIRMED)
        self.assertEqual(attempt.cleanup, Cleanup.CLEANED)
        self.assertEqual(attempt.completion, Completion.INCOMPLETE)
        lost = [d for d in attempt.dispatches if d.phase is Phase.LOST]
        self.assertEqual([d.step for d in lost], [2])
        run = attempt.run
        self.assertIn(run, self.world.replayer.runs)
        self.assertEqual(run.status, Status.INCONCLUSIVE)
        self.assertTrue(run.reason.startswith("interrupted: "))
        self.assertEqual((run.failed_step, len(run.steps), run.cleaned), (2, 2, True))
        self.assertEqual(self.world.verdict(attempt, recorder, refs), "automation")
        self.assertIsInstance(diagnose(self.world.open, run, self.world.session), str)
        again, *_ = self.world.run(self.world.open, "fresh-12")
        self.assertEqual(again.outcome, Outcome.REFUSED)
        self.assertIn("already used", again.stop_reason)

    def test_interruption_after_delivery_is_caught_by_the_evaluator(self) -> None:
        wrap = lambda app: Interrupting(app, "File ticket", delivered=True)  # noqa: E731
        attempt, recorder, refs = self.world.run(self.world.open, "fresh-13", wrap=wrap)
        self.assertEqual(
            (attempt.outcome, attempt.delivery), (Outcome.INTERRUPTED, Delivery.UNCONFIRMED)
        )
        self.assertEqual(self.world.verdict(attempt, recorder, refs), "disputed")
        self.assertEqual(recorder.events[-1].kind, "reset")

    def test_base_exception_is_recorded_then_raised(self) -> None:
        class Stop:
            def __init__(self, app: Application) -> None:
                self._app = app

            def profile(self) -> Profile:
                return self._app.profile()

            def reset(self, *, dataset: str, role: str) -> Observation:
                return self._app.reset(dataset=dataset, role=role)

            def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.world.run(self.world.open, "fresh-14", wrap=Stop)
        (attempt,) = self.world.layer.attempts
        self.assertEqual((attempt.outcome, attempt.cleanup), (Outcome.INTERRUPTED, Cleanup.SKIPPED))
        self.assertEqual(attempt.delivery, Delivery.UNCONFIRMED)

    def test_failed_cleanup_is_recorded(self) -> None:
        class Brittle:
            def __init__(self, app: Application) -> None:
                self._app, self._resets = app, 0

            def profile(self) -> Profile:
                return self._app.profile()

            def reset(self, *, dataset: str, role: str) -> Observation:
                self._resets += 1
                if self._resets > 1:
                    raise ConnectionError("reset unavailable")
                return self._app.reset(dataset=dataset, role=role)

            def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
                return self._app.act(locator, inputs)

        attempt, *_ = self.world.run(self.world.open, "fresh-15", wrap=Brittle)
        self.assertEqual((attempt.outcome, attempt.cleanup), (Outcome.PASSED, Cleanup.FAILED))
        self.assertFalse(attempt.run.cleaned)


class InterventionTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.world = World()

    def hook(self, decide: Any, steps: frozenset[int] = frozenset({2})) -> Hook:
        return Hook(SCOPE, self.world.open.procedure.key, steps, decide)

    def test_pause_stops_before_the_step_is_dispatched(self) -> None:
        pause = self.hook(lambda p: Decision(Verdict.PAUSE, AUTOMATION, "amount needs review"))
        attempt, recorder, refs = self.world.run(self.world.open, "fresh-21", hook=pause)
        self.assertEqual(attempt.outcome, Outcome.PAUSED)
        self.assertEqual({d.step for d in attempt.dispatches}, {0, 1})
        self.assertEqual((attempt.delivery, attempt.cleanup), (Delivery.CONFIRMED, Cleanup.CLEANED))
        self.assertEqual(attempt.run.status, Status.INCONCLUSIVE)
        self.assertEqual(self.world.verdict(attempt, recorder, refs), "automation")

    def test_pause_before_the_first_step_touches_nothing(self) -> None:
        hook = self.hook(lambda p: Decision(Verdict.PAUSE, "lead-a", "hold"), frozenset({0}))
        attempt, recorder, refs = self.world.run(self.world.open, "fresh-22", hook=hook)
        self.assertEqual((attempt.outcome, attempt.delivery), (Outcome.PAUSED, Delivery.NONE))
        self.assertEqual(
            (attempt.run.status, attempt.cleanup), (Status.REFUSED, Cleanup.NOT_NEEDED)
        )
        self.assertEqual(self.world.verdict(attempt, recorder, refs), "refused")

    def test_human_approval_makes_the_run_assisted(self) -> None:
        hook = self.hook(_approve("lead-a"))
        assisted, recorder, refs = self.world.run(self.world.open, "fresh-23", hook=hook)
        plain, *_ = self.world.run(self.world.open, "fresh-24")
        self.assertEqual(assisted.completion, Completion.ASSISTED)
        self.assertEqual(
            assisted.interventions,
            (Intervention("lead-a", 2, InterventionKind.APPROVED, "checked the amount"),),
        )
        self.assertEqual(assisted.actors, (AUTOMATION, "lead-a"))
        self.assertEqual(self.world.verdict(assisted, recorder, refs), "verified")
        self.assertEqual(plain.completion, Completion.AUTONOMOUS)
        self.assertEqual(autonomous(self.world.layer.attempts), (plain.run,))

    def test_performed_step_is_attributed_to_the_human(self) -> None:
        hook = self.hook(_approve("lead-a", InterventionKind.PERFORMED))
        attempt, *_ = self.world.run(self.world.open, "fresh-25", hook=hook)
        actors = {d.step: d.actor for d in attempt.dispatches}
        self.assertEqual(actors, {0: AUTOMATION, 1: AUTOMATION, 2: "lead-a"})
        self.assertEqual(attempt.completion, Completion.ASSISTED)

    def test_automation_allow_is_autonomous(self) -> None:
        hook = self.hook(lambda p: Decision(Verdict.ALLOW))
        attempt, *_ = self.world.run(self.world.open, "fresh-26", hook=hook)
        self.assertEqual(attempt.completion, Completion.AUTONOMOUS)

    def test_hook_for_another_scope_or_procedure_is_refused_untouched(self) -> None:
        other = Hook(
            Scope("tenant-other", "product-double"),
            self.world.open.procedure.key,
            frozenset({2}),
            _approve("lead-a"),
        )
        wrong = Hook(SCOPE, self.world.close.procedure.key, frozenset({2}), _approve("lead-a"))
        for hook in (other, wrong):
            attempt, recorder, _ = self.world.run(self.world.open, "fresh-27", hook=hook)
            self.assertEqual(attempt.outcome, Outcome.REFUSED)
            self.assertEqual(recorder.events, [])

    def test_hook_cannot_change_what_is_dispatched(self) -> None:
        captured: list[Pending] = []

        def decide(pending: Pending) -> Decision:
            captured.append(pending)
            return Decision(Verdict.ALLOW)

        attempt, *_ = self.world.run(
            self.world.open, "fresh-28", hook=self.hook(decide, frozenset({0, 1, 2}))
        )
        sent = [(d.locator, d.inputs) for d in attempt.dispatches if d.phase is Phase.INTENT]
        self.assertEqual([(p.locator, p.inputs) for p in captured], sent)
        self.assertEqual({p.scope for p in captured}, {SCOPE})

    def test_invalid_decisions_and_interventions_are_rejected(self) -> None:
        for build in (
            lambda: Decision(Verdict.ALLOW, "Replayer ", "x", InterventionKind.APPROVED),
            lambda: Decision(Verdict.ALLOW, "lead-a"),
            lambda: Decision(Verdict.ALLOW, AUTOMATION, "x", InterventionKind.APPROVED),
            lambda: Decision(Verdict.PAUSE, "lead-a", ""),
            lambda: Decision(Verdict.ALLOW, " "),
            lambda: Intervention("replayer", 0, InterventionKind.APPROVED, "x"),
            lambda: Intervention("lead-a", 0, InterventionKind.APPROVED, " "),
            lambda: Hook(SCOPE, "k", frozenset(), _approve("a")),
            lambda: Hook(SCOPE, "k", frozenset({-1}), _approve("a")),
        ):
            with self.assertRaises(ValueError):
                build()


class PreconditionTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.world = World()

    def test_missing_starting_records_stop_before_any_interaction(self) -> None:
        desk = Desk()
        inspector = RecordInspector(desk, reader(desk))
        attempt, recorder, _ = self.world.run(
            self.world.close, "fresh-31", target=desk, requirements=TICKETS, inspector=inspector
        )
        self.assertEqual(attempt.outcome, Outcome.PRECONDITION_UNMET)
        self.assertEqual(attempt.unmet, ("needs 1 tickets with status=open, found 0",))
        self.assertEqual((attempt.delivery, attempt.run.status), (Delivery.NONE, Status.REFUSED))
        self.assertEqual(recorder.events, [])

    def test_provisioned_fresh_fixture_satisfies_the_requirement(self) -> None:
        desk = Desk()
        provisioned = Provisioned(desk, _seed_ticket)
        inspector = RecordInspector(provisioned, reader(desk))
        attempt, recorder, refs = self.world.run(
            self.world.close,
            "fresh-32",
            target=desk,
            provision=True,
            requirements=TICKETS,
            inspector=inspector,
        )
        self.assertEqual(attempt.outcome, Outcome.PASSED)
        self.assertEqual(self.world.verdict(attempt, recorder, refs), "verified")
        self.assertEqual(inspector.inspected, ["fresh-32"])

    def test_discovery_data_is_still_refused_and_never_inspected(self) -> None:
        desk = Desk()
        inspector = RecordInspector(desk, reader(desk))
        for dataset in ("sample", *sorted(self.world.seen)):
            attempt, *_ = self.world.run(
                self.world.close,
                dataset,
                target=desk,
                provision=True,
                requirements=TICKETS,
                inspector=inspector,
            )
            self.assertEqual(attempt.outcome, Outcome.REFUSED)
            self.assertIn("not fresh", attempt.stop_reason)
        self.assertEqual(inspector.inspected, [])

    def test_provisioning_leaves_listed_datasets_unchanged(self) -> None:
        desk = Desk()
        provisioned = Provisioned(desk, _seed_ticket)
        provisioned.reset(dataset="sample", role="checker")
        self.assertEqual(len(records(desk)["tickets"]), 1)
        self.assertEqual(provisioned.provisioned, [])

    def test_requirements_validate_and_describe(self) -> None:
        for build in (
            lambda: Requirement("", 1),
            lambda: Requirement("tickets", 0),
            lambda: Requirement("tickets", 1, (("status", ""),)),
        ):
            with self.assertRaises(ValueError):
                build()
        data = {"tickets": [{"status": "open"}, {"status": "closed"}]}
        self.assertEqual(unmet(TICKETS, data), ())
        self.assertEqual(
            unmet((Requirement("tickets", 2, (("status", "open"),)),), data),
            ("needs 2 tickets with status=open, found 1",),
        )

    def test_requirements_without_an_inspector_are_a_configuration_error(self) -> None:
        with self.assertRaises(ValueError):
            self.world.run(self.world.close, "fresh-33", requirements=TICKETS)


class IsolationTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.world = World()

    def relabel(
        self, release: str, close_works: bool
    ) -> tuple[Attempt, Candidate, tuple[Run, str]]:
        def make() -> Desk:
            return Desk(
                release=release, labels={"Close ticket": "Resolve ticket"}, close_works=close_works
            )

        self.world.session.explore(make())
        before = list(self.world.replayer.runs)
        attempt, *_ = self.world.run(self.world.close, "fresh-41", target=make(), provision=True)
        found = isolate(self.world.close, attempt.run, self.world.session)
        if not isinstance(found, Candidate):
            self.fail(found)
        desk = make()
        recorder = Recorder(Provisioned(desk, _seed_ticket), reader(desk))
        refs = recorder.references()
        _, run = reproduce(
            found,
            self.world.replayer,
            recorder,
            Request(SCOPE, "checker", "fresh-42"),
        )
        verdict = verify(run.record(), recorder.events, refs, EXPECT).verdict
        self.assertEqual(self.world.replayer.runs, [*before, attempt.run])
        return attempt, found, (run, verdict)

    def test_relabel_masking_a_regression_is_exposed_in_isolation(self) -> None:
        attempt, candidate, (run, verdict) = self.relabel("desk 2", close_works=False)
        self.assertEqual(attempt.outcome, Outcome.INCONCLUSIVE)
        self.assertIsInstance(diagnose(self.world.close, attempt.run, self.world.session), str)
        self.assertEqual(candidate.locator, "button:Resolve ticket")
        self.assertEqual(candidate.original, attempt.run)
        self.assertEqual(
            [(s.action, s.assertion) for s in candidate.plan.procedure.steps],
            [(s.action, s.assertion) for s in self.world.close.procedure.steps],
        )
        self.assertEqual((run.status, run.failed_step, verdict), (Status.FAILED, 2, "regression"))
        finding = classify(candidate, run, EvaluatorVerdict(verdict))
        self.assertEqual(finding, Finding.REGRESSION)

    def test_label_only_change_reproduces_without_promotion(self) -> None:
        _, candidate, (run, verdict) = self.relabel("desk 3", close_works=True)
        self.assertEqual((run.status, verdict), (Status.PASSED, "verified"))
        self.assertEqual(classify(candidate, run, EvaluatorVerdict.VERIFIED), Finding.LABEL_ONLY)
        self.assertEqual(candidate.repair.candidate.revision, 2)

    def test_classification_needs_evaluator_agreement(self) -> None:
        _, candidate, (run, _) = self.relabel("desk 4", close_works=False)
        self.assertEqual(classify(candidate, run, EvaluatorVerdict.DISPUTED), Finding.UNRESOLVED)
        with self.assertRaises(ValueError):
            EvaluatorVerdict("passed")

    def test_isolation_refuses_non_automation_or_unchanged_labels(self) -> None:
        passed, *_ = self.world.run(self.world.close, "fresh-43", provision=True)
        self.assertIn(
            "not an automation failure",
            _reason(isolate(self.world.close, passed.run, self.world.session)),
        )
        broken, *_ = self.world.run(
            self.world.close, "fresh-44", target=Desk(close_works=False), provision=True
        )
        self.assertEqual(broken.outcome, Outcome.FAILED)
        stray = replace(
            passed.run, status=Status.INCONCLUSIVE, reason="automation: x", failed_step=2
        )
        self.assertIn(
            "still visible", _reason(isolate(self.world.close, stray, self.world.session))
        )
        other = replace(stray, digest="0" * 16)
        self.assertIn("not evidence", _reason(isolate(self.world.close, other, self.world.session)))


class MappingTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.world = World()

    def test_records_round_trip_through_the_typed_parser(self) -> None:
        hook = Hook(SCOPE, self.world.open.procedure.key, frozenset({2}), _approve("lead-a"))
        wrap = lambda app: Interrupting(app, "Open ticket", delivered=False)  # noqa: E731
        attempts = [
            self.world.run(self.world.open, "fresh-51")[0],
            self.world.run(self.world.open, "fresh-52", hook=hook)[0],
            self.world.run(self.world.open, "fresh-53", wrap=wrap)[0],
            self.world.run(self.world.open, "sample")[0],
        ]
        for attempt in attempts:
            body = json.loads(json.dumps(record(attempt)))
            self.assertEqual(
                {k: v for k, v in body.items() if k != "resilience"},
                json.loads(json.dumps(attempt.run.record())),
            )
            parsed = parse_resilience(body["resilience"])
            self.assertEqual(
                (
                    parsed.attempt,
                    parsed.outcome,
                    parsed.delivery,
                    parsed.cleanup,
                    parsed.completion,
                    parsed.interventions,
                ),
                (
                    attempt.id,
                    attempt.outcome,
                    attempt.delivery,
                    attempt.cleanup,
                    attempt.completion,
                    attempt.interventions,
                ),
            )

    def test_malformed_records_are_rejected(self) -> None:
        attempt, *_ = self.world.run(
            self.world.open,
            "fresh-54",
            hook=Hook(SCOPE, self.world.open.procedure.key, frozenset({2}), _approve("lead-a")),
        )
        good = json.loads(json.dumps(record(attempt)))["resilience"]
        for change in (
            {"outcome": "done"},
            {"completion": "autonomous"},
            {
                "interventions": [
                    {"actor": "replayer", "step": 2, "kind": "approved", "reason": "x"}
                ]
            },
            {
                "interventions": [
                    {"actor": "lead-a", "step": "2", "kind": "approved", "reason": "x"}
                ]
            },
            {"unmet": "none"},
            {"dispatches": [{"sequence": 1, "phase": "sent"}]},
            {"actor": 3},
        ):
            with self.assertRaises(ValueError):
                parse_resilience({**good, **change})

    def test_status_mapping_is_explicit(self) -> None:
        expected = {
            (Outcome.PAUSED, False): Status.REFUSED,
            (Outcome.PAUSED, True): Status.INCONCLUSIVE,
            (Outcome.INTERRUPTED, False): Status.REFUSED,
            (Outcome.INTERRUPTED, True): Status.INCONCLUSIVE,
            (Outcome.PRECONDITION_UNMET, False): Status.REFUSED,
            (Outcome.PASSED, True): Status.PASSED,
            (Outcome.FAILED, True): Status.FAILED,
        }
        for (outcome, dispatched), status in expected.items():
            self.assertIs(run_status(outcome, dispatched), status)


class BoundaryTests(unittest.TestCase):
    def test_core_has_no_target_vocabulary_or_target_imports(self) -> None:
        words = (
            "seed",
            "harbor",
            "loan",
            "berth",
            "reservation",
            "variety",
            "vessel",
            "ticket",
            "desk",
        )
        for name in CORE:
            source = (PACKAGE / name).read_text().lower()
            for word in words:
                self.assertNotIn(word, source, f"{name} mentions {word}")
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.ImportFrom):
                    module = node.module or ""
                    self.assertNotIn("targets", module, name)
                    self.assertNotIn("evaluation", module, name)

    def test_nothing_in_the_layer_can_promote(self) -> None:
        for path in PACKAGE.rglob("*.py"):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    names = {alias.name for alias in node.names}
                    self.assertFalse(names & {"Gate", "promote"}, path.name)

    def test_frozen_files_match_the_manifest(self) -> None:
        manifest = json.loads((PACKAGE / "freeze.json").read_text())
        self.assertEqual(manifest["contract"], "p04-resilient-replay-1")
        for name, expected in manifest["files"].items():
            actual = hashlib.sha256((PACKAGE / name).read_bytes()).hexdigest()
            self.assertEqual(actual, expected, name)


if __name__ == "__main__":
    unittest.main()
