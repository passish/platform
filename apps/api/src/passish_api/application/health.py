"""Simple query DTO; no aggregate or repository is warranted here."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Health:
    status: Literal["ok"] = "ok"


def get_health() -> Health:
    """Report process liveness, not database or mission readiness."""
    return Health()
