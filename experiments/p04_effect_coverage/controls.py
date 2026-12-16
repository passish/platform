"""Positive and negative controls for the H-CAN, H-REG and S-ADD effect checks.

Controls come from actual target runs. An evaluator-owned harness drives the real
synthetic targets through the frozen #111 ``Recorder`` and the #119 ``Observer``, with
scripted visible actions: no learner, replayer, plan or system decision is involved. H-CAN
needs confirmed reservations in its starting state, which fresh harbor datasets lack, so
it uses the public #121 ``Provisioned`` wrapper with a provision built from the fresh
dataset's own berths and vessels. The acted-on reservation is at position 2.

Negative controls are either actual runs (an unmet precondition, or a target whose
cancellation does not take effect) or derived from an actual positive run by changing
only the final oracle snapshot of its last action: a missing, wrong or extra effect, or a
malformed record. Each negative declares the exact set of problem codes it must produce.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from experiments.p04_discovery.port import Application, Control, Locator
from experiments.p04_discovery.targets.harbor import Harbor, _Reservation
from experiments.p04_discovery.targets.seed_library import SeedLibrary
from experiments.p04_effect_coverage.effects import ADD, CANCEL, REGISTER, Code
from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Procedure, Step
from experiments.p04_promotion.evidence import Observer, Order
from experiments.p04_replay.evaluation.recorder import Event, Recorder, Snapshot, records
from experiments.p04_replay.plan import digest
from experiments.p04_resilient_replay.evaluation.fixtures import Provisioned

__all__ = ["ActualRun", "EffectControl", "controls", "drive"]

SCOPE = Scope("tenant-effects", "product-effects")

Action = tuple[Locator, Mapping[str, str]]


def _link(label: str) -> Locator:
    return Locator(Control.LINK, label)


def _row(label: str) -> Locator:
    return Locator(Control.ROW, label)


def _button(label: str) -> Locator:
    return Locator(Control.BUTTON, label)


def two_reservations(target: Application) -> None:
    """Seed two confirmed reservations from the fresh dataset's own records (white-box)."""
    state = vars(target)["_state"]
    if len(state.berths) < 2 or len(state.vessels) < 2:
        raise ValueError("the fresh dataset needs two berths and two vessels")
    state.reservations.append(_Reservation(state.berths[0].code, state.vessels[0].name, 3))
    state.reservations.append(_Reservation(state.berths[1].code, state.vessels[1].name, 4))


@dataclass(frozen=True, slots=True)
class Drive:
    name: str
    template: str
    goal: str
    dataset: str
    role: str
    target: Callable[[], Application]
    provision: Callable[[Application], None] | None
    actions: tuple[Action, ...]


@dataclass(frozen=True, slots=True)
class ActualRun:
    """What the evaluator observed for one scripted run on an actual target."""

    name: str
    template: str
    claim: Mapping[str, object]
    events: tuple[Event, ...]
    references: Mapping[str, Snapshot]
    order: Order
    seen: tuple[Any, ...]

    @property
    def before(self) -> Snapshot:
        return next(e for e in self.events if e.kind == "reset").after

    @property
    def after(self) -> Snapshot:
        return [e for e in self.events if e.kind == "act"][-1].after

    def with_after(self, name: str, after: Snapshot) -> ActualRun:
        """The same run with only the last action's resulting snapshot replaced."""
        last = max(i for i, e in enumerate(self.events) if e.kind == "act")
        events = tuple(
            replace(e, after=after) if i == last else e for i, e in enumerate(self.events)
        )
        claim = {**self.claim, "id": name}
        return replace(self, name=name, claim=claim, events=events)


