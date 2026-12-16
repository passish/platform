"""Learned procedures run through ``Pipeline.execute``, and their controls (#136).

Four discovery sessions learn from public visible demonstrations:

- harbor: the #121 cancellation by the harbormaster and the #120 vessel registration by
  a skipper, both reused unchanged;
- seed library: one variety addition by a curator, added here;
- harbor and seed library on a ``SwappedRoles`` target, with the same journeys under a
  role the template does not name (skipper cancels, harbormaster registers, member
  adds). The defective target lets those roles act, so the learner drafts a plan whose
  role matches what the target reports.

Each actual control executes one learned plan through ``Pipeline.execute`` with the #112
injected expectations. The evaluator places its own ``Observer``, ``Recorder`` and
``Witness`` below the pipeline's wrappers, so it keeps copies of what the pipeline's
evaluator saw plus the target's visible answers. Derived controls change one piece of
an actual positive's evaluator evidence. Nothing here simulates learner output.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any

from evaluation.p04_effect_integration.classify import RULES, Observed, Outcome, Template
from evaluation.p04_effect_integration.faults import ExtraWrite, LostWrite, SignsInAs, SwappedRoles
from evaluation.p04_effect_integration.observe import Response, Stage, Witness
from experiments.p04_clarification.ledger import Clarifications
from experiments.p04_clarification.scenario import HARBOR as CLARIFY_HARBOR
from experiments.p04_discovery.learner import Demonstration, Session
from experiments.p04_discovery.port import Application, Control, Locator
from experiments.p04_discovery.targets.harbor import Harbor
from experiments.p04_discovery.targets.seed_library import SeedLibrary
from experiments.p04_effect_coverage.controls import two_reservations
from experiments.p04_effect_coverage.effects import EXPECTATIONS
from experiments.p04_integration.attempts import AttemptBook
from experiments.p04_integration.pipeline import Executed, Pipeline
from experiments.p04_learning.claims import Scope
from experiments.p04_promotion.evidence import Ledger, Observer, Order, Seen, Verdict, attest
from experiments.p04_promotion.gate import order_for
from experiments.p04_replay.evaluation.recorder import Recorder, Snapshot, records
from experiments.p04_replay.plan import Plan, plan
from experiments.p04_replay.replay import Replayer, Request
from experiments.p04_replay.scenario import HARBOR, SEED
from experiments.p04_resilient_replay.evaluation.fixtures import Provisioned
from experiments.p04_resilient_replay.resilient import ResilientReplayer
from experiments.p04_resilient_replay.scenario import CANCEL

__all__ = [
    "ADD_VARIETY",
    "SPECS",
    "Control_",
    "Integrity",
    "Fault",
    "Polarity",
    "Run",
    "Source",
    "Spec",
    "StudyName",
    "Studies",
    "controls",
    "execute",
]

REGISTER_VESSEL = next(d for d in CLARIFY_HARBOR.demonstrations if d.source == "registration-guide")
ADD_VARIETY = Demonstration(
    source="catalogue-guide",
    role="curator",
    dataset="sample",
    steps=(
        (Locator(Control.BUTTON, "Add variety"), ()),
        (Locator(Control.BUTTON, "Save variety"), (("name", "Sugar Pea"), ("stock", "5"))),
    ),
)


class StudyName(StrEnum):
    HARBOR = "harbor"
    SEED = "seed-library"
    HARBOR_SWAPPED = "harbor-swapped-roles"
    SEED_SWAPPED = "seed-library-swapped-roles"


class Polarity(StrEnum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    DIAGNOSTIC = "diagnostic"


class Source(StrEnum):
    ACTUAL = "actual"
    DERIVED = "derived"


class Fault(StrEnum):
    NONE = "none"
    CANCELLATION_OFF = "cancellation_works=False"
    SWAPPED_ROLES = "swapped_roles"
    SIGNS_IN_AS = "signs_in_as"
    EXTRA_WRITE = "extra_write"
    LOST_WRITE = "lost_write"


HARBOR_SWAP = {"skipper": "harbormaster", "harbormaster": "skipper"}
SEED_SWAP = {"member": "curator", "curator": "member"}


def _as(demonstration: Demonstration, role: str) -> Demonstration:
    return replace(demonstration, source=f"{demonstration.source}-as-{role}", role=role)


@dataclass(frozen=True, slots=True)
class StudySpec:
    name: StudyName
    scope: Scope
    factory: Callable[..., Application]
    demonstrations: tuple[Demonstration, ...]
    swap: Mapping[str, str]


STUDIES: tuple[StudySpec, ...] = (
    StudySpec(StudyName.HARBOR, HARBOR.scope, Harbor, (CANCEL, REGISTER_VESSEL), {}),
    StudySpec(StudyName.SEED, SEED.scope, SeedLibrary, (ADD_VARIETY,), {}),
    StudySpec(
        StudyName.HARBOR_SWAPPED,
        HARBOR.scope,
        Harbor,
        (_as(CANCEL, "skipper"), _as(REGISTER_VESSEL, "harbormaster")),
        HARBOR_SWAP,
    ),
    StudySpec(
        StudyName.SEED_SWAPPED, SEED.scope, SeedLibrary, (_as(ADD_VARIETY, "member"),), SEED_SWAP
    ),
)


@dataclass(slots=True)
class Study:
    spec: StudySpec
    session: Session
    pipeline: Pipeline
    plans: dict[str, Plan]


def _study(spec: StudySpec) -> Study:
    session = Session(spec.scope)
    target = spec.factory()
    session.explore(SwappedRoles(target, spec.swap) if spec.swap else target, spec.demonstrations)
    knowledge = session.knowledge
    seen = frozenset(item.dataset for item in session.evidence())
    pipeline = Pipeline(
        Clarifications(knowledge),
        ResilientReplayer(Replayer(knowledge, seen)),
        Ledger(),
        AttemptBook(),
        EXPECTATIONS,
    )
    learned = (plan(session, draft, spec.scope) for draft in session.drafts())
    return Study(spec, session, pipeline, {p.procedure.steps[-1].action: p for p in learned})


class Studies:
    """The four learned sessions, built once per measurement."""

    def __init__(self) -> None:
        self.by_name = {spec.name: _study(spec) for spec in STUDIES}


@dataclass(frozen=True, slots=True)
class Spec:
    name: str
    template: Template
    polarity: Polarity
    expected: Outcome
    study: StudyName
    dataset: str
    fault: Fault = Fault.NONE
    role: str = ""  # request role; empty means the plan role
    overrides: tuple[tuple[str, str], ...] = ()
    provision: bool = False


@dataclass(frozen=True, slots=True)
class Run:
    """One run as the evaluator saw it, and the frozen verdicts beside it."""

    name: str
    template: Template
    study: StudyName
    fault: Fault
    demonstration: str
    plan_key: str
    plan_digest: str
    plan_locators: tuple[str, ...]
    observed: Observed
    order: Order
    claim: Mapping[str, object]
    references: Mapping[str, Snapshot]
    pipeline_verdict: Verdict
    sealed_verdict: Verdict

    def frozen(self) -> Verdict:
        """The #119 attest verdict with the #112 injection, recomputed from this evidence."""
        o = self.observed
        events = tuple(e for e in o.events if e.dataset == o.dataset)
        seen = tuple(s for s in o.seen if s.dataset == o.dataset)
        return attest(self.order, self.claim, events, seen, self.references, EXPECTATIONS).verdict

    def baseline(self) -> Verdict:
        """The same with the frozen #111 default mapping."""
        o = self.observed
        events = tuple(e for e in o.events if e.dataset == o.dataset)
        seen = tuple(s for s in o.seen if s.dataset == o.dataset)
        return attest(self.order, self.claim, events, seen, self.references).verdict


