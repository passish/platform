"""Evaluator-owned typed effect checks for H-CAN, H-REG and S-ADD (#112, #119).

The frozen #111 ``EXPECTATIONS`` cover seed request, seed approve and harbor book only.
This module adds the three missing public effect templates from the prereg-2 template
table (``experiments/p04_acceptance_next/effects.md``) as ``Expectation`` entries. They
are keyed by the final semantic action in the frozen discovery key grammar, and they
reach ``verify`` through the existing injection path: ``attest(..., expectations)`` and
``Pipeline.expectations``. No frozen file is changed, and the three earlier entries are
reused as the same objects.

Every check maps both oracle snapshots to typed records with explicit, strict mappers
(exact field sets, exact ``int`` and ``str`` types) before comparing anything. A snapshot
that does not map is a ``malformed_records`` problem, never an exception. Delivered row
labels and inputs come from the recorder's ``Sent`` value, never from the system's run
record. Each problem is ``"<code>: <detail>"`` with a code from ``Code``.

The system never imports this module, and this module imports no learner, replayer,
gate or target module.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any

from experiments.p04_replay.evaluation.expectations import EXPECTATIONS as REPLAY_EXPECTATIONS
from experiments.p04_replay.evaluation.expectations import Expectation, Sent
from experiments.p04_replay.evaluation.recorder import Snapshot

__all__ = [
    "ADD",
    "CANCEL",
    "EFFECT_EXPECTATIONS",
    "EXPECTATIONS",
    "REGISTER",
    "VARIETY_INTERNAL_DEFAULT",
    "VESSEL_INTERNAL_DEFAULT",
    "Code",
    "HarborRecords",
    "Malformed",
    "SeedRecords",
    "codes",
    "harbor_cancel",
    "harbor_records",
    "harbor_register",
    "seed_add",
    "seed_records",
]

# Final semantic actions in the frozen discovery key grammar.
CANCEL = "action:/reservations/{id}|button|update|/reservations/{id}"
REGISTER = "action:/vessels/new|button|create|/vessels/{id}"
ADD = "action:/varieties/new|button|create|/varieties/{id}"

# Internal defaults read from the public target source (pinned by a contract test).
VESSEL_INTERNAL_DEFAULT = "internal-class-3"
VARIETY_INTERNAL_DEFAULT = "internal-92"

_RESERVATION_ROW = re.compile(r"Reservation ([1-9][0-9]*)")


class Code(StrEnum):
    MALFORMED_RECORDS = "malformed_records"
    SELECTION_NOT_DELIVERED = "selection_not_delivered"
    INPUT_NOT_DELIVERED = "input_not_delivered"
    PRECONDITION_UNMET = "precondition_unmet"
    MISSING_EFFECT = "missing_effect"
    WRONG_EFFECT = "wrong_effect"
    EXTRA_EFFECT = "extra_effect"


def _problem(code: Code, detail: str) -> str:
    return f"{code}: {detail}"


def codes(problems: list[str]) -> list[str]:
    """The sorted distinct codes of a problem list."""
    return sorted({p.split(":", 1)[0] for p in problems})


# typed records and explicit mappers ---------------------------------------


class Malformed(ValueError):
    """A snapshot that does not map to the typed records."""


@dataclass(frozen=True, slots=True)
class Berth:
    code: str
    length: int


@dataclass(frozen=True, slots=True)
class Vessel:
    name: str
    length: int
    insurance_class: str


@dataclass(frozen=True, slots=True)
class Reservation:
    berth: str
    vessel: str
    nights: int
    status: str


@dataclass(frozen=True, slots=True)
class HarborRecords:
    berths: tuple[Berth, ...]
    vessels: tuple[Vessel, ...]
    reservations: tuple[Reservation, ...]


@dataclass(frozen=True, slots=True)
class Variety:
    name: str
    stock: int
    germination: str


@dataclass(frozen=True, slots=True)
class Loan:
    variety: int
    packets: int
    status: str
    priority: str


@dataclass(frozen=True, slots=True)
class SeedRecords:
    varieties: tuple[Variety, ...]
    loans: tuple[Loan, ...]


def _collections(snapshot: object, names: tuple[str, ...]) -> Mapping[str, list[Any]]:
    if not isinstance(snapshot, Mapping) or set(snapshot) != set(names):
        found = sorted(snapshot) if isinstance(snapshot, Mapping) else type(snapshot).__name__
        raise Malformed(f"collections {found}, expected {sorted(names)}")
    for name in names:
        if not isinstance(snapshot[name], list):
            raise Malformed(f"{name} is not a list")
    return snapshot


def _item(item: object, where: str, fields: Mapping[str, type]) -> Mapping[str, Any]:
    if not isinstance(item, Mapping) or set(item) != set(fields):
        found = sorted(item) if isinstance(item, Mapping) else type(item).__name__
        raise Malformed(f"{where} fields {found}, expected {sorted(fields)}")
    for name, kind in fields.items():
        if type(item[name]) is not kind:
            raise Malformed(f"{where}.{name} is {type(item[name]).__name__}, not {kind.__name__}")
    return item


def _berth(item: object, where: str) -> Berth:
    v = _item(item, where, {"code": str, "length": int})
    return Berth(code=v["code"], length=v["length"])


def _vessel(item: object, where: str) -> Vessel:
    v = _item(item, where, {"name": str, "length": int, "_insurance_class": str})
    return Vessel(name=v["name"], length=v["length"], insurance_class=v["_insurance_class"])


def _reservation(item: object, where: str) -> Reservation:
    v = _item(item, where, {"berth": str, "vessel": str, "nights": int, "status": str})
    return Reservation(berth=v["berth"], vessel=v["vessel"], nights=v["nights"], status=v["status"])


def _variety(item: object, where: str) -> Variety:
    v = _item(item, where, {"name": str, "stock": int, "_germination": str})
    return Variety(name=v["name"], stock=v["stock"], germination=v["_germination"])


def _loan(item: object, where: str) -> Loan:
    v = _item(item, where, {"variety": int, "packets": int, "status": str, "_priority": str})
    return Loan(
        variety=v["variety"], packets=v["packets"], status=v["status"], priority=v["_priority"]
    )


def harbor_records(snapshot: Snapshot) -> HarborRecords:
    """Map a harbor oracle snapshot, field by field. Raises ``Malformed``."""
    s = _collections(snapshot, ("berths", "vessels", "reservations"))
    return HarborRecords(
        berths=tuple(_berth(x, f"berths[{i}]") for i, x in enumerate(s["berths"])),
        vessels=tuple(_vessel(x, f"vessels[{i}]") for i, x in enumerate(s["vessels"])),
        reservations=tuple(
            _reservation(x, f"reservations[{i}]") for i, x in enumerate(s["reservations"])
        ),
    )


def seed_records(snapshot: Snapshot) -> SeedRecords:
    """Map a seed library oracle snapshot, field by field. Raises ``Malformed``."""
    s = _collections(snapshot, ("varieties", "loans"))
    return SeedRecords(
        varieties=tuple(_variety(x, f"varieties[{i}]") for i, x in enumerate(s["varieties"])),
        loans=tuple(_loan(x, f"loans[{i}]") for i, x in enumerate(s["loans"])),
    )


# delivered values -----------------------------------------------------------


def _digit_int(text: str) -> int | None:
    """The target's rule: ``str.isdigit()`` and then ``int``. ``None`` when either fails."""
    if not text.isdigit():
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _unchanged(name: str, before: object, after: object) -> list[str]:
    return [] if before == after else [_problem(Code.EXTRA_EFFECT, f"{name} changed")]