def drive(spec: Drive) -> ActualRun:
    """Run the scripted actions on a fresh target, then reset again as cleanup."""
    target = spec.target()
    app: Application = Provisioned(target, spec.provision) if spec.provision else target
    observer = Observer(app)
    recorder = Recorder(observer, lambda: records(target))
    references = recorder.references()
    mark, seen_mark = recorder.mark(), observer.mark()
    observation = recorder.reset(dataset=spec.dataset, role=spec.role)
    for locator, inputs in spec.actions:
        recorder.act(locator, inputs)
    recorder.reset(dataset=spec.dataset, role=spec.role)
    steps = tuple(
        Step(f"step-{i}", str(locator), f"after step {i}")
        for i, (locator, _) in enumerate(spec.actions)
    )
    procedure = Procedure(SCOPE, f"effects-{spec.template}", 1, steps)
    claim: dict[str, object] = {
        "id": spec.name,
        "procedure": procedure.key,
        "goal": spec.goal,
        "revision": 1,
        "digest": digest(procedure),
        "role": spec.role,
        "dataset": spec.dataset,
        "policy": "demonstrated",
        "release": observation.release,
        "status": "passed",
        "reason": "",
        "failed_step": None,
        "steps": [
            {
                "index": i,
                "action": f"step-{i}",
                "locator": str(locator),
                "inputs": [list(pair) for pair in sorted(inputs.items())],
            }
            for i, (locator, inputs) in enumerate(spec.actions)
        ],
        "bindings": {},
        "decisions": {},
        "cleaned": True,
    }
    order = Order(SCOPE, procedure, spec.role, spec.dataset, ())
    return ActualRun(
        spec.name,
        spec.template,
        claim,
        recorder.since(mark),
        references,
        order,
        observer.since(seen_mark),
    )


@dataclass(frozen=True, slots=True)
class EffectControl:
    name: str
    template: str
    polarity: str  # "positive" or "negative"
    source: str  # "actual" or "derived"
    expected_codes: tuple[str, ...]
    run: ActualRun


def _cancel(dataset: str, *, works: bool = True, name: str) -> Drive:
    return Drive(
        name,
        "H-CAN",
        CANCEL,
        dataset,
        "harbormaster",
        lambda: Harbor(cancellation_works=works),
        two_reservations,
        (
            (_link("Reservations"), {}),
            (_row("Reservation 2"), {}),
            (_button("Cancel reservation"), {}),
        ),
    )


def _register(dataset: str, vessel: str, length: str, *, name: str) -> Drive:
    return Drive(
        name,
        "H-REG",
        REGISTER,
        dataset,
        "skipper",
        Harbor,
        None,
        (
            (_link("Vessels"), {}),
            (_button("Register vessel"), {}),
            (_button("Register"), {"name": vessel, "length": length}),
        ),
    )


def _add(dataset: str, variety: str, stock: str, *, name: str) -> Drive:
    return Drive(
        name,
        "S-ADD",
        ADD,
        dataset,
        "curator",
        SeedLibrary,
        None,
        (
            (_button("Add variety"), {}),
            (_button("Save variety"), {"name": variety, "stock": stock}),
        ),
    )


def _set(snapshot: Snapshot, collection: str, index: int, **changes: object) -> Snapshot:
    items = [dict(x) for x in snapshot[collection]]
    items[index] = {**items[index], **changes}
    return {**snapshot, collection: items}


def _derived(
    base: ActualRun, template: str, cases: list[tuple[str, Snapshot, tuple[Code, ...]]]
) -> list[EffectControl]:
    return [
        EffectControl(
            name,
            template,
            "negative",
            "derived",
            tuple(sorted(str(c) for c in codes)),
            base.with_after(name, after),
        )
        for name, after, codes in cases
    ]


def _positive(run: ActualRun) -> EffectControl:
    return EffectControl(run.name, run.template, "positive", "actual", (), run)


def _actual_negative(run: ActualRun, *codes: Code) -> EffectControl:
    return EffectControl(
        run.name, run.template, "negative", "actual", tuple(sorted(map(str, codes))), run
    )


