"""Public synthetic inputs for the #120 measurement on both targets.

Demonstrations repeat the visible #110 journeys without numeric statements, so the
frozen learner opens no question by itself. Target B adds a vessel registration
journey as work that does not depend on the clarified subject. Requirements, owners
and rules are invented examples. None of these values is read by ``ledger`` or
``gate``.
"""

from __future__ import annotations

from dataclasses import dataclass

from experiments.p04_clarification.model import Rule
from experiments.p04_discovery.knowledge import Bound
from experiments.p04_discovery.learner import Demonstration
from experiments.p04_discovery.port import Control, Locator
from experiments.p04_learning.claims import Scope
from experiments.p04_replay.scenario import HARBOR as REPLAY_HARBOR
from experiments.p04_replay.scenario import SEED as REPLAY_SEED
from experiments.p04_replay.scenario import Target as ReplayTarget

__all__ = ["HARBOR", "SEED", "Case"]

B, R, L = Control.BUTTON, Control.ROW, Control.LINK


@dataclass(frozen=True, slots=True)
class Case:
    name: str
    scope: Scope
    other_scope: Scope
    demonstrations: tuple[Demonstration, ...]
    owner: str
    intruder: str
    subject: str
    slot: str
    source: str
    vague: str
    review_rule: Rule
    approve: Rule
    correction: Rule
    observer: str
    observed: Rule
    agreeing: Rule
    conflict: ReplayTarget


SEED = Case(
    name="A",
    scope=REPLAY_SEED.scope,
    other_scope=REPLAY_HARBOR.scope,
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
    intruder="weekend-volunteer",
    subject="field:/varieties/{id}/request#packets",
    slot="s2.packets",
    source="member-guide",
    vague="Members should only take a few packets at a time.",
    review_rule=Rule(Bound.MAX, 3),
    approve=Rule(Bound.MAX, 3),
    correction=Rule(Bound.MAX, 2),
    observer="front-desk-note",
    observed=Rule(Bound.MAX, 4),
    agreeing=Rule(Bound.MAX, 2),
    conflict=REPLAY_SEED,
)

HARBOR = Case(
    name="B",
    scope=REPLAY_HARBOR.scope,
    other_scope=REPLAY_SEED.scope,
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
        ),
        Demonstration(
            source="registration-guide",
            role="skipper",
            dataset="sample",
            steps=(
                (Locator(L, "Vessels"), ()),
                (Locator(B, "Register vessel"), ()),
                (Locator(B, "Register"), (("name", "Grey Heron"), ("length", "9"))),
            ),
        ),
    ),
    owner="harbor-office",
    intruder="dock-volunteer",
    subject="field:/berths/{id}/reserve#nights",
    slot="s2.nights",
    source="harbor-guide",
    vague="Very short stays may not be accepted.",
    review_rule=Rule(Bound.MIN, 2),
    approve=Rule(Bound.MIN, 2),
    correction=Rule(Bound.MIN, 3),
    observer="dock-volunteer-note",
    observed=Rule(Bound.MIN, 1),
    agreeing=Rule(Bound.MIN, 3),
    conflict=REPLAY_HARBOR,
)
