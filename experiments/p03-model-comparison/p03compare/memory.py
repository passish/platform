"""Host memory sampling, the pre-load gate and the in-run stop rules.

Parsing and decisions are pure functions over text and samples, so they are tested
offline. Sampling only reads system counters (`vm_stat`, `sysctl`, `top`, `ps`) and
changes nothing on the host. Thresholds come from `thresholds.json`, fixed before any
measurement of the large model.
"""

import json
import re
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

GIB = 2**30
MIB = 2**20
INFERENCE_PATTERN = re.compile(
    r"mlx_lm|mlx-lm|omlx|ollama|llama-server|llama\.cpp|llamafile|vllm|lm ?studio|lms ",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Sample:
    t: float
    pressure_level: int
    page_size: int
    free: int
    inactive: int
    speculative: int
    purgeable: int
    wired: int
    compressor: int
    swap_used_mib: float
    disk_free_gib: float
    own_footprint_mib: float | None = None
    foreign_inference: tuple[str, ...] = field(default_factory=tuple)

    def gib(self, pages: int) -> float:
        return pages * self.page_size / GIB

    @property
    def reclaimable_gib(self) -> float:
        """Memory obtainable without compressing or swapping anonymous pages."""
        return self.gib(self.free + self.inactive + self.speculative + self.purgeable)

    @property
    def immediate_gib(self) -> float:
        return self.gib(self.free + self.speculative)

    def public(self) -> dict[str, Any]:
        """Aggregate counters only: no process names, paths or command lines."""
        out = asdict(self)
        out["foreign_inference"] = len(self.foreign_inference)
        out["reclaimable_gib"] = round(self.reclaimable_gib, 2)
        out["wired_gib"] = round(self.gib(self.wired), 2)
        out["compressor_gib"] = round(self.gib(self.compressor), 2)
        return out


def parse_vm_stat(text: str) -> dict[str, int]:
    size = re.search(r"page size of (\d+) bytes", text)
    if size is None:
        raise ValueError("vm_stat: no page size")
    out = {"page_size": int(size.group(1))}
    names = {
        "Pages free": "free",
        "Pages inactive": "inactive",
        "Pages speculative": "speculative",
        "Pages purgeable": "purgeable",
        "Pages wired down": "wired",
        "Pages occupied by compressor": "compressor",
    }
    for line in text.splitlines():
        key, _, value = line.partition(":")
        if key.strip() in names:
            out[names[key.strip()]] = int(value.strip().rstrip("."))
    missing = set(names.values()) - set(out)
    if missing:
        raise ValueError(f"vm_stat: missing {sorted(missing)}")
    return out


def parse_swap_used_mib(text: str) -> float:
    match = re.search(r"used = ([\d.]+)([MG])", text)
    if match is None:
        raise ValueError("swapusage: unreadable")
    value = float(match.group(1))
    return value * 1024 if match.group(2) == "G" else value


def parse_top_mem(value: str) -> float:
    """`top` MEM column (physical footprint, includes GPU buffers) → MiB."""
    match = re.fullmatch(r"([\d.]+)([BKMG])[+-]?", value.strip())
    if match is None:
        raise ValueError(f"top: unreadable memory {value!r}")
    scale = {"B": 1 / MIB, "K": 1 / 1024, "M": 1.0, "G": 1024.0}[match.group(2)]
    return float(match.group(1)) * scale


def parse_top(text: str) -> dict[int, float]:
    """`top -l 1 -stats pid,mem` → {pid: MiB}. Header and summary lines are skipped."""
    out: dict[int, float] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].isdigit():
            try:
                out[int(parts[0])] = parse_top_mem(parts[1])
            except ValueError:
                continue
    return out


def foreign_inference(
    footprints: dict[int, float], commands: dict[int, str], own: set[int], threshold_mib: float
) -> tuple[str, ...]:
    """Inference-like processes that are not ours and hold at least `threshold_mib`."""
    found = []
    for pid, mib in footprints.items():
        if pid in own or mib < threshold_mib:
            continue
        command = commands.get(pid, "")
        if INFERENCE_PATTERN.search(command):
            found.append(f"{pid}:{round(mib)}MiB")
    return tuple(sorted(found))


def _run(*argv: str) -> str:
    return subprocess.run(argv, capture_output=True, text=True, timeout=30, check=True).stdout  # noqa: S603


