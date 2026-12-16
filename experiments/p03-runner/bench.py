"""Measure both runners on the same cases: conformance, startup, warm cost and peak memory.

Usage: python bench.py --python PYTHON --rust BINARY --out RESULT.json [--rounds N]
Times are wall-clock on an otherwise unmeasured host; they exclude model and browser time.
"""

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = sorted([*HERE.glob("cases/valid/*.json"), *HERE.glob("cases/invalid/*.json")])
STARTUP_CASE = HERE / "cases/valid/shop-complete.json"
WARM_CASES = {
    "valid_longest": HERE / "cases/valid/shop-lost-ack-committed.json",
    "invalid_late": HERE / "cases/invalid/case-mismatch.json",
}
WARM_REPEAT = 2_000


def peak_rss_bytes(usage: object) -> int:
    value = getattr(usage, "ru_maxrss")  # noqa: B009 - resource usage field
    return int(value) if sys.platform == "darwin" else int(value) * 1024


def execute(command: list[str]) -> tuple[int, bytes, float, int]:
    """Run once; return exit code, stdout, wall seconds and the child's peak RSS."""
    with tempfile.TemporaryFile() as out:
        start = time.perf_counter()
        process = subprocess.Popen(command, stdout=out, stderr=subprocess.DEVNULL)
        _, status, usage = os.wait4(process.pid, 0)
        elapsed = time.perf_counter() - start
        process.returncode = os.waitstatus_to_exitcode(status)
        out.seek(0)
        return process.returncode, out.read(), elapsed, peak_rss_bytes(usage)


def conformance(runners: dict[str, list[str]], extra: list[Path]) -> dict[str, object]:
    differences = []
    for path in [*CASES, *extra]:
        results = {name: execute([*command, str(path)])[:2] for name, command in runners.items()}
        if len(set(results.values())) != 1:
            differences.append(path.name)
    return {"cases": len(CASES) + len(extra), "differences": differences}


def summary(samples: list[float], scale: float) -> dict[str, float]:
    ordered = sorted(samples)
    return {
        "median": round(statistics.median(ordered) * scale, 3),
        "p90": round(ordered[int(0.9 * (len(ordered) - 1))] * scale, 3),
        "min": round(ordered[0] * scale, 3),
    }


def startup(command: list[str], rounds: int) -> dict[str, object]:
    runs = [execute([*command, str(STARTUP_CASE)]) for _ in range(rounds)]
    return {
        "wall_ms": summary([r[2] for r in runs], 1e3),
        "peak_rss_kib": max(r[3] for r in runs) // 1024,
    }


def warm(command: list[str], case: Path, rounds: int) -> dict[str, object]:
    per_iteration, rss = [], []
    for _ in range(rounds):
        single = execute([*command, "--repeat", "1", str(case)])
        repeated = execute([*command, "--repeat", str(WARM_REPEAT), str(case)])
        assert single[:2] == repeated[:2], "warm output drifted"
        per_iteration.append((repeated[2] - single[2]) / (WARM_REPEAT - 1))
        rss.append(repeated[3])
    median = statistics.median(per_iteration)
    return {
        "repeat": WARM_REPEAT,
        "per_iteration_us": summary(per_iteration, 1e6),
        "iterations_per_second": round(1 / median) if median > 0 else None,
        "peak_rss_kib": max(rss) // 1024,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", required=True)
    parser.add_argument("--rust", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--rounds", type=int, default=31)
    args = parser.parse_args()
    runners = {
        "python": [args.python, "-E", "-s", str(HERE / "python/run_replay.py")],
        "rust": [args.rust],
    }
    with tempfile.TemporaryDirectory() as directory:
        oversized = Path(directory) / "too-large.json"
        oversized.write_bytes(STARTUP_CASE.read_bytes() + b" " * 65_536)
        result: dict[str, object] = {"conformance": conformance(runners, [oversized])}
    baselines = {
        "python": [args.python, "-E", "-s", "-c", "pass"],
        "rust": ["/usr/bin/true"],
    }
    rounds = args.rounds
    for name, command in runners.items():
        floor = [execute(baselines[name])[2] for _ in range(rounds)]
        result[name] = {
            "process_floor_wall_ms": summary(floor, 1e3),
            "startup": startup(command, rounds),
            "warm": {
                label: warm(command, case, max(5, rounds // 6))
                for label, case in WARM_CASES.items()
            },
        }
    result["host"] = {
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "cpus": os.cpu_count(),
        "python": platform.python_version(),
        "rounds": rounds,
    }
    Path(args.out).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