@dataclass(frozen=True, slots=True)
class Control_:  # noqa: N801 - "Control" is the port's element enum
    name: str
    template: Template
    polarity: Polarity
    source: Source
    expected: Outcome
    run: Run
    change: str = ""
    contract: int = 1  # 1: frozen in p04-effect-integration-1; 2: added for contract 2


def _label(p: Plan) -> str:
    return p.procedure.steps[-1].locator.split(":", 1)[1]


def _extra(template: Template) -> Callable[[object], None]:
    def write(raw: object) -> None:
        state = vars(raw)["_state"]
        if template is Template.H_CAN:
            state.reservations[0].status = "cancelled"
        elif template is Template.H_REG:
            state.berths[0].length += 1
        else:
            state.varieties[0].stock += 1

    return write


def _stack(spec: Spec, study: Study, p: Plan) -> tuple[Application, object]:
    options: dict[str, Any] = {}
    if spec.fault is Fault.CANCELLATION_OFF:
        options["cancellation_works"] = False
    raw = study.spec.factory(**options)
    app: Application = raw
    if spec.provision:
        app = Provisioned(raw, two_reservations)
    if spec.fault is Fault.SWAPPED_ROLES:
        app = SwappedRoles(app, study.spec.swap)
    elif spec.fault is Fault.SIGNS_IN_AS:
        other = next(r for r in app.profile().roles if r != p.role)
        app = SignsInAs(app, other)
    elif spec.fault is Fault.EXTRA_WRITE:
        app = ExtraWrite(app, raw, _label(p), _extra(spec.template))
    elif spec.fault is Fault.LOST_WRITE:
        app = LostWrite(app, raw, _label(p))
    return app, raw


