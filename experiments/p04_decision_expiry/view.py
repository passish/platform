"""Read-only replay adapter: the frozen replayer sees the decisions in force now (#129).

The frozen ``Replayer`` refuses a plan whose pins differ from
``constraint(knowledge, subject)``. That function calls only ``decision`` and
``decision_revision``. ``DecisionView`` answers both from a ``Decisions`` ledger at its
current tick, so the frozen admission check and ``Decisions.pin`` agree. Its own base
state stays empty. It is not a writable knowledge store; pass it only to a replayer.
"""

from __future__ import annotations

from typing import override

from experiments.p04_decision_expiry.ledger import Decisions
from experiments.p04_discovery.knowledge import Bound, Knowledge

__all__ = ["DecisionView"]


class DecisionView(Knowledge):
    __slots__ = ("_decisions",)

    def __init__(self, decisions: Decisions) -> None:
        if not isinstance(decisions, Decisions):
            raise ValueError("decisions must be a Decisions ledger")
        super().__init__(decisions.scope)
        self._decisions = decisions

    @override
    def decision(self, subject: str) -> tuple[Bound, int] | None:
        decided = self._decisions.in_force(subject)
        return None if decided is None else (decided.rule.bound, decided.rule.value)

    @override
    def decision_revision(self, subject: str) -> int:
        return self._decisions.revision(subject)
