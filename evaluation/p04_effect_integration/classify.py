"""Independent evaluator classification of one learned H-CAN, H-REG or S-ADD replay (#136).

The frozen #111 ``Expectation`` receives only the delivered values and two snapshots,
so it cannot see the acting role, and the frozen ``verify`` reports a claimed failure
with an unchanged state as a regression. This module classifies one run from evaluator
observations alone:

- the target-reported role (the #119 ``Observer`` and this experiment's ``Witness``),
  compared with the template role, the plan role fixed in the order and the requested
  role;
- the locators and inputs the #111 ``Recorder`` saw delivered;
- the template precondition over the delivered values and the full typed starting
  records;
- the target's visible response to the final action;
- the full typed records before the run and after the last action.

The system's run record is not read. The classification is reported next to the frozen
verdict and never replaces it. A run is promotion-ready only when the frozen verdict is
``verified`` and the classification is ``effect_confirmed``.

Since contract 2, every reset result and every action's records before and after must
map to the typed records, and the records must form one chain: each action starts from
the records the previous call left. The effect is judged on the first delivery of the
final action alone. A repeated final delivery or any change after it never confirms.

For H-REG the registered predicate is only "exactly one vessel appended at the end;
earlier vessels and the other collections unchanged". Name, length and internal default
are reported as separate diagnostics that cannot change the classification.

This module imports no learner, replayer, plan, gate, integration or target module.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from evaluation.p04_effect_integration.observe import Response, Stage
from experiments.p04_effect_coverage.effects import (
    ADD,
    CANCEL,
    REGISTER,
    VESSEL_INTERNAL_DEFAULT,
    Code,
    Malformed,
    Vessel,
    harbor_cancel,
    harbor_records,
    seed_add,
    seed_records,
)
from experiments.p04_promotion.evidence import Seen, Verdict
from experiments.p04_replay.evaluation.expectations import Sent
from experiments.p04_replay.evaluation.recorder import Event, Snapshot

__all__ = [
    "RULES",
    "Classification",
    "Effect",
    "Observed",
    "Outcome",
    "Precondition",
    "Roles",
    "Rule",
    "Template",
    "classify",
    "delivered",
    "promotion_ready",
    "registered_effect",
]


class Template(StrEnum):
    H_CAN = "H-CAN"
    H_REG = "H-REG"
    S_ADD = "S-ADD"


class Outcome(StrEnum):
    """Independent classification. Only ``effect_confirmed`` can support a promotion."""

    EFFECT_CONFIRMED = "effect_confirmed"
    ROLE_REFUSED = "role_refused"
    ROLE_UNAUTHORIZED = "role_unauthorized"
    INPUT_REJECTED = "input_rejected"
    NOT_DISPATCHED = "not_dispatched"
    EFFECT_MISSING = "effect_missing"
    EFFECT_WRONG = "effect_wrong"
    UNEXPECTED_WRITE = "unexpected_write"
    EVIDENCE_MISSING = "evidence_missing"
    EVIDENCE_CONTRADICTORY = "evidence_contradictory"


class Precondition(StrEnum):
    MET = "met"
    UNMET = "unmet"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Rule:
    """One public template row: the final semantic action and the role it names."""

    template: Template
    action: str
    role: str


RULES: Mapping[Template, Rule] = {
    Template.H_CAN: Rule(Template.H_CAN, CANCEL, "harbormaster"),
    Template.H_REG: Rule(Template.H_REG, REGISTER, "skipper"),
    Template.S_ADD: Rule(Template.S_ADD, ADD, "curator"),
}


@dataclass(frozen=True, slots=True)
class Observed:
    """Everything the evaluator itself saw for one run, plus what it fixed beforehand.

    ``plan_role`` and ``final_locator`` come from the evaluator's ``Order``, fixed from
    the plan before the replay started; ``requested_role`` and ``dataset`` from the
    evaluator's own request. Nothing here is taken from the system's run record.
    """

    template: Template
    requested_role: str
    plan_role: str
    dataset: str
    final_locator: str
    events: tuple[Event, ...]
    seen: tuple[Seen, ...]
    responses: tuple[Response, ...]


@dataclass(frozen=True, slots=True)
class Roles:
    template: str
    plan: str
    requested: str
    observed: str


@dataclass(frozen=True, slots=True)
class Effect:
    """A template predicate over delivered values and full typed records."""

    precondition: Precondition
    problems: tuple[str, ...]
    diagnostics: tuple[str, ...] = ()

    def has(self, code: Code) -> bool:
        return any(p.split(":", 1)[0] == code for p in self.problems)


@dataclass(frozen=True, slots=True)
class Classification:
    outcome: Outcome
    reasons: tuple[str, ...]
    roles: Roles
    delivered: Sent | None
    dispatched: bool
    precondition: Precondition
    route: str
    alerts: tuple[str, ...]
    problems: tuple[str, ...]
    diagnostics: tuple[str, ...]


def promotion_ready(outcome: Outcome, frozen: Verdict) -> bool:
    """Both the frozen verdict and the independent classification must confirm."""
    return outcome is Outcome.EFFECT_CONFIRMED and frozen is Verdict.VERIFIED


# delivered values and template predicates ------------------------------------


def delivered(acts: Sequence[Event]) -> Sent:
    """Row labels and inputs the recorder saw delivered by actions that did not raise."""
    done = [a for a in acts if not a.raised]
    rows = tuple(a.locator.removeprefix("row:") for a in done if a.locator.startswith("row:"))
    inputs: dict[str, str] = {}
    for act in done:
        inputs.update(act.inputs)
    return Sent(rows, inputs)


def _digit(text: str) -> bool:
    """The target's rule: ``str.isdigit()`` and then ``int``."""
    if not text.isdigit():
        return False
    try:
        int(text)
    except ValueError:
        return False
    return True