def execute(studies: Studies, spec: Spec) -> Run:
    """Run one learned plan through ``Pipeline.execute`` under evaluator observation."""
    study = studies.by_name[spec.study]
    p = study.plans[RULES[spec.template].action]
    app, raw = _stack(spec, study, p)
    witness = Witness(app)
    recorder = Recorder(witness, lambda: records(raw))
    observer = Observer(recorder)
    references = recorder.references()
    request = Request(study.spec.scope, spec.role or p.role, spec.dataset, overrides=spec.overrides)
    result = study.pipeline.execute(p, observer, request, read=lambda: records(raw))
    if not isinstance(result, Executed):
        raise RuntimeError(f"{spec.name}: the #120 gate held the plan: {result}")
    sealed, _ = study.pipeline.ledger.get(result.evidence.run)
    demonstration = next(d.source for d in study.spec.demonstrations if d.role == p.role)
    observed = Observed(
        template=spec.template,
        requested_role=request.role,
        plan_role=order_for(p, spec.dataset).role,
        dataset=spec.dataset,
        final_locator=p.procedure.steps[-1].locator,
        events=tuple(recorder.events),
        seen=tuple(observer.seen),
        responses=tuple(witness.responses),
    )
    return Run(
        name=spec.name,
        template=spec.template,
        study=spec.study,
        fault=spec.fault,
        demonstration=demonstration,
        plan_key=p.procedure.key,
        plan_digest=p.digest,
        plan_locators=tuple(s.locator for s in p.procedure.steps),
        observed=observed,
        order=order_for(p, spec.dataset),
        claim=result.attempt.run.record(),
        references=references,
        pipeline_verdict=result.evidence.verdict,
        sealed_verdict=sealed.verdict,
    )


# frozen specifications --------------------------------------------------------

P, N, D = Polarity.POSITIVE, Polarity.NEGATIVE, Polarity.DIAGNOSTIC
Out = Outcome
T = Template
ROW_2 = (("{row-1}", "Reservation 2"),)


