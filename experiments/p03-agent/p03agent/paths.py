"""Locations of the merged prototypes this experiment connects, without copying them."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

EXPERIMENT = Path(__file__).resolve().parents[1]
REPO = EXPERIMENT.parents[1]
BROWSER = REPO / "experiments" / "p03-browser"
RUNNER = REPO / "experiments" / "p03-runner" / "python"
OBSERVABILITY = REPO / "experiments" / "p03-observability"
EVALUATOR = EXPERIMENT / "evaluator"


def install() -> None:
    """Make #81 (runner) and #83 (browser) importable. Idempotent.

    #84 is loaded by file path (``load_correlation``), so its directory, which also holds
    top-level ``run`` and ``tests`` names, never enters ``sys.path``.
    """
    for path in (RUNNER, BROWSER):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))


def load_correlation() -> ModuleType:
    """The #84 ``correlation`` module, under a private name."""
    name = "p03_agent_correlation"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, OBSERVABILITY / "correlation.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
