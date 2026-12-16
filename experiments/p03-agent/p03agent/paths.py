"""Locations of the merged prototypes this experiment connects, without copying them."""

import sys
from pathlib import Path

EXPERIMENT = Path(__file__).resolve().parents[1]
REPO = EXPERIMENT.parents[1]
BROWSER = REPO / "experiments" / "p03-browser"
RUNNER = REPO / "experiments" / "p03-runner" / "python"
OBSERVABILITY = REPO / "experiments" / "p03-observability"
EVALUATOR = EXPERIMENT / "evaluator"


def install() -> None:
    """Make #81 (runner), #83 (browser) and #84 (correlation) importable. Idempotent."""
    for path in (RUNNER, BROWSER, OBSERVABILITY):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
