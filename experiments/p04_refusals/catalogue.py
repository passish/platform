"""The system's record of which procedure revision is current (#132).

The frozen #111 and #119 gates take ``current`` as a caller argument. The typed entry
point never does: it reads the current revision from this catalogue, and only a
promotion through the entry point advances it. Every revision ever registered stays
readable by digest, so the original revision that an evaluator record names can
always be found. In-memory and per study; nothing is persisted.
"""

from __future__ import annotations

from experiments.p04_learning.claims import Scope
from experiments.p04_replay.plan import Plan

__all__ = ["Catalogue"]

Subject = tuple[Scope, str]


class Catalogue:
    def __init__(self) -> None:
        self._current: dict[Subject, Plan] = {}
        self._known: dict[str, Plan] = {}

    def register(self, plan: Plan) -> None:
        """Record a first revision; refuses a subject that already has one."""
        subject = (plan.procedure.scope, plan.procedure.key)
        if subject in self._current:
            raise ValueError("the procedure already has a current revision")
        self._current[subject] = plan
        self._known[plan.digest] = plan

    def current(self, scope: Scope, key: str) -> Plan | None:
        return self._current.get((scope, key))

    def known(self, digest: str) -> Plan | None:
        return self._known.get(digest)

    def advance(self, previous: Plan, promoted: Plan) -> None:
        """Make ``promoted`` current; only valid when ``previous`` is still current."""
        subject = (promoted.procedure.scope, promoted.procedure.key)
        if self._current.get(subject) != previous:
            raise ValueError("the current revision changed")
        self._current[subject] = promoted
        self._known[promoted.digest] = promoted

    def snapshot(self) -> tuple[tuple[str, str, str, int, str], ...]:
        return tuple(
            sorted(
                (scope.tenant, scope.product, key, plan.procedure.revision, plan.digest)
                for (scope, key), plan in self._current.items()
            )
        )