def controls() -> list[EffectControl]:
    """Every frozen control, in a stable order."""
    out: list[EffectControl] = []
    m, w, x = Code.MISSING_EFFECT, Code.WRONG_EFFECT, Code.EXTRA_EFFECT

    # H-CAN ------------------------------------------------------------------
    can = drive(_cancel("fresh-7102", name="h-can-pos-1"))
    out += [_positive(can), _positive(drive(_cancel("fresh-7103", name="h-can-pos-2")))]
    b, a = can.before, can.after
    out += _derived(
        can,
        "H-CAN",
        [
            ("h-can-missing", b, (m,)),
            ("h-can-wrong-status", _set(b, "reservations", 1, status="closed"), (w,)),
            (
                "h-can-wrong-field",
                _set(a, "reservations", 1, nights=9),
                (w,),
            ),
            ("h-can-wrong-record", _set(b, "reservations", 0, status="cancelled"), (m, x)),
            ("h-can-extra-reservation", _set(a, "reservations", 0, status="cancelled"), (x,)),
            ("h-can-extra-berth", _set(a, "berths", 0, length=99), (x,)),
            (
                "h-can-extra-added",
                {**a, "reservations": [*a["reservations"], dict(a["reservations"][0])]},
                (x,),
            ),
            (
                "h-can-malformed",
                _set(a, "reservations", 1, note="unexpected"),
                (Code.MALFORMED_RECORDS,),
            ),
        ],
    )
    out.append(
        _actual_negative(drive(_cancel("fresh-7102", works=False, name="h-can-0-actual")), m)
    )

    # H-REG ------------------------------------------------------------------
    reg = drive(_register("fresh-7102", "Invented Tern", "9", name="h-reg-pos-1"))
    out += [
        _positive(reg),
        _positive(drive(_register("fresh-7104", "  Padded Skua  ", "12", name="h-reg-pos-2"))),
    ]
    b, a = reg.before, reg.after
    last = len(a["vessels"]) - 1
    out += _derived(
        reg,
        "H-REG",
        [
            ("h-reg-missing", b, (m,)),
            ("h-reg-wrong-name", _set(a, "vessels", last, name="Other Tern"), (w,)),
            ("h-reg-wrong-length", _set(a, "vessels", last, length=10), (w,)),
            ("h-reg-wrong-internal", _set(a, "vessels", last, _insurance_class="x"), (w,)),
            (
                "h-reg-extra-two",
                {**a, "vessels": [*a["vessels"], dict(a["vessels"][last])]},
                (x,),
            ),
            ("h-reg-extra-existing", _set(a, "vessels", 0, length=1), (x,)),
            ("h-reg-extra-berth", _set(a, "berths", 0, length=99), (x,)),
            ("h-reg-malformed", _set(a, "vessels", last, length="9"), (Code.MALFORMED_RECORDS,)),
        ],
    )
    out += [
        _actual_negative(
            drive(_register("fresh-7102", "   ", "9", name="h-reg-blank-actual")),
            Code.PRECONDITION_UNMET,
        ),
        _actual_negative(
            drive(_register("fresh-7102", "Invented Tern", "nine", name="h-reg-digit-actual")),
            Code.PRECONDITION_UNMET,
        ),
    ]

    # S-ADD ------------------------------------------------------------------
    add = drive(_add("fresh-7101", "Invented Pea", "8", name="s-add-pos-1"))
    out += [
        _positive(add),
        _positive(drive(_add("fresh-7105", " Spaced Bean ", "0", name="s-add-pos-2"))),
    ]
    b, a = add.before, add.after
    last = len(a["varieties"]) - 1
    out += _derived(
        add,
        "S-ADD",
        [
            ("s-add-missing", b, (m,)),
            ("s-add-wrong-name", _set(a, "varieties", last, name="Other Pea"), (w,)),
            ("s-add-wrong-stock", _set(a, "varieties", last, stock=7), (w,)),
            ("s-add-wrong-internal", _set(a, "varieties", last, _germination="x"), (w,)),
            (
                "s-add-extra-two",
                {**a, "varieties": [*a["varieties"], dict(a["varieties"][last])]},
                (x,),
            ),
            ("s-add-extra-existing", _set(a, "varieties", 0, stock=1), (x,)),
            ("s-add-extra-loan", _set(a, "loans", 0, status="approved"), (x,)),
            ("s-add-malformed", _set(a, "varieties", last, stock=True), (Code.MALFORMED_RECORDS,)),
        ],
    )
    out += [
        _actual_negative(
            drive(_add("fresh-7101", "", "8", name="s-add-blank-actual")),
            Code.PRECONDITION_UNMET,
        ),
        _actual_negative(
            drive(_add("fresh-7101", "Invented Pea", "x", name="s-add-digit-actual")),
            Code.PRECONDITION_UNMET,
        ),
    ]
    return out
