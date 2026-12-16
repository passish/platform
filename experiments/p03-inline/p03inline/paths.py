"""Locations of the prototypes this experiment reuses, without copying them."""

import sys
from pathlib import Path

EXPERIMENT = Path(__file__).resolve().parents[1]
REPO = EXPERIMENT.parents[1]
AGENT = REPO / "experiments" / "p03-agent"
HYBRID = REPO / "experiments" / "p03-hybrid"
BROWSER = REPO / "experiments" / "p03-browser"
RUNNER = REPO / "experiments" / "p03-runner" / "python"


def install() -> None:
    """Make #81 (runner), #83 (browser), #85 (agent) and #92 (detector) importable."""
    for path in (RUNNER, BROWSER, AGENT, HYBRID):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