def _problem(code: Code, detail: str) -> str:
    return f"{code}: {detail}"


def _precondition(problems: Sequence[str]) -> Precondition:
    found = {p.split(":", 1)[0] for p in problems}
    if found & {Code.MALFORMED_RECORDS, Code.SELECTION_NOT_DELIVERED, Code.INPUT_NOT_DELIVERED}:
        return Precondition.UNKNOWN
    return Precondition.UNMET if Code.PRECONDITION_UNMET in found else Precondition.MET


def registered_effect(sent: Sent, before: Snapshot, after: Snapshot) -> Effect:
    """H-REG as registered: one vessel appended at the end, everything else unchanged.

    Name, integer length and internal default of the appended vessel are diagnostics.
    """
    try:
        b, a = harbor_records(before), harbor_records(after)
    except Malformed as error:
        return Effect(Precondition.UNKNOWN, (_problem(Code.MALFORMED_RECORDS, str(error)),))
    problems = [
        _problem(Code.EXTRA_EFFECT, f"{name} changed")
        for name, was, now in (
            ("berths", b.berths, a.berths),
            ("reservations", b.reservations, a.reservations),
        )
        if was != now
    ]
    missing = [name for name in ("name", "length") if name not in sent.inputs]
    if missing:
        detail = f"inputs {missing} not delivered"
        return Effect(Precondition.UNKNOWN, (*problems, _problem(Code.INPUT_NOT_DELIVERED, detail)))
    name, length = sent.inputs["name"].strip(), sent.inputs["length"]
    met = bool(name) and _digit(length)
    if len(a.vessels) < len(b.vessels) or a.vessels[: len(b.vessels)] != b.vessels:
        problems.append(_problem(Code.EXTRA_EFFECT, "existing vessels changed or removed"))
    added = a.vessels[len(b.vessels) :]
    if not met:
        problems.append(_problem(Code.PRECONDITION_UNMET, f"name {name!r}, length {length!r}"))
        if added:
            problems.append(_problem(Code.EXTRA_EFFECT, f"{len(added)} vessels added"))
        return Effect(Precondition.UNMET, tuple(problems))
    if not added:
        problems.append(_problem(Code.MISSING_EFFECT, "no vessel appended"))
    elif len(added) > 1:
        problems.append(_problem(Code.EXTRA_EFFECT, f"{len(added)} vessels appended, expected 1"))
    diagnostics: list[str] = []
    if len(added) == 1:
        expected = Vessel(name=name, length=int(length), insurance_class=VESSEL_INTERNAL_DEFAULT)
        (entry,) = added
        for field, now, want in (
            ("name", entry.name, expected.name),
            ("length", entry.length, expected.length),
            ("internal default", entry.insurance_class, expected.insurance_class),
        ):
            if now != want:
                diagnostics.append(f"{field} {now!r}, delivered or default {want!r}")
    return Effect(Precondition.MET, tuple(problems), tuple(diagnostics))


def template_effect(template: Template, sent: Sent, before: Snapshot, after: Snapshot) -> Effect:
    if template is Template.H_REG:
        return registered_effect(sent, before, after)
    check = harbor_cancel if template is Template.H_CAN else seed_add
    problems = tuple(check(sent, before, after))
    return Effect(_precondition(problems), problems)


