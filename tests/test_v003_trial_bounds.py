"""Offline regression for the #49 trial bounds: waits and tool calls stop promptly."""

import importlib.util
import os
import sys
import time
from pathlib import Path
from types import ModuleType

import pytest

GIB = 1 << 30
PATH = Path(__file__).resolve().parents[1] / "experiments/v003-jobs/bounds.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("v003_bounds", PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bounds = load()


class Disk:
    def __init__(self, free: int) -> None:
        self.free = free

    def __call__(self) -> int:
        return self.free


def test_growth_trips_and_records_whole_host_scope() -> None:
    disk = Disk(40 * GIB)
    g = bounds.Guard(bounds.Bounds(), free=disk, interval=0.05)
    disk.free -= 3 * GIB
    g.sample()
    g.check()
    disk.free -= 1 * GIB
    g.sample()
    with pytest.raises(bounds.Stop, match="growth"):
        g.check()
    disk.free -= 1 * GIB
    g.sample()
    report = g.report()
    assert report["max_growth_gib"] == 5.0
    assert report["stopped"] == "host growth reached the bound"
    assert "not attributed" in report["scope"]


def test_stop_floor_trips_before_growth() -> None:
    disk = Disk(int(14.5 * GIB))
    g = bounds.Guard(bounds.Bounds(), free=disk, interval=0.05)
    disk.free = 13 * GIB
    g.sample()
    assert g.reason == "host free space reached the stop floor"


def test_pause_wakes_as_soon_as_a_bound_trips() -> None:
    disk = Disk(40 * GIB)
    g = bounds.Guard(bounds.Bounds(), free=disk, interval=0.05)
    g.start()
    try:
        began = time.monotonic()
        disk.free = 30 * GIB
        with pytest.raises(bounds.Stop):
            g.pause(60)
        assert time.monotonic() - began < 2
    finally:
        g.halt.set()


def test_long_tool_call_is_killed_when_a_bound_trips() -> None:
    disk = Disk(40 * GIB)
    g = bounds.Guard(bounds.Bounds(), free=disk, interval=0.05)
    g.start()
    try:
        began = time.monotonic()
        disk.free = 30 * GIB
        with pytest.raises(bounds.Stop, match="during a tool call"):
            bounds.run(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                dict(os.environ),
                timeout=120,
                interrupt=g.tripped,
            )
        assert time.monotonic() - began < 3
    finally:
        g.halt.set()


def test_tool_call_without_interrupt_returns_output_and_hides_failures() -> None:
    env = dict(os.environ)
    assert bounds.run([sys.executable, "-c", "print(input())"], env, stdin="ok\n") == "ok\n"
    with pytest.raises(RuntimeError) as failure:
        bounds.run([sys.executable, "-c", "import sys; sys.exit('secret')"], env)
    assert str(failure.value) == f"{Path(sys.executable).name} exited 1"
    with pytest.raises(RuntimeError, match="^kubectl get exited 3$"):
        bounds.run(["/bin/sh", "-c", "exit 3", "secret"], env, action="kubectl get")
