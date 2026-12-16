"""Public synthetic inputs for the #134 measurement on both targets.

Each case reuses the frozen #129 case unchanged, which itself reuses the frozen #120
case: the demonstrations without numeric statements, subject, slot, source, vague
text, owner, intruder, observer, rules, peer and lifetime. It adds the rule the peer
disputes with and the #111 release target used for repair review and promotion.
Every name and rule is an invented example. The core modules read none of them.
"""

from __future__ import annotations

from dataclasses import dataclass

from experiments.p04_clarification.model import Rule
from experiments.p04_decision_expiry.scenario import HARBOR as EXPIRY_HARBOR
from experiments.p04_decision_expiry.scenario import SEED as EXPIRY_SEED
from experiments.p04_decision_expiry.scenario import Case as ExpiryCase
from experiments.p04_replay.scenario import HARBOR as REPLAY_HARBOR
from experiments.p04_replay.scenario import SEED as REPLAY_SEED
from experiments.p04_replay.scenario import Target

__all__ = ["CASES", "HARBOR", "SEED", "Case"]


@dataclass(frozen=True, slots=True)
class Case:
    expiry: ExpiryCase
    disputed: Rule  # the peer's disagreement with the owner's first approval
    release: Target  # relabel release used for repair review and promotion

    @property
    def name(self) -> str:
        return self.expiry.base.name


SEED = Case(expiry=EXPIRY_SEED, disputed=EXPIRY_SEED.base.correction, release=REPLAY_SEED)
HARBOR = Case(expiry=EXPIRY_HARBOR, disputed=EXPIRY_HARBOR.base.correction, release=REPLAY_HARBOR)
CASES = (SEED, HARBOR)
