"""Fail-closed ownership of the Podman and kind resources a single run creates.

Every run gets unique names (cluster, node, network) and a ledger that records each
resource with its exact ID as soon as it exists. Teardown deletes only what the ledger
proves this run created. Nothing is force-removed, network and volume removal never use
``-f``, and dependents are checked first. If a listing fails or ownership cannot be
proven, nothing is deleted and a manual diagnostic is returned instead.

All container-engine calls go through a ``Runtime`` so the refusal paths can be tested
offline with fakes.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

PREFIX = "v002ops"
KIND_LABEL = "io.x-k8s.kind.cluster"
RUN_LABEL = f"{PREFIX}.run"
RUN_ID = re.compile(r"^r[0-9]{8}[0-9a-f]{4}$")
# Files a run writes into its own CA directories; only these are ever removed.
CA_FILES = ("ca.crt", "ca.key", "ca.srl", "ext.cnf", "issuer.crt", "issuer.csr", "issuer.key")


class Refused(RuntimeError):
    """Ownership or state could not be verified; nothing was changed."""


class Runtime(Protocol):
    def run(self, args: Sequence[str], timeout: float = 120) -> tuple[int, str, str]: ...


class SubprocessRuntime:
    def __init__(self, env: dict[str, str] | None = None) -> None:
        self.env = env

    def run(self, args: Sequence[str], timeout: float = 120) -> tuple[int, str, str]:
        try:
            proc = subprocess.run(
                list(args), capture_output=True, text=True, timeout=timeout, env=self.env
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return 125, "", f"{type(error).__name__}: {error}"
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


@dataclass(frozen=True)
class Names:
    run_id: str
    cluster: str
    node: str
    network: str
    run_dir: Path

    @property
    def kubeconfig(self) -> Path:
        return self.run_dir / "kubeconfig"

    @property
    def ledger_path(self) -> Path:
        return self.run_dir / "ledger.json"


def names(run_id: str, stage: Path) -> Names:
    if not RUN_ID.match(run_id):
        raise Refused(f"invalid run id {run_id!r}")
    cluster = f"{PREFIX}-{run_id}"
    return Names(
        run_id, cluster, f"{cluster}-control-plane", f"{cluster}-net", stage / "runs" / run_id
    )


@dataclass
class Ledger:
    run_id: str
    preflight_clean: bool = False
    network_id: str | None = None
    kind_attempted: bool = False
    cluster_captured: bool = False
    containers: dict[str, str] = field(default_factory=dict)  # id -> name
    volumes: list[str] = field(default_factory=list)
    kubeconfig: bool = False
    ca_dirs: list[str] = field(default_factory=list)  # names under run_dir/ca

    def save(self, n: Names) -> None:
        n.run_dir.mkdir(parents=True, exist_ok=True)
        tmp = n.ledger_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2))
        tmp.replace(n.ledger_path)

    @classmethod
    def load(cls, n: Names) -> Ledger:
        if not n.ledger_path.is_file():
            raise Refused(f"no ledger for run {n.run_id}; ownership unverifiable")
        data = json.loads(n.ledger_path.read_text())
        if data.get("run_id") != n.run_id:
            raise Refused("ledger run id mismatch")
        return cls(**data)


def _exists(rt: Runtime, kind: str, ref: str) -> bool:
    """True or False from `podman <kind> exists`; any other outcome is unknown."""
    rc, _, err = rt.run(["podman", kind, "exists", ref])
    if rc == 0:
        return True
    if rc == 1:
        return False
    raise Refused(f"cannot list {kind} {ref}: rc={rc} {err[-200:]}")


def _list(rt: Runtime, args: Sequence[str]) -> list[str]:
    rc, out, err = rt.run(args)
    if rc != 0:
        raise Refused(f"listing failed: {' '.join(args[:4])}: rc={rc} {err[-200:]}")
    return [line for line in out.splitlines() if line.strip()]


def _inspect(rt: Runtime, kind: str, ref: str) -> dict[str, Any]:
    rc, out, err = rt.run(["podman", kind, "inspect", ref])
    if rc != 0:
        raise Refused(f"cannot inspect {kind} {ref}: rc={rc} {err[-200:]}")
    data = json.loads(out)
    if not isinstance(data, list) or len(data) != 1:
        raise Refused(f"ambiguous {kind} {ref}")
    return data[0]


def _labels(obj: dict[str, Any]) -> dict[str, str]:
    return obj.get("Labels") or obj.get("labels") or (obj.get("Config") or {}).get("Labels") or {}


def _id(obj: dict[str, Any]) -> str:
    return obj.get("Id") or obj.get("id") or obj.get("ID") or ""


def _name(obj: dict[str, Any]) -> str:
    return (obj.get("Name") or obj.get("name") or "").lstrip("/")


def preflight(rt: Runtime, n: Names) -> Ledger:
    """Refuse when any name this run would use already exists or cannot be listed."""
    collisions = []
    if _exists(rt, "network", n.network):
        collisions.append(f"network {n.network}")
    if _exists(rt, "container", n.node):
        collisions.append(f"container {n.node}")
    if _list(
        rt,
        [
            "podman",
            "ps",
            "-a",
            "--filter",
            f"label={KIND_LABEL}={n.cluster}",
            "--format",
            "{{.ID}}",
        ],
    ):
        collisions.append(f"containers labelled {KIND_LABEL}={n.cluster}")
    if _list(
        rt,
        [
            "podman",
            "volume",
            "ls",
            "--filter",
            f"label={KIND_LABEL}={n.cluster}",
            "--format",
            "{{.Name}}",
        ],
    ):
        collisions.append(f"volumes labelled {KIND_LABEL}={n.cluster}")
    if n.run_dir.exists():
        collisions.append(f"run directory {n.run_dir.name}")
    if collisions:
        raise Refused("name collision, nothing created: " + "; ".join(collisions))
    ledger = Ledger(n.run_id, preflight_clean=True)
    ledger.save(n)
    return ledger


def record_network(rt: Runtime, n: Names, ledger: Ledger) -> None:
    net = _inspect(rt, "network", n.network)
    if _labels(net).get(RUN_LABEL) != n.run_id:
        raise Refused(f"network {n.network} lacks {RUN_LABEL}={n.run_id}")
    ledger.network_id = _id(net)
    ledger.save(n)


def record_cluster(rt: Runtime, n: Names, ledger: Ledger) -> None:
    """Capture the node container(s) and their named volumes once, right after `kind create`.

    Captures only containers carrying this run's unique kind label and the exact expected
    node name, and only when the preflight proved the names were free. Teardown never
    calls this: an ID that was not captured here is never adopted later.
    """
    if ledger.cluster_captured:
        raise Refused("cluster already captured; IDs are recorded only once")
    if not ledger.kind_attempted:
        raise Refused("kind create was not attempted by this run")
    ids = _list(
        rt,
        [
            "podman",
            "ps",
            "-a",
            "--filter",
            f"label={KIND_LABEL}={n.cluster}",
            "--format",
            "{{.ID}}",
        ],
    )
    for cid in ids:
        obj = _inspect(rt, "container", cid)
        if (
            not ledger.preflight_clean
            or _name(obj) != n.node
            or _labels(obj).get(KIND_LABEL) != n.cluster
        ):
            raise Refused(f"container {cid} ({_name(obj)}) is not this run's node")
        ledger.containers[_id(obj)] = _name(obj)
        for mount in obj.get("Mounts") or []:
            vol = mount.get("Name")
            if mount.get("Type") == "volume" and vol and vol not in ledger.volumes:
                ledger.volumes.append(vol)
    ledger.cluster_captured = True
    ledger.save(n)


def create_and_capture(rt: Runtime, n: Names, ledger: Ledger, create: Callable[[], object]) -> None:
    """Run `kind create`, then capture the node once. Setup fails unless it is captured.

    If create fails, a capture is still attempted so a partial node can be removed by
    its exact ID, and the create error propagates. If create succeeds but the capture is
    refused or finds no node, setup fails instead of continuing with an unverified node.
    """
    ledger.kind_attempted = True
    ledger.kubeconfig = True
    ledger.save(n)
    try:
        create()
    except BaseException:
        try:
            record_cluster(rt, n, ledger)
        except Refused:
            pass  # teardown refuses unrecorded leftovers
        raise
    record_cluster(rt, n, ledger)
    if not ledger.containers:
        raise Refused("kind create succeeded but no node was captured")


@dataclass
class Report:
    run_id: str
    removed: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    remaining: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    manual: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not (self.refused or self.remaining or self.unknown)

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "clean": self.clean}


def _manual(report: Report, n: Names, why: str) -> None:
    report.refused.append(why)
    report.manual.append(
        f"Inspect manually before removing anything: podman ps -a --filter "
        f"label={KIND_LABEL}={n.cluster}; podman network inspect {n.network}; "
        f"podman volume ls --filter label={KIND_LABEL}={n.cluster}"
    )


def teardown(rt: Runtime, n: Names) -> Report:
    report = Report(n.run_id)
    try:
        ledger = Ledger.load(n)
    except Refused as error:
        _manual(report, n, str(error))
        return report
    # Containers: the labelled set must be exactly what the ledger proves is ours.
    try:
        labelled = _list(
            rt,
            [
                "podman",
                "ps",
                "-a",
                "--no-trunc",
                "--filter",
                f"label={KIND_LABEL}={n.cluster}",
                "--format",
                "{{.ID}}",
            ],
        )
    except Refused as error:
        _manual(report, n, str(error))
        return report
    foreign = [c for c in labelled if c not in ledger.containers]
    if foreign:
        # Includes a replacement with the same name and label but a new ID, and a node
        # from a create whose capture never ran: never adopted, never deleted here.
        _manual(report, n, f"unrecorded containers with this run's label: {foreign}")
        return report
    for cid, cname in ledger.containers.items():
        try:
            if not _exists(rt, "container", cid):
                continue
            obj = _inspect(rt, "container", cid)
            if _id(obj) != cid or _name(obj) != cname or _labels(obj).get(KIND_LABEL) != n.cluster:
                raise Refused(f"container {cid} no longer matches the ledger")
        except Refused as error:
            _manual(report, n, str(error))
            return report
        for step in (["podman", "stop", "-t", "30", cid], ["podman", "rm", cid]):
            rc, _, err = rt.run(step, timeout=180)
            if rc != 0:
                _manual(report, n, f"{' '.join(step[:2])} {cid} failed: {err[-200:]}")
                return report
        report.removed.append(f"container {cname} {cid[:12]}")
    # Volumes: only recorded ones, labelled for this run, with no remaining users.
    for vol in ledger.volumes:
        try:
            if not _exists(rt, "volume", vol):
                continue
            obj = _inspect(rt, "volume", vol)
            users = _list(
                rt, ["podman", "ps", "-a", "--filter", f"volume={vol}", "--format", "{{.ID}}"]
            )
        except Refused as error:
            report.unknown.append(str(error))
            continue
        if _labels(obj).get(KIND_LABEL) != n.cluster:
            _manual(report, n, f"volume {vol} is not labelled for this run")
        elif users:
            _manual(report, n, f"volume {vol} still used by {users}")
        elif (rc := rt.run(["podman", "volume", "rm", vol])[0]) != 0:
            _manual(report, n, f"podman volume rm {vol} failed rc={rc}")
        else:
            report.removed.append(f"volume {vol}")
    # Network: exact ID, run label, no dependents, never forced.
    if ledger.network_id:
        nid = ledger.network_id
        try:
            if _exists(rt, "network", nid):
                obj = _inspect(rt, "network", nid)
                deps = _list(
                    rt,
                    [
                        "podman",
                        "ps",
                        "-a",
                        "--filter",
                        f"network={nid}",
                        "--format",
                        "{{.ID}} {{.Names}}",
                    ],
                )
                if (
                    _id(obj) != nid
                    or _name(obj) != n.network
                    or _labels(obj).get(RUN_LABEL) != n.run_id
                ):
                    _manual(report, n, f"network {nid[:12]} no longer matches the ledger")
                elif deps:
                    _manual(report, n, f"network {n.network} has dependents {deps}")
                elif (rc := rt.run(["podman", "network", "rm", nid])[0]) != 0:
                    _manual(report, n, f"podman network rm {nid[:12]} failed rc={rc}")
                else:
                    report.removed.append(f"network {n.network} {nid[:12]}")
        except Refused as error:
            report.unknown.append(str(error))
    # Private files of this run only.
    if n.kubeconfig.is_file():
        n.kubeconfig.unlink()
        report.removed.append("private kubeconfig")
    report.removed += remove_ca_material(n, ledger)
    _verify(rt, n, ledger, report)
    return report


def remove_ca_material(n: Names, ledger: Ledger) -> list[str]:
    """Delete only the known files in this run's own CA directories, then the empty dirs."""
    removed = []
    for name in ledger.ca_dirs:
        d = (n.run_dir / "ca" / name).resolve()
        if d.parent != (n.run_dir / "ca").resolve() or not d.is_dir():
            continue
        for fname in CA_FILES:
            f = d / fname
            if f.is_file() and not f.is_symlink():
                f.unlink()
                removed.append(f"ca/{name}/{fname}")
        if not any(d.iterdir()):
            d.rmdir()
    return removed


