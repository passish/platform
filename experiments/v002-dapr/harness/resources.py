"""Run-scoped Podman resource ownership for the V002 harness.

A resource belongs to a run only if BOTH its ``v002dapr.run`` label equals the run ID
AND its name starts with ``v002dapr-<run-id>-``. Anything else, including resources
carrying the label for another run or this run's label with an unexpected name, is
foreign and is never touched. Listing or removal failures are raised or reported, never
treated as "nothing there".
"""

import json
import re
import signal
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

PREFIX = "v002dapr"
LABEL = f"{PREFIX}.run"
RUN_ID = re.compile(r"r[0-9]{8}[0-9a-f]{4}")
KINDS = ("pod", "container", "volume", "network")

Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]


class ResourceError(RuntimeError):
    """A listing, preflight or removal step could not be completed safely."""


def podman_runner(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["podman", *args], capture_output=True, text=True, timeout=120)


def validate_run_id(run_id: str) -> str:
    if not RUN_ID.fullmatch(run_id):
        raise ResourceError(f"invalid run id {run_id!r}; expected r<8 digits><4 hex>")
    return run_id


def name_prefix(run_id: str) -> str:
    return f"{PREFIX}-{validate_run_id(run_id)}-"


@dataclass(frozen=True)
class Resource:
    kind: str
    ident: str
    name: str
    label: str | None
    infra: bool = False


def _list_args(kind: str, run_id: str) -> list[str]:
    flt = ["--filter", f"label={LABEL}={run_id}", "--format", "json"]
    return {
        "pod": ["pod", "ps", *flt],
        "container": ["ps", "-a", *flt],
        "volume": ["volume", "ls", *flt],
        "network": ["network", "ls", *flt],
    }[kind]


def _parse(kind: str, item: dict[str, Any]) -> Resource:
    labels = item.get("Labels") or item.get("labels") or {}
    if kind == "container":
        names = item.get("Names") or []
        name = names[0] if names else ""
        ident = item.get("Id") or item.get("ID") or name
        return Resource(kind, str(ident), str(name), labels.get(LABEL), bool(item.get("IsInfra")))
    elif kind == "network":
        name = item.get("name") or item.get("Name") or ""
        ident = item.get("id") or item.get("Id") or name
    else:
        name = item.get("Name") or item.get("name") or ""
        ident = item.get("Id") or item.get("ID") or name
    return Resource(kind, str(ident), str(name), labels.get(LABEL))


def inventory(run_id: str, runner: Runner = podman_runner) -> dict[str, list[Resource]]:
    """List resources labelled for this run; split into owned and suspicious.

    Raises ResourceError if any listing fails, so callers never mistake an error for an
    empty result.
    """
    prefix = name_prefix(run_id)
    owned: list[Resource] = []
    suspicious: list[Resource] = []
    for kind in KINDS:
        proc = runner(_list_args(kind, run_id))
        if proc.returncode != 0:
            raise ResourceError(f"listing {kind}s failed: {proc.stderr.strip()[:300]}")
        try:
            items = json.loads(proc.stdout or "[]") or []
        except json.JSONDecodeError as error:
            raise ResourceError(f"listing {kind}s returned invalid JSON: {error}") from error
        for item in items:
            res = _parse(kind, item)
            if res.label == run_id and res.name.startswith(prefix):
                owned.append(res)
            else:
                suspicious.append(res)
    return {"owned": owned, "suspicious": suspicious}


def name_taken(name: str, runner: Runner = podman_runner) -> bool:
    """True if any pod, container, volume or network already uses this exact name."""
    checks = (
        ["pod", "exists", name],
        ["container", "exists", name],
        ["volume", "exists", name],
        ["network", "exists", name],
    )
    for args in checks:
        proc = runner(args)
        if proc.returncode == 0:
            return True
        if proc.returncode != 1:
            raise ResourceError(f"{' '.join(args[:2])} failed: {proc.stderr.strip()[:300]}")
    return False


