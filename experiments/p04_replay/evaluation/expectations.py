"""Evaluator-owned business effects for the two synthetic targets (#111).

Each expectation is keyed by the procedure's final semantic action in the frozen
discovery key grammar and checks target records, not visible pages. Bound values are
taken from what the recorder saw sent to the target, not from the replayer's record.
The learner and replayer never import this module.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from experiments.p04_replay.evaluation.recorder import Snapshot

__all__ = ["EXPECTATIONS", "Expectation", "Sent"]


@dataclass(frozen=True, slots=True)
class Sent:
    """Row labels and inputs actually delivered to the target during one run."""

    rows: tuple[str, ...]
    inputs: Mapping[str, str]


Check = Callable[[Sent, Snapshot, Snapshot], list[str]]


@dataclass(frozen=True, slots=True)
class Expectation:
    action: str
    creates: Mapping[str, int]
    check: Check


def _unchanged(before: Snapshot, after: Snapshot, *names: str) -> list[str]:
    return [f"{name} changed" for name in names if before[name] != after[name]]


def _number(sent: Sent, name: str) -> int | None:
    value = sent.inputs.get(name, "")
    return int(value) if value.isdigit() else None


def _seed_request(sent: Sent, before: Snapshot, after: Snapshot) -> list[str]:
    problems = []
    names = [str(v["name"]) for v in before["varieties"]]
    amount = _number(sent, "packets")
    if not sent.rows or sent.rows[0] not in names or amount is None:
        return ["selected variety or packet amount not delivered"]
    position = names.index(sent.rows[0])
    old, new = before["loans"], after["loans"]
    if new[: len(old)] != old:
        problems.append("existing loans changed")
    added = new[len(old) :]
    if len(added) != 1:
        problems.append(f"expected one new loan, found {len(added)}")
    elif (added[0]["variety"], added[0]["packets"], added[0]["status"]) != (
        position + 1,
        amount,
        "requested",
    ):
        problems.append(f"new loan differs: {added[0]}")
    for index, (was, now) in enumerate(zip(before["varieties"], after["varieties"], strict=True)):
        expected = was["stock"] - amount * len(added) if index == position else was["stock"]
        if now["stock"] != expected or now["name"] != was["name"]:
            problems.append(f"variety {index + 1} stock {now['stock']}, expected {expected}")
    return problems


def _seed_approve(sent: Sent, before: Snapshot, after: Snapshot) -> list[str]:
    problems = _unchanged(before, after, "varieties")
    label = sent.rows[0] if sent.rows else ""
    number = label.removeprefix("Loan ")
    if not number.isdigit() or not 1 <= int(number) <= len(before["loans"]):
        return [*problems, "selected loan not delivered"]
    target = int(number) - 1
    if len(after["loans"]) != len(before["loans"]):
        problems.append("loan count changed")
        return problems
    for index, (was, now) in enumerate(zip(before["loans"], after["loans"], strict=True)):
        if index == target:
            if (was["status"], now["status"]) != ("requested", "approved"):
                problems.append(f"loan {number} status {was['status']} -> {now['status']}")
            elif {**was, "status": "approved"} != now:
                problems.append(f"loan {number} changed beyond its status")
        elif was != now:
            problems.append(f"loan {index + 1} changed")
    return problems


def _harbor_book(sent: Sent, before: Snapshot, after: Snapshot) -> list[str]:
    problems = _unchanged(before, after, "berths", "vessels")
    nights = _number(sent, "nights")
    if not sent.rows or nights is None or "vessel" not in sent.inputs:
        return [*problems, "selected berth, vessel or nights not delivered"]
    old, new = before["reservations"], after["reservations"]
    if new[: len(old)] != old:
        problems.append("existing reservations changed")
    added = new[len(old) :]
    expected = {
        "berth": sent.rows[0],
        "vessel": sent.inputs["vessel"],
        "nights": nights,
        "status": "confirmed",
    }
    if len(added) != 1:
        problems.append(f"expected one new reservation, found {len(added)}")
    elif added[0] != expected:
        problems.append(f"new reservation differs: {added[0]}")
    return problems


EXPECTATIONS: Mapping[str, Expectation] = {
    e.action: e
    for e in (
        Expectation(
            "action:/varieties/{id}/request|button|create|/loans/{id}",
            {"loans": 1},
            _seed_request,
        ),
        Expectation("action:/loans/{id}|button|update|/loans/{id}", {}, _seed_approve),
        Expectation(
            "action:/berths/{id}/reserve|button|create|/reservations/{id}",
            {"reservations": 1},
            _harbor_book,
        ),
    )
}
