"""Run the #84 V005 trial offline and print sanitized evidence as JSON.

    uv run --frozen python run.py > evidence/<name>.json

The run opens no sockets: connect and name resolution are replaced by a guard that
records and refuses every attempt, while OTEL_* variables point at a reserved
documentation address (RFC 5737) to show they enable nothing.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import importlib.metadata
import json
import os
import platform
import socket
import statistics
import sys
import time
import tracemalloc
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from correlation import (
    MARKERS,
    MAX_METRIC_SERIES,
    Case,
    Instruction,
    Product,
    ReferenceLog,
    Start,
    compare,
    reference,
    scan,
    script,
)
from otel_sink import (
    Mode,
    Sink,
    default_exception_capture,
    environment_controls,
    sdk_log_capture,
)

HERE = Path(__file__).resolve().parent
EXPORT_ENV = {
    "OTEL_TRACES_EXPORTER": "otlp",
    "OTEL_METRICS_EXPORTER": "otlp",
    "OTEL_LOGS_EXPORTER": "otlp",
    "OTEL_EXPORTER_OTLP_ENDPOINT": "http://192.0.2.10:4318",
    "OTEL_TRACES_SAMPLER": "always_off",
    "OTEL_RESOURCE_ATTRIBUTES": f"host.name={MARKERS['operator_environment']}",
}


class Egress:
    def __init__(self) -> None:
        self.attempts = 0


@contextmanager
def no_egress() -> Iterator[Egress]:
    """Refuse and count socket connects and DNS lookups; set export-enabling variables."""
    egress = Egress()
    saved = (socket.socket.connect, socket.create_connection, socket.getaddrinfo)
    saved_env = {key: os.environ.get(key) for key in EXPORT_ENV}

    def refuse(*_args: object, **_kwargs: object) -> None:
        egress.attempts += 1
        raise OSError("egress refused by the P03 trial guard")

    socket.socket.connect = refuse  # type: ignore[method-assign]
    socket.create_connection = refuse  # type: ignore[assignment]
    socket.getaddrinfo = refuse  # type: ignore[assignment]
    os.environ.update(EXPORT_ENV)
    try:
        yield egress
    finally:
        socket.socket.connect, socket.create_connection, socket.getaddrinfo = saved
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def run_id_of(instructions: list[Instruction]) -> str:
    first = instructions[0]
    assert isinstance(first, Start)
    return first.envelope.run_id


def cases() -> dict[str, object]:
    out: dict[str, object] = {}
    for mode in Mode:
        per_case: dict[str, object] = {}
        for case in Case:
            for product in Product:
                instructions = script(case, product)
                sink = Sink(mode)
                with sdk_log_capture() as logs:
                    sink.apply(instructions)
                comparison = compare(reference(instructions), sink.observed())
                per_case[f"{case}/{product}"] = {
                    "comparison": comparison.as_dict(),
                    "separation": sink.target_join(),
                    "markers": scan([*sink.exported_text(), *logs]),
                    "rejected_attribute_keys": sink.rejections.total(),
                    "sdk_log_messages": len(logs),
                }
                sink.shutdown()
        out[mode] = per_case
    return out


def env_controls() -> dict[str, object]:
    controls = environment_controls()
    resource_text = controls.pop("default_resource_text")
    assert isinstance(resource_text, str)
    controls["default_resource_markers"] = scan([resource_text])
    return controls


def cardinality(missions: int) -> dict[str, object]:
    out: dict[str, object] = {"missions": missions, "allowlisted_bound": MAX_METRIC_SERIES}
    for mode in Mode:
        sink = Sink(mode)
        for seq in range(missions):
            product = list(Product)[seq % len(Product)]
            sink.apply(script(Case.SUCCESS, product, seq))
            sink.reset()
        out[f"{mode}_series"] = sink.metric_series()
        sink.shutdown()
    return out


Workload = Callable[[list[Instruction]], object]


def overhead(missions: int, rounds: int) -> dict[str, object]:
    streams = [
        script(list(Case)[i % len(Case)], list(Product)[i % len(Product)], i)
        for i in range(missions)
    ]
    steps = sum(1 for stream in streams for item in stream if isinstance(item, Start))

    def baseline(stream: list[Instruction]) -> object:
        return len(stream)

    def reference_only(stream: list[Instruction]) -> object:
        log = ReferenceLog()
        log.apply(stream, run_id_of(stream))
        return log

    sinks = {mode: Sink(mode) for mode in Mode}

    def otel(mode: Mode) -> Workload:
        def apply(stream: list[Instruction]) -> object:
            sinks[mode].apply(stream)
            return None

        return apply

    workloads: dict[str, Workload] = {
        "no_telemetry": baseline,
        "reference_log": reference_only,
        "otel_allowlisted": otel(Mode.ALLOWLISTED),
        "otel_naive": otel(Mode.NAIVE),
    }
    result: dict[str, object] = {"missions": missions, "steps": steps, "rounds": rounds}
    for name, work in workloads.items():
        samples = []
        for _ in range(rounds):
            for sink in sinks.values():
                sink.reset()
            gc.collect()
            began = time.perf_counter_ns()
            for stream in streams:
                work(stream)
            samples.append(time.perf_counter_ns() - began)
        median = statistics.median(samples)
        result[name] = {
            "median_us_per_mission": round(median / missions / 1000, 2),
            "median_us_per_step": round(median / steps / 1000, 2),
            "spread_us_per_step": round((max(samples) - min(samples)) / steps / 1000, 2),
        }
    for mode, sink in sinks.items():
        sink.reset()
        gc.collect()
        tracemalloc.start()
        for stream in streams:
            sink.apply(stream)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        result[f"otel_{mode}_peak_kib_retained_in_memory_sink"] = round(peak / 1024)
        sink.shutdown()
    return result


def _installed(name: str) -> bool:
    try:
        importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError:
        return False
    return True


def versions() -> dict[str, object]:
    packages = ["opentelemetry-api", "opentelemetry-sdk", "opentelemetry-semantic-conventions"]
    absent = [
        "opentelemetry-exporter-otlp",
        "opentelemetry-exporter-otlp-proto-http",
        "opentelemetry-exporter-otlp-proto-grpc",
        "opentelemetry-distro",
        "opentelemetry-instrumentation",
    ]
    return {
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "system": platform.system(),
        "machine": platform.machine(),
        "packages": {name: importlib.metadata.version(name) for name in packages},
        "export_distributions_installed": [name for name in absent if _installed(name)],
        "uv_lock_sha256": hashlib.sha256((HERE / "uv.lock").read_bytes()).hexdigest(),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--missions", type=int, default=400)
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--revision", default="unrecorded")
    args = parser.parse_args()
    with no_egress() as egress:
        evidence: dict[str, object] = {
            "schema": "p03.telemetry.evidence.v1",
            "experiment": "V005 #84 local OpenTelemetry sink vs reference correlation",
            "recorded_on": datetime.now(UTC).date().isoformat(),
            "revision": args.revision,
            "environment": versions(),
            "export": {
                "configured_exporters": ["in-memory"],
                "environment_set": sorted(EXPORT_ENV),
            },
            "cases": cases(),
            "default_exception_capture": scan(
                [default_exception_capture(f"timeout {MARKERS['credential']}")]
            ),
            "environment_controls": env_controls(),
            "cardinality": cardinality(args.missions),
            "overhead": overhead(args.missions, args.rounds),
        }
        evidence["egress_attempts"] = egress.attempts
    text = json.dumps(evidence, indent=2, sort_keys=True)
    if any(marker in text for marker in MARKERS.values()):
        sys.exit("evidence contains a synthetic marker")
    print(text)


if __name__ == "__main__":
    main()
