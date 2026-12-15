"""Teardown safety for the #50 cluster trial, kept free of cluster calls for offline tests.

Every cleanup phase runs even when an earlier one fails or the operator interrupts
again: signals are recorded instead of raised while teardown runs, and each phase's
failure is recorded and does not stop the next one. A node found after an interrupted
creation is adopted only if it is provably this run's: the run's kind label and the
run's recorded network, and nothing else.
"""

import signal
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

TEARDOWN_SIGNALS = (signal.SIGINT, signal.SIGTERM)


@contextmanager
def deferred_signals(received: list[int]) -> Iterator[None]:
    """Record SIGINT/SIGTERM instead of raising until the block ends."""

    def record(signum: int, _frame: object) -> None:
        received.append(signum)

    previous = {s: signal.signal(s, record) for s in TEARDOWN_SIGNALS}
    try:
        yield
    finally:
        for s, handler in previous.items():
            signal.signal(s, handler)


def run_phases(
    phases: list[tuple[str, Callable[[], Any]]], report: dict[str, Any]
) -> dict[str, str]:
    """Run every phase in order; record each result under its name and each failure.

    Returns the failures by phase name. ``BaseException`` is caught on purpose: an
    interrupt or exit raised inside one phase must not skip the phases after it.
    """

    failures: dict[str, str] = {}
    for name, phase in phases:
        try:
            result = phase()
        except BaseException as failure:  # noqa: BLE001 - every later phase must still run.
            failures[name] = f"{type(failure).__name__}: {failure}"[:200]
            continue
        if result is not None:
            report[name] = result
    return failures


def adoptable(info: Mapping[str, Any], name: str, network_id: str | None) -> bool:
    """Whether an inspected container is this run's kind node and only that.

    It must carry the run's kind cluster label and be attached to exactly the run's
    network, identified by the network ID recorded at creation. A container with the
    same label on another network, or on a network of the same name with another ID
    (a replacement), is never adopted.
    """

    if network_id is None:
        return False
    labels = (info.get("Config") or {}).get("Labels") or {}
    if labels.get("io.x-k8s.kind.cluster") != name:
        return False
    networks = (info.get("NetworkSettings") or {}).get("Networks") or {}
    if set(networks) != {name}:
        return False
    attached = networks[name] or {}
    return attached.get("NetworkID") == network_id