def preflight(run_id: str, names: list[str], runner: Runner = podman_runner) -> None:
    """Fail closed before creating anything if the run's label or any name is in use."""
    prefix = name_prefix(run_id)
    found = inventory(run_id, runner)
    if found["owned"] or found["suspicious"]:
        raise ResourceError(f"run {run_id} already has labelled resources; refusing to start")
    for name in names:
        if not name.startswith(prefix):
            raise ResourceError(f"name {name!r} is outside run prefix {prefix!r}")
        if name_taken(name, runner):
            raise ResourceError(f"name {name!r} already exists; refusing to start")


@contextmanager
def _uninterruptible() -> Iterator[None]:
    """Defer SIGINT/SIGTERM while removing resources so teardown is not cut short."""
    previous = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    pending: list[int] = []
    for sig in previous:
        signal.signal(sig, lambda signum, _frame: pending.append(signum))
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        if pending:
            signal.raise_signal(pending[0])


def _pod_members(ident: str, runner: Runner) -> list[str]:
    proc = runner(["pod", "inspect", ident, "--format", "json"])
    if proc.returncode != 0:
        raise ResourceError(f"pod inspect {ident} failed: {proc.stderr.strip()[:300]}")
    data = json.loads(proc.stdout or "{}")
    data = data[0] if isinstance(data, list) else data
    return [str(c.get("Id") or c.get("id")) for c in data.get("Containers") or []]


def _remove(args: list[str], res: Resource, runner: Runner, report: dict[str, Any]) -> bool:
    proc = runner(args)
    if proc.returncode == 0 or "no such" in proc.stderr.lower():
        report["removed"].append(f"{res.kind}:{res.name}")
        return True
    report["errors"].append(f"{res.kind}:{res.name}: {proc.stderr.strip()[:300]}")
    return False


def teardown(run_id: str, runner: Runner = podman_runner) -> dict[str, Any]:
    """Remove only this run's owned resources and report what happened.

    Order: owned non-infra containers (dependents first, several passes), then pods whose
    members are all owned, then volumes and networks WITHOUT ``-f`` so that anything
    foreign still attached makes removal fail visibly instead of being deleted with it.
    ``ok`` is False if listing failed, any removal failed, labelled resources with
    unexpected names exist, or owned resources remain afterwards.
    """
    report: dict[str, Any] = {"run_id": run_id, "removed": [], "errors": [], "skipped": []}
    try:
        with _uninterruptible():
            found = inventory(run_id, runner)
            report["skipped"] = [vars(r) for r in found["suspicious"]]
            owned = found["owned"]
            owned_ids = {r.ident for r in owned}
            pending = [r for r in owned if r.kind == "container" and not r.infra]
            for _ in range(4):  # capture containers share a target's namespace
                retry = []
                for res in pending:
                    proc = runner(["rm", "-f", "-t", "0", res.ident])
                    if proc.returncode == 0 or "no such" in proc.stderr.lower():
                        report["removed"].append(f"container:{res.name}")
                    elif "dependent containers" in proc.stderr:
                        retry.append(res)
                    else:
                        report["errors"].append(
                            f"container:{res.name}: {proc.stderr.strip()[:300]}"
                        )
                pending = retry
                if not pending:
                    break
            report["errors"] += [f"container:{r.name}: dependents remain" for r in pending]
            for res in (r for r in owned if r.kind == "pod"):
                foreign = [m for m in _pod_members(res.ident, runner) if m not in owned_ids]
                if foreign:
                    report["errors"].append(f"pod:{res.name}: foreign members {foreign}; kept")
                    continue
                _remove(["pod", "rm", "-f", "-t", "0", res.ident], res, runner, report)
            for res in (r for r in owned if r.kind == "volume"):
                _remove(["volume", "rm", res.ident], res, runner, report)
            for res in (r for r in owned if r.kind == "network"):
                _remove(["network", "rm", res.ident], res, runner, report)
            after = inventory(run_id, runner)
            report["remaining"] = [f"{r.kind}:{r.name}" for r in after["owned"]]
    except ResourceError as error:
        report["errors"].append(str(error))
        report.setdefault("remaining", None)
    report["ok"] = not report["errors"] and not report["skipped"] and report["remaining"] == []
    return report