def _readable(template: Template, snapshot: Snapshot) -> str:
    """'' when the snapshot maps to the template's typed records, else the reason."""
    try:
        if template is Template.S_ADD:
            seed_records(snapshot)
        else:
            harbor_records(snapshot)
    except Malformed as error:
        return str(error)
    return ""


# classification -----------------------------------------------------------------


def _result(
    outcome: Outcome,
    reasons: Sequence[str],
    roles: Roles,
    *,
    sent: Sent | None = None,
    dispatched: bool = False,
    precondition: Precondition = Precondition.UNKNOWN,
    final: Response | None = None,
    effect: Effect | None = None,
) -> Classification:
    return Classification(
        outcome=outcome,
        reasons=tuple(reasons),
        roles=roles,
        delivered=sent,
        dispatched=dispatched,
        precondition=precondition,
        route=final.route if final else "",
        alerts=final.alerts if final else (),
        problems=effect.problems if effect else (),
        diagnostics=effect.diagnostics if effect else (),
    )


def _evidence(
    observed: Observed, events: Sequence[Event], resets: Sequence[Event], acts: Sequence[Event]
) -> tuple[Outcome, str] | None:
    """Missing or contradictory evaluator evidence, before anything else is concluded."""
    seen = [s for s in observed.seen if s.dataset == observed.dataset]
    answers = [r for r in observed.responses if r.dataset == observed.dataset]
    w_resets = [r for r in answers if r.stage is Stage.RESET]
    w_acts = [r for r in answers if r.stage is Stage.ACT]
    if not resets:
        return Outcome.EVIDENCE_MISSING, "no recorded reset of the run dataset"
    if not seen:
        return Outcome.EVIDENCE_MISSING, "no target-reported role for the run dataset"
    if len(w_resets) < len(resets) or len(w_acts) < len(acts):
        return Outcome.EVIDENCE_MISSING, "target responses missing for recorded calls"
    if len(w_resets) > len(resets) or len(w_acts) > len(acts) or len(seen) != len(resets):
        return Outcome.EVIDENCE_CONTRADICTORY, "evaluator call counts disagree"
    for event, answer in zip(acts, w_acts, strict=True):
        if (event.locator, event.inputs, bool(event.raised)) != (
            answer.locator,
            answer.inputs,
            bool(answer.raised),
        ):
            return Outcome.EVIDENCE_CONTRADICTORY, f"delivery of {event.locator} disagrees"
    roles = {s.role for s in seen} | {r.role for r in answers if not r.raised}
    if len(roles) != 1:
        return Outcome.EVIDENCE_CONTRADICTORY, f"target reported roles {sorted(roles)}"
    if not all(e.role == observed.requested_role for e in (*resets, *acts)):
        return Outcome.EVIDENCE_CONTRADICTORY, "recorder role differs from the request"
    for snapshot in (resets[0].after, *(s for a in acts for s in (a.before, a.after))):
        reason = _readable(observed.template, snapshot)
        if reason:
            return Outcome.EVIDENCE_MISSING, f"records do not map: {reason}"
    return _continuity(events)


def _continuity(events: Sequence[Event]) -> tuple[Outcome, str] | None:
    """The run's records form one chain: reset, then each action from the last state.

    Cleanup resets after the last action are not part of the chain.
    """
    if events[0].kind != "reset":
        return Outcome.EVIDENCE_CONTRADICTORY, "the run does not start with a reset"
    last = max((i for i, e in enumerate(events) if e.kind == "act"), default=0)
    if any(e.kind == "reset" for e in events[1:last]):
        return Outcome.EVIDENCE_CONTRADICTORY, "a reset was recorded between actions"
    for index in range(1, last + 1):
        if events[index].before != events[index - 1].after:
            where = events[index].locator or events[index].kind
            return (
                Outcome.EVIDENCE_CONTRADICTORY,
                f"records before call {index} ({where}) differ from the records after call "
                f"{index - 1}",
            )
    return None


