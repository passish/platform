"""Visible inputs and conditions for the #121 measurement on the public targets.

The #111 target specifications are reused unchanged. Target B adds one public
cancellation demonstration by the harbormaster on the listed ``sample`` dataset, so
the learner drafts a procedure that needs a starting reservation. Starting-record
requirements, interruption labels and release variants are written here, outside the
vocabulary-free core.
"""

from __future__ import annotations

from dataclasses import dataclass

from experiments.p04_discovery.learner import Demonstration
from experiments.p04_discovery.port import Control, Locator
from experiments.p04_replay.scenario import HARBOR, SEED
from experiments.p04_replay.scenario import Target as Spec
from experiments.p04_resilient_replay.preconditions import Requirement

__all__ = ["CASES", "Case"]

CANCEL = Demonstration(
    source="harbor-office",
    role="harbormaster",
    dataset="sample",
    steps=(
        (Locator(Control.LINK, "Reservations"), ()),
        (Locator(Control.ROW, "Reservation 1"), ()),
        (Locator(Control.BUTTON, "Cancel reservation"), ()),
    ),
)


@dataclass(frozen=True, slots=True)
class Case:
    """One target: its #111 spec, extra demonstrations and #121 conditions."""

    spec: Spec
    extra: tuple[Demonstration, ...]
    requirements: tuple[tuple[str, tuple[Requirement, ...]], ...]
    provision: str
    submit: str
    masked_release: str
    masked: tuple[tuple[str, object], ...]
    label_only_release: str
    relabel: tuple[tuple[str, str], ...]
    regressed: str

    def needs(self, goal: str) -> tuple[Requirement, ...]:
        return dict(self.requirements).get(goal, ())


CASES = (
    Case(
        spec=SEED,
        extra=(),
        requirements=(
            (
                "action:/varieties/{id}/request|button|create|/loans/{id}",
                (Requirement("varieties", 1),),
            ),
            (
                "action:/loans/{id}|button|update|/loans/{id}",
                (Requirement("loans", 1, (("status", "requested"),)),),
            ),
        ),
        provision="",
        submit="Submit request",
        masked_release="seed-library 1.3",
        masked=(("approval_works", False),),
        label_only_release="seed-library 1.1",
        relabel=(("Approve loan", "Confirm loan"),),
        regressed="action:/loans/{id}|button|update|/loans/{id}",
    ),
    Case(
        spec=HARBOR,
        extra=(CANCEL,),
        requirements=(
            (
                "action:/berths/{id}/reserve|button|create|/reservations/{id}",
                (Requirement("berths", 1), Requirement("vessels", 1)),
            ),
            (
                "action:/reservations/{id}|button|update|/reservations/{id}",
                (Requirement("reservations", 1, (("status", "confirmed"),)),),
            ),
        ),
        provision="action:/reservations/{id}|button|update|/reservations/{id}",
        submit="Confirm reservation",
        masked_release="harbor-desk 4.6",
        masked=(("minimum_nights", 4),),
        label_only_release="harbor-desk 4.3",
        relabel=(("Confirm reservation", "Book berth"),),
        regressed="action:/berths/{id}/reserve|button|create|/reservations/{id}",
    ),
)
