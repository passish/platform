"""Resource bounds for the #49 trials: a sampling guard and interruptible tool calls.

The guard samples host free space on its own thread. When a bound trips it sets an
event, so waits wake at once and a running tool call started with ``interrupt`` is
stopped within about a second instead of running to its own timeout. Teardown calls
are started without ``interrupt`` so that cleanup always completes.

Host free space is a whole-host measurement. It includes anything else writing to the
disk during a run, and a sparse virtual machine disk that does not return guest frees,
so growth is a bound for stopping, not an attribution of disk use to the trial.
"""

import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

GIB = 1 << 30


class Stop(Exception):
    """A bound tripped: stop staging and tear down."""


@dataclass(frozen=True)
class Bounds:
    start_floor: int = 17 * GIB
    stop_floor: int = 13 * GIB
    max_growth: int = int(3.5 * GIB)
    time_limit_s: float = 30 * 60


def host_free() -> int:
    return shutil.disk_usage(Path.home()).free


class Guard(threading.Thread):
    def __init__(
        self,
        bounds: Bounds = Bounds(),
        free: Callable[[], int] = host_free,
        clock: Callable[[], float] = time.monotonic,
        interval: float = 2,
    ) -> None:
        super().__init__(daemon=True)
        self.bounds, self.free, self.clock, self.interval = bounds, free, clock, interval
        self.start_free = free()
        self.min_free = self.start_free
        self.started = clock()
        self.reason: str | None = None
        self.tripped = threading.Event()
        self.halt = threading.Event()

    def run(self) -> None:
        while not self.halt.wait(self.interval):
            self.sample()

    def sample(self) -> None:
        free = self.free()
        self.min_free = min(self.min_free, free)
        if self.reason:
            return
        if free <= self.bounds.stop_floor:
            self.reason = "host free space reached the stop floor"
        elif self.start_free - free >= self.bounds.max_growth:
            self.reason = "host growth reached the bound"
        elif self.clock() - self.started > self.bounds.time_limit_s:
            self.reason = "time limit reached"
        if self.reason:
            self.tripped.set()

    def check(self) -> None:
        if self.reason:
            raise Stop(self.reason)

    def pause(self, seconds: float) -> None:
        """Sleep, but wake and stop as soon as a bound trips."""

        self.check()
        if self.tripped.wait(seconds):
            self.check()

    def growth_headroom(self) -> int:
        self.sample()
        return self.bounds.max_growth - (self.start_free - self.free())

    def report(self) -> dict[str, object]:
        return {
            "start_free_gib": round(self.start_free / GIB, 2),
            "min_free_gib": round(self.min_free / GIB, 2),
            "max_growth_gib": round((self.start_free - self.min_free) / GIB, 2),
            "elapsed_s": round(self.clock() - self.started),
            "stopped": self.reason,
            "scope": "whole-host free space, not attributed to the trial",
        }


def run(
    args: list[str],
    env: dict[str, str],
    timeout: float = 120,
    stdin: str | None = None,
    interrupt: threading.Event | None = None,
    action: str | None = None,
) -> str:
    """Run a tool without echoing its output on failure; it can hold cluster details.

    With ``interrupt`` the tool is killed and ``Stop`` raised once the event is set.
    Errors name only ``action`` (default: the tool), never arguments such as contexts.
    """

    if interrupt is not None and interrupt.is_set():
        raise Stop("bound tripped before the tool started")
    process = subprocess.Popen(  # noqa: S603 - fixed tool argv, no shell.
        args,
        env=env,
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    end = time.monotonic() + timeout
    pending = stdin
    while True:
        try:
            stdout, stderr = process.communicate(pending, timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            pending = None  # communicate keeps the input it already started writing
            stopped = interrupt is not None and interrupt.is_set()
            if stopped or time.monotonic() > end:
                process.kill()
                process.communicate()
                if stopped:
                    raise Stop("bound tripped during a tool call") from None
                raise subprocess.TimeoutExpired(args, timeout) from None
    if process.returncode:
        if os.environ.get("PASSISH_TRIAL_DEBUG") == "1":
            # Console only, never evidence: the last line names the failing request.
            print("debug:", (stderr.strip().splitlines() or [""])[-1][:300], file=sys.stderr)
        raise RuntimeError(f"{action or Path(args[0]).name} exited {process.returncode}")
    return stdout