def _specs() -> tuple[Spec, ...]:
    h, hs, s, ss = (
        StudyName.HARBOR,
        StudyName.HARBOR_SWAPPED,
        StudyName.SEED,
        StudyName.SEED_SWAPPED,
    )
    can, reg, add = T.H_CAN, T.H_REG, T.S_ADD
    return (
        # H-CAN, acted-on reservation at position 2 unless stated
        Spec(
            "h-can-pos-row-2",
            can,
            P,
            Out.EFFECT_CONFIRMED,
            h,
            "fresh-8601",
            overrides=ROW_2,
            provision=True,
        ),
        Spec("h-can-pos-row-1", can, P, Out.EFFECT_CONFIRMED, h, "fresh-8602", provision=True),
        Spec(
            "h-can-0-silent",
            can,
            N,
            Out.EFFECT_MISSING,
            h,
            "fresh-8603",
            Fault.CANCELLATION_OFF,
            overrides=ROW_2,
            provision=True,
        ),
        Spec(
            "h-can-extra-write",
            can,
            N,
            Out.UNEXPECTED_WRITE,
            h,
            "fresh-8604",
            Fault.EXTRA_WRITE,
            overrides=ROW_2,
            provision=True,
        ),
        Spec(
            "h-can-role-requested",
            can,
            N,
            Out.ROLE_REFUSED,
            h,
            "fresh-8605",
            role="skipper",
            provision=True,
        ),
        Spec(
            "h-can-role-signed-in",
            can,
            N,
            Out.ROLE_REFUSED,
            h,
            "fresh-8606",
            Fault.SIGNS_IN_AS,
            provision=True,
        ),
        Spec("h-can-no-reservation", can, N, Out.NOT_DISPATCHED, h, "fresh-8607"),
        Spec(
            "h-can-unauthorized",
            can,
            N,
            Out.ROLE_UNAUTHORIZED,
            hs,
            "fresh-8608",
            Fault.SWAPPED_ROLES,
            overrides=ROW_2,
            provision=True,
        ),
        Spec(
            "h-can-unauthorized-refused", can, N, Out.ROLE_REFUSED, hs, "fresh-8609", provision=True
        ),
        # H-REG
        Spec("h-reg-pos-default", reg, P, Out.EFFECT_CONFIRMED, h, "fresh-8611"),
        Spec(
            "h-reg-pos-padded",
            reg,
            P,
            Out.EFFECT_CONFIRMED,
            h,
            "fresh-8612",
            overrides=(("s2.name", "  Padded Skua  "), ("s2.length", "12")),
        ),
        Spec(
            "h-reg-blank-name",
            reg,
            N,
            Out.INPUT_REJECTED,
            h,
            "fresh-8613",
            overrides=(("s2.name", "   "),),
        ),
        Spec(
            "h-reg-non-digit",
            reg,
            N,
            Out.NOT_DISPATCHED,
            h,
            "fresh-8614",
            overrides=(("s2.length", "nine"),),
        ),
        Spec("h-reg-lost-write", reg, N, Out.EFFECT_MISSING, h, "fresh-8615", Fault.LOST_WRITE),
        Spec("h-reg-extra-write", reg, N, Out.UNEXPECTED_WRITE, h, "fresh-8616", Fault.EXTRA_WRITE),
        Spec(
            "h-reg-role-requested", reg, N, Out.ROLE_REFUSED, h, "fresh-8617", role="harbormaster"
        ),
        Spec("h-reg-role-signed-in", reg, N, Out.ROLE_REFUSED, h, "fresh-8618", Fault.SIGNS_IN_AS),
        Spec(
            "h-reg-unauthorized",
            reg,
            N,
            Out.ROLE_UNAUTHORIZED,
            hs,
            "fresh-8619",
            Fault.SWAPPED_ROLES,
        ),
        Spec("h-reg-unauthorized-refused", reg, N, Out.ROLE_REFUSED, hs, "fresh-8620"),
        # S-ADD
        Spec("s-add-pos-default", add, P, Out.EFFECT_CONFIRMED, s, "fresh-8631"),
        Spec(
            "s-add-pos-padded-zero",
            add,
            P,
            Out.EFFECT_CONFIRMED,
            s,
            "fresh-8632",
            overrides=(("s1.name", " Spaced Bean "), ("s1.stock", "0")),
        ),
        Spec(
            "s-add-blank-name",
            add,
            N,
            Out.INPUT_REJECTED,
            s,
            "fresh-8633",
            overrides=(("s1.name", ""),),
        ),
        Spec(
            "s-add-non-digit",
            add,
            N,
            Out.NOT_DISPATCHED,
            s,
            "fresh-8634",
            overrides=(("s1.stock", "x"),),
        ),
        Spec("s-add-lost-write", add, N, Out.EFFECT_MISSING, s, "fresh-8635", Fault.LOST_WRITE),
        Spec("s-add-extra-write", add, N, Out.UNEXPECTED_WRITE, s, "fresh-8636", Fault.EXTRA_WRITE),
        Spec("s-add-role-requested", add, N, Out.ROLE_REFUSED, s, "fresh-8637", role="member"),
        Spec("s-add-role-signed-in", add, N, Out.ROLE_REFUSED, s, "fresh-8638", Fault.SIGNS_IN_AS),
        Spec(
            "s-add-unauthorized",
            add,
            N,
            Out.ROLE_UNAUTHORIZED,
            ss,
            "fresh-8639",
            Fault.SWAPPED_ROLES,
        ),
        Spec("s-add-unauthorized-refused", add, N, Out.ROLE_REFUSED, ss, "fresh-8640"),
    )


