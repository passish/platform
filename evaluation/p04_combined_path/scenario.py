"""Public synthetic inputs for the #138 stage 2 measurement (evaluator side).

Each case reuses earlier frozen public inputs unchanged:

- the #134 case for the target (itself the #129 and #120 cases): demonstrations
  without numeric statements, the governed subject and slot, its source, vague text,
  owner, peer, review and approved rules, correction rule and decision lifetime;
- the #136 template journeys: the seed-library variety addition (S-ADD) and the
  harbor cancellation (H-CAN, the #121 demonstration); the harbor vessel registration
  (H-REG) is already a #120 demonstration;
- the #111 replay target with numeric statements, used only for the learner hold;
- the #136 role swaps and, for fresh harbor datasets, the #121 two-reservation fixture.

The one new input per target is a combined relabel release: the #111 relabel of the
governed journey together with a new label for each template journey's final button.
Every name, label and rule is an invented example. No system module reads this file.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from evaluation.p04_effect_integration.classify import RULES, Template
from evaluation.p04_effect_integration.controls import ADD_VARIETY, HARBOR_SWAP, SEED_SWAP
from experiments.p04_clarification.model import Rule
from experiments.p04_discovery.learner import Demonstration
from experiments.p04_discovery.port import Application
from experiments.p04_discovery.targets.harbor import Harbor
from experiments.p04_discovery.targets.seed_library import SeedLibrary
from experiments.p04_effect_coverage.controls import two_reservations
from experiments.p04_effect_coverage.effects import EXPECTATIONS
from experiments.p04_governed_replay.scenario import HARBOR as GOVERNED_HARBOR
from experiments.p04_governed_replay.scenario import SEED as GOVERNED_SEED
from experiments.p04_governed_replay.scenario import Case as GovernedCase
from experiments.p04_learning.claims import Scope
from experiments.p04_replay.evaluation.expectations import Expectation
from experiments.p04_replay.scenario import HARBOR as REPLAY_HARBOR
from experiments.p04_replay.scenario import SEED as REPLAY_SEED
from experiments.p04_resilient_replay.scenario import CANCEL

__all__ = ["CASES", "HARBOR", "SEED", "Case", "Journey"]

Overrides = tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class Journey:
    """One learned procedure, selected by the semantic action of its final step.

    ``template`` is the #136 template the evaluator expects to classify it with, or
    ``None`` for the recorded-verification path. ``provision`` seeds fresh datasets
    (white-box, evaluator side). ``rejected`` are overrides the target rejects with a
    visible alert, and ``extra`` writes another record after the final action; both are
    ``None`` when the target offers no such control.
    """

    name: str
    action: str
    label: str
    relabelled: str
    template: Template | None
    governed: bool
    provision: Callable[[Application], None] | None = None
    rejected: Overrides | None = None
    extra: Callable[[object], None] | None = None


@dataclass(frozen=True, slots=True)
class Case:
    """Everything the harness needs for one target; generic over the port."""

    name: str
    scope: Scope
    factory: Callable[..., Application]
    demonstrations: tuple[Demonstration, ...]
    statements: tuple[Demonstration, ...]  # with numeric statements: learner hold only
    owner: str
    peer: str
    subject: str
    slot: str
    source: str
    vague: str
    approve: Rule
    correction: Rule
    lifetime: int
    release: str
    journeys: tuple[Journey, ...]
    swap: Mapping[str, str]
    expectations: Mapping[str, Expectation]
    base: int  # first fresh dataset number; each study draws its own block

    @property
    def relabel(self) -> dict[str, str]:
        return {j.label: j.relabelled for j in self.journeys}

    def journey(self, name: str) -> Journey:
        return next(j for j in self.journeys if j.name == name)

    def governed(self) -> Journey:
        return next(j for j in self.journeys if j.governed)


def _extra_variety(raw: object) -> None:
    vars(raw)["_state"].varieties[0].stock += 1


def _extra_berth(raw: object) -> None:
    vars(raw)["_state"].berths[0].length += 1


def _extra_cancel(raw: object) -> None:
    # the learned plan cancels the first reservation; the extra write touches the last
    reservations = vars(raw)["_state"].reservations
    if len(reservations) > 1:
        reservations[-1].status = "cancelled"


def _governed(case: GovernedCase) -> dict[str, object]:
    base = case.expiry.base
    return {
        "scope": base.scope,
        "owner": base.owner,
        "peer": case.expiry.peer,
        "subject": base.subject,
        "slot": base.slot,
        "source": base.source,
        "vague": base.vague,
        "approve": base.approve,
        "correction": case.disputed,
        "lifetime": case.expiry.lifetime,
    }


SEED = Case(
    name="A",
    factory=SeedLibrary,
    demonstrations=(*GOVERNED_SEED.expiry.base.demonstrations, ADD_VARIETY),
    statements=REPLAY_SEED.demonstrations,
    release="seed-library 1.8",
    journeys=(
        Journey(
            "request",
            "action:/varieties/{id}/request|button|create|/loans/{id}",
            "Submit request",
            "Send request",
            None,
            True,
        ),
        Journey(
            "S-ADD",
            RULES[Template.S_ADD].action,
            "Save variety",
            "Store variety",
            Template.S_ADD,
            False,
            rejected=(("s1.name", ""),),
            extra=_extra_variety,
        ),
    ),
    swap=SEED_SWAP,
    expectations=EXPECTATIONS,
    base=9100,
    **_governed(GOVERNED_SEED),  # type: ignore[arg-type]
)

HARBOR = Case(
    name="B",
    factory=Harbor,
    demonstrations=(*GOVERNED_HARBOR.expiry.base.demonstrations, CANCEL),
    statements=REPLAY_HARBOR.demonstrations,
    release="harbor-desk 4.8",
    journeys=(
        Journey(
            "reserve",
            "action:/berths/{id}/reserve|button|create|/reservations/{id}",
            "Confirm reservation",
            "Book berth",
            None,
            True,
        ),
        Journey(
            "H-REG",
            RULES[Template.H_REG].action,
            "Register",
            "Enrol vessel",
            Template.H_REG,
            False,
            rejected=(("s2.name", "   "),),
            extra=_extra_berth,
        ),
        Journey(
            "H-CAN",
            RULES[Template.H_CAN].action,
            "Cancel reservation",
            "Withdraw reservation",
            Template.H_CAN,
            False,
            provision=two_reservations,
            extra=_extra_cancel,
        ),
    ),
    swap=HARBOR_SWAP,
    expectations=EXPECTATIONS,
    base=9500,
    **_governed(GOVERNED_HARBOR),  # type: ignore[arg-type]
)

CASES = (SEED, HARBOR)
