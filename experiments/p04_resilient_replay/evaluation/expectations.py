"""Evaluator expectations added for #121 and the fresh fixture for target B.

The cancellation expectation checks target records, keyed by the final semantic action
in the frozen discovery key grammar. ``harbor_reservation`` adds one confirmed
reservation to a fresh harbor dataset, using that dataset's own first berth and first
vessel, never discovery data. The #111 expectations are reused unchanged.
"""

from __future__ import annotations

from collections.abc import Mapping

from experiments.p04_discovery.port import Application
from experiments.p04_discovery.targets.harbor import _Reservation
from experiments.p04_replay.evaluation.expectations import EXPECTATIONS as REPLAY
from experiments.p04_replay.evaluation.expectations import Expectation, Sent
from experiments.p04_replay.evaluation.recorder import Snapshot

__all__ = ["CANCEL", "EXPECTATIONS", "harbor_reservation"]

CANCEL = "action:/reservations/{id}|button|update|/reservations/{id}"


def _harbor_cancel(sent: Sent, before: Snapshot, after: Snapshot) -> list[str]:
    problems = [f"{n} changed" for n in ("berths", "vessels") if before[n] != after[n]]
    number = sent.rows[0].removeprefix("Reservation ") if sent.rows else ""
    old, new = before["reservations"], after["reservations"]
    if not number.isdigit() or not 1 <= int(number) <= len(old):
        return [*problems, "selected reservation not delivered"]
    if len(new) != len(old):
        return [*problems, "reservation count changed"]
    target = int(number) - 1
    for index, (was, now) in enumerate(zip(old, new, strict=True)):
        if index != target:
            if was != now:
                problems.append(f"reservation {index + 1} changed")
        elif (was["status"], now["status"]) != ("confirmed", "cancelled"):
            problems.append(f"reservation {number} status {was['status']} -> {now['status']}")
        elif {**was, "status": "cancelled"} != now:
            problems.append(f"reservation {number} changed beyond its status")
    return problems


EXPECTATIONS: Mapping[str, Expectation] = {
    **REPLAY,
    CANCEL: Expectation(CANCEL, {}, _harbor_cancel),
}


def harbor_reservation(target: Application) -> None:
    """Seed one confirmed reservation from the fresh dataset's own records (white-box)."""
    state = vars(target)["_state"]
    if not state.berths or not state.vessels:
        return
    state.reservations.append(_Reservation(state.berths[0].code, state.vessels[0].name, 3))