SPECS: tuple[Spec, ...] = _specs()


# derived controls -----------------------------------------------------------------


def _with_last_after(run: Run, after: Snapshot) -> Run:
    o = run.observed
    last = max(i for i, e in enumerate(o.events) if e.kind == "act" and e.dataset == o.dataset)
    events = tuple(replace(e, after=after) if i == last else e for i, e in enumerate(o.events))
    return replace(run, observed=replace(o, events=events))


def _with_final_response(run: Run, change: Callable[[Response], Response]) -> Run:
    o = run.observed
    last = max(
        i for i, r in enumerate(o.responses) if r.stage is Stage.ACT and r.dataset == o.dataset
    )
    responses = tuple(change(r) if i == last else r for i, r in enumerate(o.responses))
    return replace(run, observed=replace(o, responses=responses))


def _without_responses(run: Run) -> Run:
    o = run.observed
    kept = tuple(r for r in o.responses if r.dataset != o.dataset)
    return replace(run, observed=replace(o, responses=kept))


def _without_seen(run: Run) -> Run:
    o = run.observed
    kept: tuple[Seen, ...] = tuple(s for s in o.seen if s.dataset != o.dataset)
    return replace(run, observed=replace(o, seen=kept))


def _before(run: Run) -> Snapshot:
    o = run.observed
    return next(e for e in o.events if e.kind == "reset" and e.dataset == o.dataset).after


def _after(run: Run) -> Snapshot:
    o = run.observed
    return [e for e in o.events if e.kind == "act" and e.dataset == o.dataset][-1].after


def _set(snapshot: Snapshot, collection: str, index: int, **changes: object) -> Snapshot:
    items = [dict(x) for x in snapshot[collection]]
    items[index] = {**items[index], **changes}
    return {**snapshot, collection: items}


def _derive(
    base: Run, name: str, polarity: Polarity, expected: Outcome, change: str, run: Run
) -> Control_:
    return Control_(
        name, base.template, polarity, Source.DERIVED, expected, replace(run, name=name), change
    )


def _evidence_controls(base: Run, prefix: str) -> list[Control_]:
    def role(r: Response) -> Response:
        return replace(r, role="auditor")

    def locator(r: Response) -> Response:
        return replace(r, locator="button:Another action")

    def alert(r: Response) -> Response:
        return replace(r, alerts=(*r.alerts, "Could not save"))

    return [
        _derive(
            base,
            f"{prefix}-no-responses",
            N,
            Out.EVIDENCE_MISSING,
            "target responses removed",
            _without_responses(base),
        ),
        _derive(
            base,
            f"{prefix}-no-seen",
            N,
            Out.EVIDENCE_MISSING,
            "observer resets removed",
            _without_seen(base),
        ),
        _derive(
            base,
            f"{prefix}-role-contradiction",
            N,
            Out.EVIDENCE_CONTRADICTORY,
            "final response role changed",
            _with_final_response(base, role),
        ),
        _derive(
            base,
            f"{prefix}-delivery-contradiction",
            N,
            Out.EVIDENCE_CONTRADICTORY,
            "final response locator changed",
            _with_final_response(base, locator),
        ),
        _derive(
            base,
            f"{prefix}-alert-with-effect",
            N,
            Out.EVIDENCE_CONTRADICTORY,
            "alert added to final response",
            _with_final_response(base, alert),
        ),
    ]