def _appended[T](
    name: str, before: tuple[T, ...], after: tuple[T, ...], expected: T | None
) -> list[str]:
    """Exactly one entry appended at the end, equal to ``expected``, earlier entries equal.

    ``expected`` is ``None`` when the precondition was unmet: then nothing may change.
    """
    if after[: len(before)] != before or len(after) < len(before):
        return [_problem(Code.EXTRA_EFFECT, f"existing {name} changed or removed")]
    added = after[len(before) :]
    if expected is None:
        return [_problem(Code.EXTRA_EFFECT, f"{len(added)} {name} added")] if added else []
    if not added:
        return [_problem(Code.MISSING_EFFECT, f"no {name} entry added")]
    if len(added) > 1:
        return [_problem(Code.EXTRA_EFFECT, f"{len(added)} {name} entries added, expected 1")]
    (entry,) = added
    if entry != expected:
        return [_problem(Code.WRONG_EFFECT, f"added {entry}, expected {expected}")]
    return []


def _text_and_number(sent: Sent, text: str, number: str) -> tuple[str, int] | list[str]:
    missing = [name for name in (text, number) if name not in sent.inputs]
    if missing:
        return [_problem(Code.INPUT_NOT_DELIVERED, f"inputs {missing} not delivered")]
    name, value = sent.inputs[text].strip(), _digit_int(sent.inputs[number])
    unmet = []
    if not name:
        unmet.append(f"{text} is blank")
    if value is None:
        unmet.append(f"{number} {sent.inputs[number]!r} is not a digit string")
    if unmet or value is None:
        return [_problem(Code.PRECONDITION_UNMET, "; ".join(unmet))]
    return name, value