def commands_by_pid() -> dict[int, str]:
    out = {}
    for line in _run("/bin/ps", "-axo", "pid=,command=").splitlines():
        pid, _, command = line.strip().partition(" ")
        if pid.isdigit():
            out[int(pid)] = command
    return out


def sample(
    own: set[int], foreign_threshold_mib: float, disk: Path | None = None, *, top: bool = True
) -> Sample:
    vm = parse_vm_stat(_run("/usr/bin/vm_stat"))
    level = int(_run("/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level").strip())
    swap = parse_swap_used_mib(_run("/usr/sbin/sysctl", "vm.swapusage"))
    footprints = parse_top(_run("/usr/bin/top", "-l", "1", "-stats", "pid,mem")) if top else {}
    own_mib = sum(footprints.get(pid, 0.0) for pid in own) if own and top else None
    foreign = (
        foreign_inference(footprints, commands_by_pid(), own, foreign_threshold_mib) if top else ()
    )
    return Sample(
        t=time.time(),
        pressure_level=level,
        disk_free_gib=round(shutil.disk_usage(disk or Path.home()).free / GIB, 1),
        swap_used_mib=swap,
        own_footprint_mib=own_mib,
        foreign_inference=foreign,
        **vm,
    )


def load_thresholds(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text())
    if data.get("schema") != "p03-model-comparison-guard/1":
        raise ValueError("unknown thresholds schema")
    return data


def preload_gate(
    s: Sample, weights_gib: float, working_set_gib: float, thresholds: dict[str, Any]
) -> list[str]:
    """Reasons not to load. Empty means the gate passed."""
    p = thresholds["preload"]
    failures = []
    if s.pressure_level != p["require_pressure_level"]:
        failures.append(f"pressure_level:{s.pressure_level}")
    need = weights_gib + p["reclaimable_headroom_gib"]
    if s.reclaimable_gib < need:
        failures.append(f"reclaimable:{s.reclaimable_gib:.2f}<{need:.2f}GiB")
    limit = p["max_weights_fraction_of_recommended_working_set"] * working_set_gib
    if weights_gib > limit:
        failures.append(f"working_set:{weights_gib:.2f}>{limit:.2f}GiB")
    if s.disk_free_gib < p["min_disk_free_gib"]:
        failures.append(f"disk:{s.disk_free_gib}<{p['min_disk_free_gib']}GiB")
    if s.foreign_inference:
        failures.append(f"foreign_inference:{len(s.foreign_inference)}")
    return failures


class Monitor:
    """Feed samples in time order; returns the first stop reason, then keeps returning it."""

    def __init__(self, baseline: Sample, thresholds: dict[str, Any]) -> None:
        self.baseline = baseline
        self.m = thresholds["monitor"]
        self.warn_since: float | None = None
        self.starve_since: float | None = None
        self.stopped: str | None = None
        self.peak = {"pressure_level": baseline.pressure_level, "swap_growth_mib": 0.0}

    def feed(self, s: Sample) -> str | None:
        if self.stopped:
            return self.stopped
        m = self.m
        growth = s.swap_used_mib - self.baseline.swap_used_mib
        self.peak["pressure_level"] = max(self.peak["pressure_level"], s.pressure_level)
        self.peak["swap_growth_mib"] = max(self.peak["swap_growth_mib"], growth)
        if s.pressure_level >= m["critical_pressure_level"]:
            self.stopped = "pressure_critical"
        elif growth >= m["swap_growth_limit_gib"] * 1024:
            self.stopped = "swap_growth"
        elif s.disk_free_gib < m["min_disk_free_gib"]:
            self.stopped = "disk_floor"
        elif s.foreign_inference:
            self.stopped = "overlapping_inference"
        if self.stopped:
            return self.stopped
        if s.pressure_level >= m["warn_pressure_level"]:
            self.warn_since = self.warn_since if self.warn_since is not None else s.t
            if s.t - self.warn_since >= m["warn_sustained_s"]:
                self.stopped = "pressure_sustained"
        else:
            self.warn_since = None
        if s.gib(s.free + s.speculative + s.inactive) < m["starvation_floor_gib"]:
            self.starve_since = self.starve_since if self.starve_since is not None else s.t
            if s.t - self.starve_since >= m["starvation_sustained_s"]:
                self.stopped = self.stopped or "starvation"
        else:
            self.starve_since = None
        return self.stopped