def _derived(runs: Mapping[str, Run]) -> list[Control_]:
    out: list[Control_] = []

    can = runs["h-can-pos-row-2"]
    b, a = _before(can), _after(can)
    out += [
        _derive(
            can, "h-can-missing", N, Out.EFFECT_MISSING, "after = before", _with_last_after(can, b)
        ),
        _derive(
            can,
            "h-can-wrong-status",
            N,
            Out.EFFECT_WRONG,
            "status closed",
            _with_last_after(can, _set(b, "reservations", 1, status="closed")),
        ),
        _derive(
            can,
            "h-can-wrong-record",
            N,
            Out.UNEXPECTED_WRITE,
            "position 1 cancelled instead",
            _with_last_after(can, _set(b, "reservations", 0, status="cancelled")),
        ),
        _derive(
            can,
            "h-can-extra-berth",
            N,
            Out.UNEXPECTED_WRITE,
            "berth changed",
            _with_last_after(can, _set(a, "berths", 0, length=99)),
        ),
        _derive(
            can,
            "h-can-malformed",
            N,
            Out.EVIDENCE_MISSING,
            "unknown field",
            _with_last_after(can, _set(a, "reservations", 1, note="x")),
        ),
        *_evidence_controls(can, "h-can"),
    ]

    reg = runs["h-reg-pos-default"]
    b, a = _before(reg), _after(reg)
    last = len(a["vessels"]) - 1
    out += [
        _derive(
            reg, "h-reg-missing", N, Out.EFFECT_MISSING, "after = before", _with_last_after(reg, b)
        ),
        _derive(
            reg,
            "h-reg-two-appended",
            N,
            Out.UNEXPECTED_WRITE,
            "two vessels",
            _with_last_after(reg, {**a, "vessels": [*a["vessels"], dict(a["vessels"][last])]}),
        ),
        _derive(
            reg,
            "h-reg-existing-changed",
            N,
            Out.UNEXPECTED_WRITE,
            "earlier vessel",
            _with_last_after(reg, _set(a, "vessels", 0, length=1)),
        ),
        _derive(
            reg,
            "h-reg-extra-berth",
            N,
            Out.UNEXPECTED_WRITE,
            "berth changed",
            _with_last_after(reg, _set(a, "berths", 0, length=99)),
        ),
        _derive(
            reg,
            "h-reg-malformed",
            N,
            Out.EVIDENCE_MISSING,
            "length as text",
            _with_last_after(reg, _set(a, "vessels", last, length="9")),
        ),
        _derive(
            reg,
            "h-reg-diagnostic-name",
            D,
            Out.EFFECT_CONFIRMED,
            "appended name differs",
            _with_last_after(reg, _set(a, "vessels", last, name="Other Tern")),
        ),
        _derive(
            reg,
            "h-reg-diagnostic-length",
            D,
            Out.EFFECT_CONFIRMED,
            "appended length differs",
            _with_last_after(reg, _set(a, "vessels", last, length=10)),
        ),
        _derive(
            reg,
            "h-reg-diagnostic-internal",
            D,
            Out.EFFECT_CONFIRMED,
            "internal default differs",
            _with_last_after(reg, _set(a, "vessels", last, _insurance_class="x")),
        ),
        *_evidence_controls(reg, "h-reg"),
    ]
    blank = runs["h-reg-blank-name"]
    out.append(
        _derive(
            blank,
            "h-reg-rejection-without-alert",
            N,
            Out.EVIDENCE_MISSING,
            "alert removed",
            _with_final_response(blank, lambda r: replace(r, alerts=())),
        )
    )

    add = runs["s-add-pos-default"]
    b, a = _before(add), _after(add)
    last = len(a["varieties"]) - 1
    out += [
        _derive(
            add, "s-add-missing", N, Out.EFFECT_MISSING, "after = before", _with_last_after(add, b)
        ),
        _derive(
            add,
            "s-add-wrong-stock",
            N,
            Out.EFFECT_WRONG,
            "stock differs",
            _with_last_after(add, _set(a, "varieties", last, stock=7)),
        ),
        _derive(
            add,
            "s-add-wrong-name",
            N,
            Out.EFFECT_WRONG,
            "name differs",
            _with_last_after(add, _set(a, "varieties", last, name="Other Pea")),
        ),
        _derive(
            add,
            "s-add-extra-loan",
            N,
            Out.UNEXPECTED_WRITE,
            "loan added",
            _with_last_after(
                add,
                {
                    **a,
                    "loans": [
                        *a["loans"],
                        {
                            "variety": 1,
                            "packets": 1,
                            "status": "requested",
                            "_priority": "internal-tier-b",
                        },
                    ],
                },
            ),
        ),
        _derive(
            add,
            "s-add-malformed",
            N,
            Out.EVIDENCE_MISSING,
            "stock as bool",
            _with_last_after(add, _set(a, "varieties", last, stock=True)),
        ),
        *_evidence_controls(add, "s-add"),
    ]
    blank = runs["s-add-blank-name"]
    out.append(
        _derive(
            blank,
            "s-add-rejection-without-alert",
            N,
            Out.EVIDENCE_MISSING,
            "alert removed",
            _with_final_response(blank, lambda r: replace(r, alerts=())),
        )
    )
    return out


