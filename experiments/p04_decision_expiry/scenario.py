"""Public synthetic inputs for the #129 measurement on both targets.

Each case reuses the frozen #120 case for its target unchanged: the same
demonstrations without numeric statements, subject, slot, owner, intruder, observer
and rules. Target B's vessel registration is the independent journey. This module adds
a second authorized actor with the same authority and the decision lifetime. Every
name and rule is an invented example. ``ledger`` and ``view`` read none of them.
"""

from __future__ import annotations

from dataclasses import dataclass

from experiments.p04_clarification.scenario import HARBOR as CLARIFICATION_HARBOR
from experiments.p04_clarification.scenario import SEED as CLARIFICATION_SEED
from experiments.p04_clarification.scenario import Case as ClarificationCase

__all__ = ["CASES", "HARBOR", "SEED", "Case"]


@dataclass(frozen=True, slots=True)
class Case:
    base: ClarificationCase
    peer: str  # granted the same authority as base.owner
    lifetime: int  # ticks between recording the correction and its exclusive expiry


SEED = Case(base=CLARIFICATION_SEED, peer="library-secretary", lifetime=6)
HARBOR = Case(base=CLARIFICATION_HARBOR, peer="harbor-deputy", lifetime=6)
CASES = (SEED, HARBOR)
