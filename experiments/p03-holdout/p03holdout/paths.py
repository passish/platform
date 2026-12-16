"""Locations of the merged experiments this one composes, without copying them."""

import sys
from pathlib import Path

EXPERIMENT = Path(__file__).resolve().parents[1]
REPO = EXPERIMENT.parents[1]
AGENT = REPO / "experiments" / "p03-agent"
ACCEPTANCE = REPO / "experiments" / "p03-acceptance"
BROWSER = REPO / "experiments" / "p03-browser"
HYBRID = REPO / "experiments" / "p03-hybrid"
INLINE = REPO / "experiments" / "p03-inline"
RUNNER = REPO / "experiments" / "p03-runner" / "python"


def install() -> None:
    """Make #81, #83, #85, #86, #92 and #94 importable. Idempotent."""
    for path in (RUNNER, BROWSER, AGENT, HYBRID, INLINE, ACCEPTANCE, EXPERIMENT):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