# contract 2: record-chain integrity controls on every positive ---------------------


class Integrity(StrEnum):
    """One change to the recorder's record chain of an actual positive run."""

    BEFORE_EMPTY = "final-before-empty"
    BEFORE_APPLIED = "final-before-already-applied"
    ORDER_SWAPPED = "last-two-actions-swapped"
    FINAL_REPEATED = "final-action-repeated"
    WRITE_AFTER_FINAL = "write-after-final-action"


INTEGRITY_EXPECTED: Mapping[Integrity, Outcome] = {
    Integrity.BEFORE_EMPTY: Outcome.EVIDENCE_MISSING,
    Integrity.BEFORE_APPLIED: Outcome.EVIDENCE_CONTRADICTORY,
    Integrity.ORDER_SWAPPED: Outcome.EVIDENCE_CONTRADICTORY,
    Integrity.FINAL_REPEATED: Outcome.EVIDENCE_CONTRADICTORY,
    Integrity.WRITE_AFTER_FINAL: Outcome.UNEXPECTED_WRITE,
}


def _act_indices(items: tuple[Any, ...], dataset: str, act: Callable[[Any], bool]) -> list[int]:
    return [i for i, x in enumerate(items) if x.dataset == dataset and act(x)]


def _swap(items: tuple[Any, ...], first: int, second: int) -> tuple[Any, ...]:
    out = list(items)
    out[first], out[second] = out[second], out[first]
    return tuple(out)


def _insert(items: tuple[Any, ...], after: int, item: object) -> tuple[Any, ...]:
    return (*items[: after + 1], item, *items[after + 1 :])


def _side_write(template: Template, snapshot: Snapshot) -> Snapshot:
    if template is Template.S_ADD:
        return _set(snapshot, "varieties", 0, stock=snapshot["varieties"][0]["stock"] + 1)
    return _set(snapshot, "berths", 0, length=snapshot["berths"][0]["length"] + 1)


def _integrity(run: Run, kind: Integrity) -> Run:
    o = run.observed
    acts = _act_indices(o.events, o.dataset, lambda e: e.kind == "act")
    answers = _act_indices(o.responses, o.dataset, lambda r: r.stage is Stage.ACT)
    last, answer = acts[-1], answers[-1]
    final = o.events[last]
    events, responses = o.events, o.responses
    if kind is Integrity.BEFORE_EMPTY:
        events = tuple(replace(e, before={}) if i == last else e for i, e in enumerate(events))
    elif kind is Integrity.BEFORE_APPLIED:
        events = tuple(replace(e, before=e.after) if i == last else e for i, e in enumerate(events))
    elif kind is Integrity.ORDER_SWAPPED:
        events = _swap(events, acts[-2], last)
        responses = _swap(responses, answers[-2], answer)
    elif kind is Integrity.FINAL_REPEATED:
        events = _insert(events, last, replace(final, before=final.after))
        responses = _insert(responses, answer, o.responses[answer])
    else:
        side = replace(
            o.events[acts[0]], before=final.after, after=_side_write(run.template, final.after)
        )
        events = _insert(events, last, side)
        responses = _insert(responses, answer, o.responses[answers[0]])
    return replace(run, observed=replace(o, events=events, responses=responses))


def integrity_controls(controls: list[Control_]) -> list[Control_]:
    """Contract 2: every integrity change on every actual positive control."""
    return [
        Control_(
            f"{c.name}-{kind}",
            c.template,
            Polarity.NEGATIVE,
            Source.DERIVED,
            INTEGRITY_EXPECTED[kind],
            replace(_integrity(c.run, kind), name=f"{c.name}-{kind}"),
            str(kind),
            2,
        )
        for c in controls
        if c.polarity is Polarity.POSITIVE and c.source is Source.ACTUAL
        for kind in Integrity
    ]


def controls() -> list[Control_]:
    """Every control in a stable order: the 64 of contract 1, then those added in 2."""
    studies = Studies()
    runs = {spec.name: execute(studies, spec) for spec in SPECS}
    actual = [
        Control_(s.name, s.template, s.polarity, Source.ACTUAL, s.expected, runs[s.name])
        for s in SPECS
    ]
    original = [*actual, *_derived(runs)]
    return [*original, *integrity_controls(original)]
