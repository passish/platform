"""Explicit review grants for procedure promotion (#119).

A grant names one tenant and product, one procedure key and one reviewer. There is no
wildcard and no inheritance from knowledge-owner grants. Each grant or revocation
appends a new revision for that exact key, so an approval can name the revision it
relied on and becomes stale when the grant changes. Reviewer names are identifiers
supplied by the caller: this registry checks authorization, not authentication.
"""

from __future__ import annotations

from dataclasses import dataclass

from experiments.p04_learning.claims import Scope

__all__ = ["AUTOMATION_IDENTITY", "Grants", "ReviewGrant", "canonical_reviewer"]

AUTOMATION_IDENTITY = "replayer"


def canonical_reviewer(value: object) -> str:
    """Return the reviewer name, refusing blank, padded or automation identities."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("reviewer must be a nonblank name")
    if value != value.strip():
        raise ValueError("reviewer name must not be padded")
    if value.casefold() == AUTOMATION_IDENTITY:
        raise ValueError("review must come from a named human reviewer")
    return value


@dataclass(frozen=True, slots=True)
class ReviewGrant:
    scope: Scope
    procedure: str
    reviewer: str
    revision: int
    active: bool


Key = tuple[Scope, str, str]


class Grants:
    """Append-only history of review grants per (scope, procedure, reviewer)."""

    def __init__(self) -> None:
        self._history: dict[Key, list[ReviewGrant]] = {}

    def _append(self, scope: Scope, procedure: str, reviewer: str, active: bool) -> ReviewGrant:
        if not isinstance(scope, Scope):
            raise ValueError("scope must be a Scope")
        if not isinstance(procedure, str) or not procedure.strip():
            raise ValueError("procedure must be a nonblank key")
        name = canonical_reviewer(reviewer)
        history = self._history.setdefault((scope, procedure, name), [])
        entry = ReviewGrant(scope, procedure, name, len(history) + 1, active)
        history.append(entry)
        return entry

    def grant(self, scope: Scope, procedure: str, reviewer: str) -> ReviewGrant:
        return self._append(scope, procedure, reviewer, True)

    def revoke(self, scope: Scope, procedure: str, reviewer: str) -> ReviewGrant:
        current = self.current(scope, procedure, reviewer)
        if current is None or not current.active:
            raise ValueError("there is no active grant to revoke")
        return self._append(scope, procedure, reviewer, False)

    def current(self, scope: Scope, procedure: str, reviewer: str) -> ReviewGrant | None:
        history = self._history.get((scope, procedure, reviewer))
        return history[-1] if history else None

    def history(self, scope: Scope, procedure: str, reviewer: str) -> tuple[ReviewGrant, ...]:
        return tuple(self._history.get((scope, procedure, reviewer), ()))
