"""Read-only adapter: frozen replay and promotion read the one governed history (#134).

The frozen ``Replayer`` admission check and the frozen repair ``Gate`` both compare a
plan's pins with ``constraint(knowledge, subject)``, which calls only ``decision`` and
``decision_revision``. ``HistoryView`` answers both from ``GovernedDecisions`` at its
current tick, so the replay view, the repair gate and ``GovernedDecisions.pin`` agree,
including after an expiry. Its own base state stays empty; pass it only to a
replayer or a repair gate, never use it as a writable knowledge store.
"""

from __future__ import annotations

from typing import override

from experiments.p04_discovery.knowledge import Bound, Knowledge
from experiments.p04_governed_replay.history import GovernedDecisions

__all__ = ["HistoryView"]


class HistoryView(Knowledge):
    __slots__ = ("_history",)

    def __init__(self, history: GovernedDecisions) -> None:
        if not isinstance(history, GovernedDecisions):
            raise ValueError("history must be GovernedDecisions")
        super().__init__(history.scope)
        self._history = history

    @override
    def decision(self, subject: str) -> tuple[Bound, int] | None:
        pinned = self._history.pin(subject)
        if pinned.bound is None or pinned.value is None:
            return None
        return pinned.bound, pinned.value

    @override
    def decision_revision(self, subject: str) -> int:
        return self._history.pin(subject).revision
