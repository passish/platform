"""Host resource monitor for live acceptance runs. Standard library and macOS tools only.

A snapshot records memory pressure (``kern.memorystatus_vm_pressure_level``: 1 normal,
2 warning, 4 critical), free disk in exact bytes on every watched path, and foreign workloads that
compete with the trial: inference servers that are busy and headless browsers that the
run did not start. ``problems`` turns a snapshot into stop reasons; a missing or invalid metric
(a Boolean, a non-integer level or byte count, a non-finite value) is itself a stop
reason with a fixed name, because the run may not continue unmonitored.

``Watchdog`` samples in a thread while a case runs. A case is never interrupted (the
runner's own 120 s budget bounds it); a breach recorded during a case stops the run
before the next one.
"""

import math
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MIN_DISK_GIB = 20.0
NORMAL_PRESSURE = 1
BUSY_CPU_PERCENT = 10.0
INFERENCE = re.compile(r"omlx|ollama|llama[-_.]?(server|cpp)|mlx[-_]lm|vllm|lmstudio", re.I)
BROWSER = re.compile(r"chrome-headless-shell|headless_shell|ms-playwright|playwright/driver", re.I)

Runner = Callable[[list[str]], str | None]


def run_tool(argv: list[str]) -> str | None:
    try:
        done = subprocess.run(  # noqa: S603
            argv, capture_output=True, text=True, timeout=20, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def descendants(table: list[tuple[int, int, float, str]], roots: set[int]) -> set[int]:
    owned = set(roots)
    changed = True
    while changed:
        changed = False
        for pid, ppid, _, _ in table:
            if ppid in owned and pid not in owned:
                owned.add(pid)
                changed = True
    return owned


def disk_free_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


def snapshot(
    watch: list[Path],
    own: set[int],
    tool: Runner = run_tool,
    free: Callable[[Path], int] = disk_free_bytes,
) -> dict[str, Any]:
    """One reading. ``own`` holds the roots of this run's process trees.

    Free space is kept in exact bytes, which the gate compares. GiB values are for
    display only and are truncated, never rounded up.
    """
    pressure = tool(["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"])
    listing = tool(["/bin/ps", "-axo", "pid=,ppid=,pcpu=,command="])
    table: list[tuple[int, int, float, str]] = []
    for line in (listing or "").splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            try:
                table.append((int(parts[0]), int(parts[1]), float(parts[2]), parts[3]))
            except ValueError:
                continue
    owned = descendants(table, own)
    foreign = []
    for pid, _, cpu, command in table:
        if pid in owned or pid == os.getpid():
            continue
        name = Path(command.split(" -", 1)[0].strip()).name[:60]
        if INFERENCE.search(command) and cpu >= BUSY_CPU_PERCENT:
            foreign.append({"kind": "inference_busy", "pid": pid, "cpu": cpu, "name": name})
        elif BROWSER.search(command):
            foreign.append({"kind": "browser", "pid": pid, "cpu": cpu, "name": name})
    disk: dict[str, int | None] = {}
    for path in watch:
        try:
            disk[str(path)] = free(path)
        except OSError:
            disk[str(path)] = None
    level = pressure.strip() if pressure is not None else ""
    return {
        "time_unix": round(time.time()),
        "pressure_level": int(level) if level.isdigit() else None,
        "disk_free_bytes": disk,
        "disk_free_gib": {k: gib(v) for k, v in disk.items()},
        "processes_listed": len(table) if listing is not None else None,
        "foreign_workloads": foreign,
        "load_average_1m": round(os.getloadavg()[0], 2),
    }


def gib(value: int | None) -> float | None:
    """Display only: GiB truncated to one decimal, so a value never looks larger."""
    return None if value is None else math.floor(value / 2**30 * 10) / 10


def _integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _finite(value: object) -> bool:
    if _integer(value):
        return True
    return isinstance(value, float) and math.isfinite(value)


def validated(reading: object) -> tuple[dict[str, Any], list[str]]:
    """The reading's metrics with every invalid value replaced by ``None``, and the fixed
    reasons for each missing or invalid one. Only validated values reach the gate and
    the summaries."""
    if not isinstance(reading, dict):
        return {}, ["monitor_invalid:reading"]
    out: dict[str, Any] = {}
    reasons: list[str] = []
    level = reading.get("pressure_level")
    if level is None:
        reasons.append("monitor_unavailable:pressure")
    elif not _integer(level):
        reasons.append("monitor_invalid:pressure")
    else:
        out["pressure_level"] = level
    listed = reading.get("processes_listed")
    if listed is None:
        reasons.append("monitor_unavailable:processes")
    elif not _integer(listed) or listed <= 0:
        reasons.append("monitor_invalid:processes")
    else:
        out["processes_listed"] = listed
    disk = reading.get("disk_free_bytes")
    if not isinstance(disk, dict) or not disk:
        reasons.append("monitor_unavailable:disk" if not disk else "monitor_invalid:disk")
    else:
        good = {}
        for path, value in disk.items():
            if value is None:
                reasons.append("monitor_unavailable:disk")
            elif not (isinstance(path, str) and _integer(value) and value >= 0):
                reasons.append("monitor_invalid:disk")
            else:
                good[path] = value
        out["disk_free_bytes"] = good
    load = reading.get("load_average_1m")
    if load is None:
        reasons.append("monitor_unavailable:load")
    elif not _finite(load) or load < 0:
        reasons.append("monitor_invalid:load")
    else:
        out["load_average_1m"] = load
    workloads = reading.get("foreign_workloads")
    if not isinstance(workloads, list) or not all(
        isinstance(w, dict) and isinstance(w.get("kind"), str) for w in workloads
    ):
        reasons.append("monitor_invalid:workloads")
    else:
        out["foreign_workloads"] = workloads
    return out, sorted(set(reasons))


def problems(reading: object, min_disk_gib: float = MIN_DISK_GIB) -> list[str]:
    """Stop reasons. Missing or invalid metrics fail closed with fixed reasons; free
    space is compared in exact bytes against the threshold."""
    metrics, out = validated(reading)
    level = metrics.get("pressure_level")
    if level is not None and level != NORMAL_PRESSURE:
        out.append(f"memory_pressure:{level}")
    threshold = min_disk_gib * 2**30
    for path, free in sorted(metrics.get("disk_free_bytes", {}).items()):
        if free < threshold:
            out.append(f"disk_below_{min_disk_gib:g}_gib:{Path(path).name}")
    out += sorted(
        {f"conflicting_workload:{w['kind']}" for w in metrics.get("foreign_workloads", [])}
    )
    return out


@dataclass
class Watchdog:
    """Samples every ``interval`` seconds; keeps every reading and the first breach.

    It fails closed. A reading that raises, or a malformed one, is itself a breach
    (``monitor_error:<type>``), and the sampling thread keeps running. A thread that
    does not stop within ``join_timeout`` is a breach too (``monitor_shutdown_failed``).
    """

    read: Callable[[], dict[str, Any]]
    interval: float = 10.0
    join_timeout: float = 30.0
    readings: list[dict[str, Any]] = field(default_factory=list)
    breach: list[str] = field(default_factory=list)
    _stop: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _thread: threading.Thread | None = None

    def _record(self, reading: object, found: list[str]) -> None:
        # Only validated metrics are kept, so bad values never reach records or summaries.
        metrics, _ = validated(reading)
        if isinstance(reading, dict):
            for key in ("time_unix", "error"):
                if key in reading:
                    metrics[key] = reading[key]
        with self._lock:
            self.readings.append(metrics | {"problems": found})
            if found and not self.breach:
                self.breach = list(found)

    def check(self) -> list[str]:
        try:
            reading = self.read()
            found = problems(reading)
        except Exception as error:  # noqa: BLE001 - an unreadable host is a breach.
            reading = {"time_unix": round(time.time()), "error": type(error).__name__}
            found = [f"monitor_error:{type(error).__name__}"]
        self._record(reading, found)
        return found

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            self.check()

    def __enter__(self) -> "Watchdog":
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        del exc
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.join_timeout)
            if self._thread.is_alive():
                with self._lock:
                    self.breach = [*self.breach, "monitor_shutdown_failed"]