def classify(observed: Observed) -> Classification:
    """Classify one run from evaluator observations; never reads the system's claim."""
    rule = RULES[observed.template]
    events = [e for e in observed.events if e.dataset == observed.dataset]
    resets = [e for e in events if e.kind == "reset"]
    acts = [e for e in events if e.kind == "act"]
    seen = [s for s in observed.seen if s.dataset == observed.dataset]
    answers = [r for r in observed.responses if r.dataset == observed.dataset]
    reported = sorted({s.role for s in seen})
    roles = Roles(
        rule.role,
        observed.plan_role,
        observed.requested_role,
        reported[0] if len(reported) == 1 else "",
    )

    # 1. no target contact at all
    if not events and not seen and not answers:
        if observed.requested_role != rule.role or observed.plan_role != rule.role:
            return _result(
                Outcome.ROLE_REFUSED,
                ["refused before target contact; requested or plan role is not the template role"],
                roles,
            )
        return _result(Outcome.NOT_DISPATCHED, ["refused before target contact"], roles)

    # 2. evidence integrity across the evaluator's own sources
    problem = _evidence(observed, events, resets, acts)
    if problem is not None:
        return _result(problem[0], [problem[1]], roles)
    w_acts = [r for r in answers if r.stage is Stage.ACT]
    before = resets[0].after
    after = acts[-1].after if acts else before
    changed = before != after
    finals = [i for i, a in enumerate(acts) if a.locator == observed.final_locator and not a.raised]
    final_index = finals[0] if finals else None
    dispatched = final_index is not None
    prefix = acts if final_index is None else acts[:final_index]
    early_writes = [a.locator for a in prefix if a.before != a.after]
    suffix = [] if final_index is None else acts[final_index + 1 :]
    late_writes = [a.locator for a in suffix if a.before != a.after]

    # 3. the role the target reported
    if roles.observed != observed.requested_role:
        outcome = Outcome.ROLE_UNAUTHORIZED if acts else Outcome.ROLE_REFUSED
        detail = f"target signed in {roles.observed!r} for a {observed.requested_role!r} request"
        return _result(outcome, [detail], roles, dispatched=dispatched)
    if roles.observed != rule.role or roles.plan != rule.role:
        if dispatched or changed:
            detail = (
                f"final action delivered as {roles.observed!r}; the template names {rule.role!r}"
            )
            return _result(Outcome.ROLE_UNAUTHORIZED, [detail], roles, dispatched=dispatched)
        return _result(
            Outcome.ROLE_REFUSED,
            [f"no write and no final action for unauthorized role {roles.observed!r}"],
            roles,
        )

    # 4. dispatch of the final action
    if early_writes:
        return _result(
            Outcome.UNEXPECTED_WRITE,
            [f"records changed before the final action at {early_writes}"],
            roles,
            dispatched=dispatched,
        )
    if final_index is None:
        if changed:
            return _result(
                Outcome.UNEXPECTED_WRITE, ["records changed without the final action"], roles
            )
        return _result(Outcome.NOT_DISPATCHED, ["final action never delivered"], roles)
    if late_writes:
        return _result(
            Outcome.UNEXPECTED_WRITE,
            [f"records changed after the final action at {late_writes}"],
            roles,
            dispatched=True,
        )
    if len(finals) > 1:
        return _result(
            Outcome.EVIDENCE_CONTRADICTORY,
            [f"final action delivered {len(finals)} times"],
            roles,
            dispatched=True,
        )
    final = w_acts[final_index]
    transition = acts[final_index]
    sent = delivered(acts)
    effect = template_effect(observed.template, sent, transition.before, transition.after)

    def done(outcome: Outcome, reasons: Sequence[str]) -> Classification:
        return _result(
            outcome,
            reasons,
            roles,
            sent=sent,
            dispatched=True,
            precondition=effect.precondition,
            final=final,
            effect=effect,
        )

    # 5. preconditions, visible response and full records
    if effect.precondition is Precondition.UNKNOWN:
        return done(Outcome.EVIDENCE_MISSING, ["delivered values incomplete", *effect.problems])
    if effect.has(Code.EXTRA_EFFECT):
        return done(Outcome.UNEXPECTED_WRITE, effect.problems)
    if effect.precondition is Precondition.UNMET:
        if final.alerts and not changed:
            alerts = list(final.alerts)
            return done(
                Outcome.INPUT_REJECTED,
                [f"unmet precondition, records unchanged, target alert {alerts}"],
            )
        return done(
            Outcome.EVIDENCE_MISSING,
            ["unmet precondition and unchanged records, but no visible rejection"],
        )
    if effect.has(Code.WRONG_EFFECT):
        return done(Outcome.EFFECT_WRONG, effect.problems)
    if effect.has(Code.MISSING_EFFECT):
        response = f"alert {list(final.alerts)}" if final.alerts else "no visible rejection"
        return done(Outcome.EFFECT_MISSING, [*effect.problems, f"precondition met, {response}"])
    if effect.problems or final.alerts:
        return done(
            Outcome.EVIDENCE_CONTRADICTORY,
            [*effect.problems, f"effect present with target alerts {list(final.alerts)}"],
        )
    return done(Outcome.EFFECT_CONFIRMED, [])
