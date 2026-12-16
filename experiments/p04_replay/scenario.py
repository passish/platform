"""Visible human inputs and experimental conditions for the #111 measurement.

Demonstrations and explanations are the same visible journeys used in #110. Approvals
name the actor granted authority and the explanation text that actor chose. Release
variants are constructor parameters of the public synthetic targets. None of these
values is read by the replay core.
"""

from __future__ import annotations

from dataclasses import dataclass

from experiments.p04_discovery.knowledge import Bound
from experiments.p04_discovery.learner import Demonstration, Statement
from experiments.p04_discovery.port import Control, Locator
from experiments.p04_learning.claims import Scope

__all__ = ["HARBOR", "SEED", "Target"]

B, R, L = Control.BUTTON, Control.ROW, Control.LINK


@dataclass(frozen=True, slots=True)
class Target:
    name: str
    scope: Scope
    demonstrations: tuple[Demonstration, ...]
    owner: str
    subject: str
    approve: str
    relabel_release: str
    relabel: tuple[tuple[str, str], ...]
    regression_release: str
    regression: tuple[tuple[str, object], ...]
    correction: str


SEED = Target(
    name="A",
    scope=Scope("tenant-synthetic-a", "product-synthetic-seed"),
    demonstrations=(
        Demonstration(
            source="member-guide",
            role="member",
            dataset="sample",
            steps=(
                (Locator(R, "Amber Tomato"), ()),
                (Locator(B, "Request packets"), ()),
                (Locator(B, "Submit request"), (("packets", "2"),)),
            ),
            statements=(Statement("member-guide", 2, "packets", Bound.MAX, 5),),
        ),
        Demonstration(
            source="curator-walkthrough",
            role="curator",
            dataset="sample",
            steps=(
                (Locator(L, "Loans"), ()),
                (Locator(R, "Loan 1"), ()),
                (Locator(B, "Approve loan"), ()),
            ),
        ),
    ),
    owner="library-board",
    subject="field:/varieties/{id}/request#packets",
    approve="max 3",
    relabel_release="seed-library 1.1",
    relabel=(("Submit request", "Send request"), ("Approve loan", "Confirm loan")),
    regression_release="seed-library 1.2",
    regression=(("approval_works", False),),
    correction="max 5",
)

HARBOR = Target(
    name="B",
    scope=Scope("tenant-synthetic-b", "product-synthetic-harbor"),
    demonstrations=(
        Demonstration(
            source="harbor-guide",
            role="skipper",
            dataset="sample",
            steps=(
                (Locator(R, "B-07"), ()),
                (Locator(B, "Reserve berth"), ()),
                (
                    Locator(B, "Confirm reservation"),
                    (("nights", "3"), ("vessel", "Northern Tern")),
                ),
            ),
            statements=(
                Statement("harbor-guide", 2, "nights", Bound.MIN, 2),
                Statement("dock-volunteer", 2, "nights", Bound.MIN, 1),
            ),
        ),
    ),
    owner="harbor-office",
    subject="field:/berths/{id}/reserve#nights",
    approve="min 2",
    relabel_release="harbor-desk 4.3",
    relabel=(("Confirm reservation", "Book berth"),),
    regression_release="harbor-desk 4.4",
    regression=(("minimum_nights", 4),),
    correction="min 1",
)

MULTI_RELABEL_RELEASE = "harbor-desk 4.5"
MULTI_RELABEL = (("Reserve berth", "Request berth"), ("Confirm reservation", "Book berth"))
