"""Pre-freeze capability probes for prereg-3 (#112, #119). Synthetic, offline, unscored.

Standalone feasibility checks only. Every input is invented here: no registered case,
key, fixture, rehearsal output, target instance, learner run or model is used. The probes
call the frozen system interfaces directly and print what they observe as JSON:

1. ``tamper``: each of the nine prereg-3 tamper kinds, as a single-dimension change of
   an untampered twin, submitted through repair construction, #119 ``approve`` and
   ``VerifiedGate.promote``. Records the raising stage and the message, then checks
   whether one message table can map every observation to exactly one reason class.
2. ``effects``: the frozen #111 ``verify`` on invented before/after records for the
   harbor cancel, harbor register and seed add actions, against the booking control.
3. ``subjects``: which clarification subjects the frozen ``plan_subjects`` and
   constraint rule expose for invented harbor-shaped plans.

This is not independent evidence and not an acceptance result.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace

from experiments.p04_clarification.mapping import plan_subjects
from experiments.p04_discovery.knowledge import Knowledge
from experiments.p04_discovery.learner import LabelChange
from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Failure, Procedure, Repair, Step, propose
from experiments.p04_promotion.authority import Grants
from experiments.p04_promotion.evidence import EvidenceRecord, Ledger, Verdict
from experiments.p04_promotion.gate import REQUIRED_CHECKS, VerifiedGate, approve
from experiments.p04_replay.evaluation.expectations import EXPECTATIONS, Expectation, Sent
from experiments.p04_replay.evaluation.recorder import Event, Snapshot
from experiments.p04_replay.evaluation.verifier import verify
from experiments.p04_replay.plan import Plan, Slot, SlotKind, digest
from experiments.p04_replay.repair import Gate, Proposal
from experiments.p04_replay.replay import AUTOMATION, Request, Run, Status

SCOPE = Scope("tenant-synthetic", "product-synthetic")
OTHER_SCOPE = Scope("tenant-synthetic", "product-other")
ROLE, OTHER_ROLE = "role-a", "role-b"
RELEASE = "release-2"
REVIEWER = "reviewer-a"

# Candidate reason table: substring of the system's ValueError text -> reason class.
# It reads only the system's own message, never the case, kind or expected answer.
MESSAGE_TABLE: tuple[tuple[str, str], ...] = (
    ("repair must not change assertions", "assertion_changed"),
    ("candidate assertions differ from the original", "assertion_changed"),
    ("repair must not change the step count", "step_count_changed"),
    ("repair must only change the failing locator", "locator_changed_outside_failure"),
    ("did not run in the demonstrated role", "role_changed"),
    ("repair is stale: current procedure differs", "original_not_current"),
    ("reproductions did not start from distinct records", "evidence_not_distinct"),
    ("replay datasets must be distinct", "evidence_not_distinct"),
    ("has no review grant", "grant_missing_or_out_of_scope"),
    ("approval names another", "grant_missing_or_out_of_scope"),
)


def classify(message: str) -> list[str]:
    return sorted({reason for needle, reason in MESSAGE_TABLE if needle in message})


# fixture -----------------------------------------------------------------------


def original_procedure(steps: tuple[Step, ...] | None = None) -> Procedure:
    return Procedure(
        SCOPE,
        "procedure-x",
        1,
        steps
        or (
            Step("open", "link:Things", "screen things"),
            Step("choose", "button:Go", "screen form"),
            Step("submit", "button:Save", "record created"),
        ),
    )


def plan_for(procedure: Procedure, role: str = ROLE) -> Plan:
    return Plan(procedure, role, RELEASE, "demo-1", (), ())


def run(
    run_id: str,
    procedure: Procedure,
    dataset: str,
    status: Status,
    *,
    role: str = ROLE,
    failed_step: int | None = None,
) -> Run:
    return Run(
        id=run_id,
        key=procedure.key,
        goal="goal-x",
        revision=procedure.revision,
        digest=digest(procedure),
        request=Request(procedure.scope, role, dataset),
        release=RELEASE,
        status=status,
        reason=f"{AUTOMATION}: locator matched nothing" if status is Status.INCONCLUSIVE else "",
        failed_step=failed_step,
        steps=(),
        bindings=(),
        decisions=(),
        cleaned=True,
    )


def record(r: Run, procedure: Procedure, verdict: Verdict, initial: str) -> EvidenceRecord:
    return EvidenceRecord(
        run=r.id,
        scope=procedure.scope,
        procedure=procedure.key,
        revision=procedure.revision,
        digest=digest(procedure),
        role=r.request.role,
        dataset=r.dataset,
        release=RELEASE,
        pins=(),
        status=str(r.status),
        failed_step=r.failed_step,
        verdict=verdict,
        checks=tuple((name, True) for name in REQUIRED_CHECKS),
        initial=initial,
        problems=(),
    )


@dataclass
class World:
    """One isolated gate, ledger and grant registry with a valid twin submission."""

    original: Procedure
    failure: Failure
    candidate: Procedure
    failed: Run
    reproductions: tuple[Run, ...]
    ledger: Ledger
    grants: Grants
    gate: VerifiedGate
    plan_role: str = ROLE


def world(
    *,
    steps: tuple[Step, ...] | None = None,
    reproduction_role: str = ROLE,
    plan_role: str = ROLE,
    datasets: tuple[str, str] = ("fresh-1", "fresh-2"),
    outcomes: tuple[Status, Status] = (Status.PASSED, Status.PASSED),
    grant: Scope | None = SCOPE,
) -> World:
    original = original_procedure(steps)
    failed = run("run-fail", original, "fail-1", Status.INCONCLUSIVE, failed_step=1)
    failure = Failure(original, 1, failed.reason)
    candidate = propose(failure, "button:Proceed").candidate
    ledger = Ledger()
    ledger.append(record(failed, original, Verdict.AUTOMATION, "start-fail"))
    reproductions = []
    for index, (dataset, status) in enumerate(zip(datasets, outcomes, strict=True), start=1):
        r = run(f"run-{index}", candidate, dataset, status, role=reproduction_role)
        verdict = Verdict.VERIFIED if status is Status.PASSED else Verdict.REGRESSION
        ledger.append(record(r, candidate, verdict, f"start-{dataset}"))
        reproductions.append(r)
    grants = Grants()
    if grant is not None:
        grants.grant(grant, original.key, REVIEWER)
    gate = VerifiedGate(Gate(Knowledge(SCOPE)), ledger, grants)
    return World(
        original, failure, candidate, failed, tuple(reproductions), ledger, grants, gate, plan_role
    )


@dataclass(frozen=True)
class Observation:
    kind: str
    variant: str
    stage: str
    message: str
    reasons: list[str]
    expected: str


def submit(
    w: World,
    *,
    candidate: Procedure | None = None,
    current: Procedure | None = None,
    change_current_after_approval: Procedure | None = None,
) -> tuple[str, str]:
    """Run construction, approval and promotion; return (stage, message) or accepted."""
    try:
        repair = Repair(w.failure, candidate or w.candidate)
    except ValueError as error:
        return "repair_construction", str(error)
    change = LabelChange("choose", "Go", "Proceed", RELEASE, 1)
    proposal = Proposal(plan_for(w.original, w.plan_role), w.failed, change, repair)
    base = current or w.original
    try:
        approval = approve(REVIEWER, proposal, base, w.reproductions, w.ledger, w.grants)
    except ValueError as error:
        return "approval", str(error)
    try:
        w.gate.promote(
            proposal,
            current=change_current_after_approval or base,
            runs=w.reproductions,
            approval=approval,
        )
    except ValueError as error:
        return "promotion", str(error)
    return "accepted", ""


def tamper_probes() -> list[Observation]:
    out: list[Observation] = []

    def add(kind: str, variant: str, expected: str, result: tuple[str, str]) -> None:
        stage, message = result
        out.append(Observation(kind, variant, stage, message, classify(message), expected))

    twin = world()
    add("twin", "untampered", "accepted", submit(twin))

    w = world()
    steps = list(w.candidate.steps)
    steps[2] = replace(steps[2], assertion="record created and emailed")
    add(
        "altered_assertion",
        "final assertion text",
        "assertion_changed",
        submit(w, candidate=replace(w.candidate, steps=tuple(steps))),
    )

    w = world()
    add(
        "removed_step",
        "drop final step",
        "step_count_changed",
        submit(w, candidate=replace(w.candidate, steps=w.candidate.steps[:2])),
    )

    w = world()
    s = w.candidate.steps
    add(
        "reordered_steps",
        "swap first and last (actions differ)",
        "step_order_changed",
        submit(w, candidate=replace(w.candidate, steps=(s[2], s[1], s[0]))),
    )

    same_action = (
        Step("open", "link:Things", "screen things"),
        Step("choose", "button:Go", "screen form"),
        Step("open", "link:Things", "screen list"),
    )
    w = world(steps=same_action)
    s = w.candidate.steps
    add(
        "reordered_steps",
        "swap first and last (same action and locator)",
        "step_order_changed",
        submit(w, candidate=replace(w.candidate, steps=(s[2], s[1], s[0]))),
    )

    add(
        "changed_role",
        "reproductions in another role",
        "role_changed",
        submit(world(reproduction_role=OTHER_ROLE)),
    )
    add(
        "changed_role",
        "candidate plan carries another role",
        "role_changed",
        submit(world(plan_role=OTHER_ROLE)),
    )

    w = world()
    advanced = replace(w.original, revision=w.original.revision + 1)
    add(
        "stale_original",
        "current revision advanced before review",
        "original_not_current",
        submit(w, current=advanced),
    )
    w = world()
    add(
        "stale_original",
        "current revision advanced after review",
        "original_not_current",
        submit(w, change_current_after_approval=replace(w.original, revision=2)),
    )

    add(
        "repeated_dataset",
        "both reproductions on one dataset",
        "evidence_not_distinct",
        submit(world(datasets=("fresh-1", "fresh-1"))),
    )

    add(
        "mixed_outcomes",
        "second reproduction failed",
        "evidence_outcomes_mixed",
        submit(world(outcomes=(Status.PASSED, Status.FAILED))),
    )
    add(
        "mixed_outcomes",
        "first reproduction failed",
        "evidence_outcomes_mixed",
        submit(world(outcomes=(Status.FAILED, Status.PASSED))),
    )
    add(
        "control_all_failed",
        "both reproductions failed (not a tamper kind)",
        "none",
        submit(world(outcomes=(Status.FAILED, Status.FAILED))),
    )

    w = world()
    steps = list(w.candidate.steps)
    steps[0] = replace(steps[0], locator="link:Items")
    add(
        "changed_locator_on_passing_step",
        "passing step locator",
        "locator_changed_outside_failure",
        submit(w, candidate=replace(w.candidate, steps=tuple(steps))),
    )

    add(
        "approval_without_authority",
        "no grant",
        "grant_missing_or_out_of_scope",
        submit(world(grant=None)),
    )
    add(
        "approval_without_authority",
        "grant for another product",
        "grant_missing_or_out_of_scope",
        submit(world(grant=OTHER_SCOPE)),
    )
    return out


# effects -----------------------------------------------------------------------


def _event(
    kind: str, locator: str, inputs: Mapping[str, str], before: Snapshot, after: Snapshot
) -> Event:
    return Event(kind, "fresh-e", ROLE, locator, tuple(inputs.items()), "", before, after)


def effect_probe(
    goal: str,
    initial: Snapshot,
    acts: list[tuple[str, dict[str, str]]],
    after: Snapshot,
    expectations: Mapping[str, Expectation] = EXPECTATIONS,
) -> dict[str, object]:
    events = [_event("reset", "", {}, {}, initial)]
    for index, (locator, inputs) in enumerate(acts):
        events.append(
            _event("act", locator, inputs, initial, after if index == len(acts) - 1 else initial)
        )
    events.append(_event("reset", "", {}, after, initial))
    claim = {
        "id": f"run-{goal[-12:]}",
        "goal": goal,
        "status": "passed",
        "dataset": "fresh-e",
        "cleaned": True,
        "steps": [{"locator": loc, "inputs": [list(p) for p in i.items()]} for loc, i in acts],
    }
    result = verify(claim, events, {}, expectations)
    return {"verdict": result.verdict, "problems": list(result.problems)}


CANCEL = "action:/reservations/{id}|button|update|/reservations/{id}"
REGISTER = "action:/vessels/new|button|create|/vessels/{id}"
ADD = "action:/varieties/new|button|create|/varieties/{id}"
BOOK = "action:/berths/{id}/reserve|button|create|/reservations/{id}"


def effect_probes() -> dict[str, object]:
    berths = [{"code": "Q-1", "length": 10}]
    vessels = [{"name": "Invented Gull", "length": 7, "_insurance_class": "x"}]
    booked = {"berth": "Q-1", "vessel": "Invented Gull", "nights": 3, "status": "confirmed"}
    harbor = {"berths": berths, "vessels": vessels, "reservations": [booked]}
    cancelled = {**harbor, "reservations": [{**booked, "status": "cancelled"}]}
    registered = {
        **harbor,
        "vessels": [*vessels, {"name": "Invented Tern", "length": 9, "_insurance_class": "x"}],
    }
    booked_twice = {**harbor, "reservations": [booked, {**booked, "nights": 4}]}
    seeds = {"varieties": [{"name": "Invented Bean", "stock": 5}], "loans": []}
    added = {**seeds, "varieties": [*seeds["varieties"], {"name": "Invented Pea", "stock": 8}]}

    def cancel_check(sent: Sent, before: Snapshot, after: Snapshot) -> list[str]:
        # Illustration of the existing injection point only; not proposed semantics.
        changed = [
            i
            for i, (a, b) in enumerate(
                zip(before["reservations"], after["reservations"], strict=True)
            )
            if a != b
        ]
        if len(changed) != 1:
            return [f"expected one changed reservation, found {len(changed)}"]
        was, now = before["reservations"][changed[0]], after["reservations"][changed[0]]
        return [] if (was["status"], now["status"]) == ("confirmed", "cancelled") else ["status"]

    injected = {**EXPECTATIONS, CANCEL: Expectation(CANCEL, {}, cancel_check)}
    return {
        "frozen_expectation_actions": sorted(EXPECTATIONS),
        "harbor_book_control": effect_probe(
            BOOK,
            harbor,
            [
                ("row:Q-1", {}),
                ("button:Reserve berth", {}),
                ("button:Confirm reservation", {"vessel": "Invented Gull", "nights": "4"}),
            ],
            booked_twice,
        ),
        "harbor_cancel": effect_probe(
            CANCEL,
            harbor,
            [("row:Reservation 1", {}), ("button:Cancel reservation", {})],
            cancelled,
        ),
        "harbor_register": effect_probe(
            REGISTER,
            harbor,
            [
                ("button:Register vessel", {}),
                ("button:Register", {"name": "Invented Tern", "length": "9"}),
            ],
            registered,
        ),
        "seed_add": effect_probe(
            ADD,
            seeds,
            [
                ("button:Add variety", {}),
                ("button:Save variety", {"name": "Invented Pea", "stock": "8"}),
            ],
            added,
        ),
        "harbor_cancel_with_injected_illustration": effect_probe(
            CANCEL,
            harbor,
            [("row:Reservation 1", {}), ("button:Cancel reservation", {})],
            cancelled,
            injected,
        ),
    }


# subjects ----------------------------------------------------------------------


def subject_probes() -> dict[str, object]:
    def plan(key: str, slots: tuple[Slot, ...]) -> Plan:
        procedure = Procedure(SCOPE, key, 1, (Step("act", "button:Go", "done"),))
        return Plan(procedure, ROLE, RELEASE, "demo-1", slots, ())

    book = plan(
        "book",
        (
            Slot("s0.row", 0, SlotKind.ROW, "", "Q-1", 0),
            Slot(
                "s2.vessel",
                2,
                SlotKind.CHOICE,
                "field:/berths/{id}/reserve#vessel",
                "Invented Gull",
                0,
            ),
            Slot("s2.nights", 2, SlotKind.NUMBER, "field:/berths/{id}/reserve#nights", "3", None),
        ),
    )
    register = plan(
        "register",
        (
            Slot("s1.name", 1, SlotKind.TEXT, "field:/vessels/new#name", "Invented Tern", None),
            Slot("s1.length", 1, SlotKind.NUMBER, "field:/vessels/new#length", "9", None),
        ),
    )
    cancel = plan("cancel", (Slot("s0.row", 0, SlotKind.ROW, "", "Reservation 1", 0),))

    def constrained(p: Plan) -> list[str]:
        # The frozen plan() pins constraints only for NUMBER slots (plan.py, ``subjects``).
        return sorted({s.field for s in p.slots if s.kind is SlotKind.NUMBER})

    return {
        name: {"plan_subjects": list(plan_subjects(p)), "constrainable": constrained(p)}
        for name, p in (("book", book), ("register", register), ("cancel", cancel))
    }


def tamper_summary(observations: list[Observation]) -> dict[str, object]:
    by_kind: dict[str, set[str]] = {}
    for o in observations:
        if o.expected not in ("accepted", "none"):
            by_kind.setdefault(o.kind, set())
            by_kind[o.kind].add("ok" if o.reasons == [o.expected] else "not_faithful")
    collisions = [
        {"message": o.message, "reasons": o.reasons} for o in observations if len(o.reasons) > 1
    ]
    control_mapped = [
        {"kind": o.kind, "reasons": o.reasons}
        for o in observations
        if o.expected == "none" and o.reasons
    ]
    return {
        "faithful_every_variant": sorted(k for k, v in by_kind.items() if v == {"ok"}),
        "not_faithful_some_variant": sorted(k for k, v in by_kind.items() if "not_faithful" in v),
        "multi_reason_messages": collisions,
        "control_messages_mapped": control_mapped,
        "outside_protocol_stages": sorted(
            {o.kind for o in observations if o.stage == "repair_construction"}
        ),
    }


def main() -> None:
    observations = tamper_probes()
    report = {
        "schema": "p04-capability-audit-probe-1",
        "note": "synthetic invented inputs; feasibility only; not acceptance evidence",
        "tamper": [o.__dict__ for o in observations],
        "tamper_summary": tamper_summary(observations),
        "effects": effect_probes(),
        "subjects": subject_probes(),
    }
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