# templates ------------------------------------------------------------------


def harbor_cancel(sent: Sent, before: Snapshot, after: Snapshot) -> list[str]:
    """H-CAN: the selected confirmed reservation becomes ``cancelled``; nothing else changes."""
    try:
        b, a = harbor_records(before), harbor_records(after)
    except Malformed as error:
        return [_problem(Code.MALFORMED_RECORDS, str(error))]
    problems = _unchanged("berths", b.berths, a.berths)
    problems += _unchanged("vessels", b.vessels, a.vessels)
    matches = [m for m in map(_RESERVATION_ROW.fullmatch, sent.rows) if m]
    if len(sent.rows) != 1 or len(matches) != 1:
        return [*problems, _problem(Code.SELECTION_NOT_DELIVERED, f"rows {list(sent.rows)}")]
    index = int(matches[0].group(1)) - 1
    if index >= len(b.reservations):
        return [*problems, _problem(Code.SELECTION_NOT_DELIVERED, f"no {sent.rows[0]}")]
    selected = b.reservations[index]
    if selected.status != "confirmed":
        problems.append(_problem(Code.PRECONDITION_UNMET, f"{sent.rows[0]} is {selected.status}"))
    if len(a.reservations) != len(b.reservations):
        return [*problems, _problem(Code.EXTRA_EFFECT, "reservation count changed")]
    for position, (was, now) in enumerate(zip(b.reservations, a.reservations, strict=True)):
        if position != index:
            if was != now:
                problems.append(_problem(Code.EXTRA_EFFECT, f"reservation {position + 1} changed"))
        elif selected.status != "confirmed":
            problems += _unchanged(f"reservation {position + 1}", was, now)
        elif now == was:
            problems.append(_problem(Code.MISSING_EFFECT, f"{sent.rows[0]} still {was.status}"))
        elif now != replace(was, status="cancelled"):
            problems.append(_problem(Code.WRONG_EFFECT, f"{sent.rows[0]} became {now}"))
    return problems


def harbor_register(sent: Sent, before: Snapshot, after: Snapshot) -> list[str]:
    """H-REG: one vessel appended from the delivered name and length; nothing else changes."""
    try:
        b, a = harbor_records(before), harbor_records(after)
    except Malformed as error:
        return [_problem(Code.MALFORMED_RECORDS, str(error))]
    problems = _unchanged("berths", b.berths, a.berths)
    problems += _unchanged("reservations", b.reservations, a.reservations)
    delivered = _text_and_number(sent, "name", "length")
    if isinstance(delivered, list):
        if delivered[0].startswith(str(Code.INPUT_NOT_DELIVERED)):
            return [*problems, *delivered]
        return [*problems, *delivered, *_appended("vessels", b.vessels, a.vessels, None)]
    name, length = delivered
    expected = Vessel(name=name, length=length, insurance_class=VESSEL_INTERNAL_DEFAULT)
    return [*problems, *_appended("vessels", b.vessels, a.vessels, expected)]


def seed_add(sent: Sent, before: Snapshot, after: Snapshot) -> list[str]:
    """S-ADD: one variety appended from the delivered name and stock; loans unchanged."""
    try:
        b, a = seed_records(before), seed_records(after)
    except Malformed as error:
        return [_problem(Code.MALFORMED_RECORDS, str(error))]
    problems = _unchanged("loans", b.loans, a.loans)
    delivered = _text_and_number(sent, "name", "stock")
    if isinstance(delivered, list):
        if delivered[0].startswith(str(Code.INPUT_NOT_DELIVERED)):
            return [*problems, *delivered]
        return [*problems, *delivered, *_appended("varieties", b.varieties, a.varieties, None)]
    name, stock = delivered
    expected = Variety(name=name, stock=stock, germination=VARIETY_INTERNAL_DEFAULT)
    return [*problems, *_appended("varieties", b.varieties, a.varieties, expected)]


EFFECT_EXPECTATIONS: Mapping[str, Expectation] = {
    CANCEL: Expectation(CANCEL, {}, harbor_cancel),
    REGISTER: Expectation(REGISTER, {"vessels": 1}, harbor_register),
    ADD: Expectation(ADD, {"varieties": 1}, seed_add),
}

if set(EFFECT_EXPECTATIONS) & set(REPLAY_EXPECTATIONS):  # pragma: no cover - import guard
    raise RuntimeError("effect expectations must not replace a frozen #111 expectation")

# The mapping to inject: the frozen #111 entries, unchanged, plus the three templates.
EXPECTATIONS: Mapping[str, Expectation] = {**REPLAY_EXPECTATIONS, **EFFECT_EXPECTATIONS}