def _verify(rt: Runtime, n: Names, ledger: Ledger, report: Report) -> None:
    checks = (
        [("container", c) for c in ledger.containers]
        + [("volume", v) for v in ledger.volumes]
        + ([("network", ledger.network_id)] if ledger.network_id else [])
    )
    for kind, ref in checks:
        try:
            if _exists(rt, kind, ref):
                report.remaining.append(f"{kind} {ref[:24]}")
        except Refused as error:
            report.unknown.append(str(error))
    try:
        if _list(
            rt,
            [
                "podman",
                "ps",
                "-a",
                "--filter",
                f"label={KIND_LABEL}={n.cluster}",
                "--format",
                "{{.ID}}",
            ],
        ):
            report.remaining.append(f"containers labelled {n.cluster}")
    except Refused as error:
        report.unknown.append(str(error))
    if n.kubeconfig.exists():
        report.remaining.append("private kubeconfig")
    # By name and label too: covers resources created but never recorded (for example
    # when record_network failed). Reported for manual review, never deleted here.
    try:
        if _exists(rt, "network", n.network):
            report.remaining.append(f"network {n.network}")
            if not ledger.network_id:
                _manual(report, n, f"unrecorded network {n.network} left for manual review")
    except Refused as error:
        report.unknown.append(str(error))
    try:
        vols = _list(
            rt,
            [
                "podman",
                "volume",
                "ls",
                "--filter",
                f"label={KIND_LABEL}={n.cluster}",
                "--format",
                "{{.Name}}",
            ],
        )
        if vols:
            report.remaining.append(f"volumes labelled {n.cluster}: {vols}")
            unrecorded = [v for v in vols if v not in ledger.volumes]
            if unrecorded:
                _manual(report, n, f"unrecorded volumes {unrecorded} left for manual review")
    except Refused as error:
        report.unknown.append(str(error))
