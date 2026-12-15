"""Offline tests for the harness's scratch and resource ownership. No Podman is run."""

import importlib.util
import json
import os
import secrets
import stat
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

HARNESS = Path(__file__).resolve().parents[1] / "harness"
spec = importlib.util.spec_from_file_location("p45_run", HARNESS / "run.py")
assert spec is not None and spec.loader is not None
harness = importlib.util.module_from_spec(spec)
sys.modules["p45_run"] = harness
spec.loader.exec_module(harness)

# The harness module is loaded from its path, so its ``Run`` class has no static type here.
type HarnessRun = Any

SENTINELS = (
    "runtime.dsn",
    "target.dsn",
    "components/statestore.yaml",
    "crash.marker",
    "hold.marker",
    "hold.reached",
    "worker.log",
)


def done(stdout: str = "", code: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["podman"], code, stdout, "fake failure" if code else "")


def option(args: tuple[str, ...], name: str) -> str:
    return args[args.index(name) + 1]


def run_filter(args: tuple[str, ...]) -> str:
    """The run ID of ``--filter label=p45dapr.run=<run-id>``."""
    prefix = f"label={harness.LABEL}="
    value = option(args, "--filter")
    assert value.startswith(prefix), value
    return value[len(prefix) :]


class FakePodman:
    """A minimal in-memory Podman: pods, containers, labels and injected failures."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.images = {name: expected + "f" * 52 for name, (_, expected) in harness.IMAGES.items()}
        self.pods: dict[str, dict[str, str]] = {}
        self.containers: dict[str, dict[str, str]] = {}
        self.fail: set[str] = set()
        self.pod_exists_status: int | None = None

    def new_id(self) -> str:
        return secrets.token_hex(32)

    def add_pod(self, name: str, label: str) -> str:
        pod_id, infra = self.new_id(), self.new_id()
        self.pods[pod_id] = {"name": name, "label": label, "infra": infra}
        self.containers[infra] = {"name": pod_id[:12] + "-infra", "label": "", "pod": pod_id}
        return pod_id

    def add_container(self, name: str, label: str, pod: str) -> str:
        cid = self.new_id()
        self.containers[cid] = {"name": name, "label": label, "pod": pod}
        return cid

    def labelled(self, label: str) -> list[str]:
        return [c for c, v in self.containers.items() if v["label"] == label]

    def __call__(self, *args: str) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        head = " ".join(args[:2])
        if head in self.fail or args[0] in self.fail:
            return done(code=125)
        if args[:2] == ("image", "inspect"):
            name = next(n for n, (image, _) in harness.IMAGES.items() if image == args[2])
            return done("[]" if "json" in args[-1] else self.images[name])
        if args[:2] == ("machine", "ssh"):
            return done()
        if args[:2] == ("pod", "exists"):
            if self.pod_exists_status is not None:
                return done(code=self.pod_exists_status)
            return done(code=0 if any(p["name"] == args[2] for p in self.pods.values()) else 1)
        if args[:2] == ("pod", "create"):
            label = option(args, "--label").split("=", 1)[1]
            if any(p["name"] == option(args, "--name") for p in self.pods.values()):
                return done(code=125)
            return done(self.add_pod(option(args, "--name"), label) + "\n")
        if args[:2] == ("pod", "inspect"):
            pod = self.pods.get(args[2])
            if pod is None:
                return done(code=125)
            members = "".join(f"{c}," for c, v in self.containers.items() if v["pod"] == args[2])
            return done(f"{args[2]}|{pod['name']}|{pod['label']}|{pod['infra']}|{members}")
        if args[:2] == ("pod", "rm"):
            pod_id = args[-1]
            if pod_id not in self.pods:
                return done(code=125)
            del self.pods[pod_id]
            self.containers = {c: v for c, v in self.containers.items() if v["pod"] != pod_id}
            return done(pod_id)
        if args[:2] == ("pod", "ps"):
            label = run_filter(args)
            return done("\n".join(p for p, v in self.pods.items() if v["label"] == label))
        if args[0] == "ps":
            return done("\n".join(self.labelled(run_filter(args))))
        if args[0] == "run":
            label = option(args, "--label").split("=", 1)[1]
            return done(self.add_container(option(args, "--name"), label, option(args, "--pod")))
        if args[0] == "inspect":
            cid = args[3]
            item = self.containers.get(cid)
            if item is None:
                return done(code=125)
            return done(f"{cid}|{item['name']}|{item['label']}|{item['pod']}")
        if args[0] == "rm":
            return done(cid) if self.containers.pop(cid := args[-1], None) else done(code=125)
        if args[0] == "exec":
            return done("1.19.3")
        raise AssertionError(f"unexpected podman call {args}")

    def removals(self) -> list[tuple[str, ...]]:
        return [c for c in self.calls if c[0] == "rm" or c[:2] == ("pod", "rm")]


def plant(directory: Path) -> dict[str, str]:
    contents = {}
    for name in SENTINELS:
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        contents[name] = f"sentinel {name} {secrets.token_hex(4)}"
        path.write_text(contents[name])
    return contents


def assert_preserved(directory: Path, contents: dict[str, str]) -> None:
    for name, text in contents.items():
        assert (directory / name).read_text() == text, name


@pytest.fixture
def podman() -> FakePodman:
    return FakePodman()


@pytest.fixture
def started(tmp_path: Path, podman: FakePodman) -> Iterator[HarnessRun]:
    run = harness.Run("postgresql://admin@127.0.0.1:1/postgres", tmp_path / "scratch", podman)
    run.create_scratch()
    run.wait_sidecar = lambda timeout=90: None
    run.start_containers()
    yield run


def main(tmp_path: Path, scratch: Path, podman: FakePodman, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setenv("P45_ADMIN_URL", "postgresql://admin@127.0.0.1:1/postgres")
    evidence = tmp_path / "evidence"
    return harness.main(["--scratch", str(scratch), "--evidence", str(evidence)], podman)


def test_existing_scratch_is_refused_and_every_file_preserved(
    tmp_path: Path, podman: FakePodman, monkeypatch: pytest.MonkeyPatch
) -> None:
    scratch = tmp_path / "scratch"
    contents = plant(scratch)
    assert main(tmp_path, scratch, podman, monkeypatch) == 4
    assert_preserved(scratch, contents)
    assert podman.calls == []
    assert not (tmp_path / "evidence").exists()


@pytest.mark.parametrize(
    ("fault", "error", "code"),
    [
        ("image", "image ID", 1),
        ("pod-name-in-use", "pod name in use", 1),
        ("pod-exists-failed", "pod exists check failed", 1),
        # Foreign resources with this run's label: refused, and cleanup cannot verify.
        ("label-in-use", "already carry", 3),
    ],
)
def test_failed_preflight_preserves_files_and_removes_nothing(
    tmp_path: Path,
    podman: FakePodman,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
    error: str,
    code: int,
) -> None:
    contents = plant(tmp_path)
    if fault == "image":
        podman.images["daprd"] = "0" * 64
    elif fault == "pod-name-in-use":
        podman.pod_exists_status = 0
    elif fault == "pod-exists-failed":
        podman.pod_exists_status = 125
    else:
        monkeypatch.setattr(podman, "labelled", lambda label: ["someone-elses"])
    assert main(tmp_path, tmp_path / "scratch", podman, monkeypatch) == code
    assert_preserved(tmp_path, contents)
    assert podman.removals() == []
    (report,) = [json.loads(p.read_text()) for p in (tmp_path / "evidence").iterdir()]
    assert error in report["harness_error"]
    assert report["harness_revision"] == harness.HARNESS_REVISION
    assert report["cleanup"]["ok"] is (code == 1)
    assert list((tmp_path / "scratch").iterdir()) == []


def test_failed_pod_creation_removes_nothing_by_name(tmp_path: Path, podman: FakePodman) -> None:
    run = harness.Run("postgresql://admin@127.0.0.1:1/postgres", tmp_path / "scratch", podman)
    run.create_scratch()
    run.preflight()
    # Someone else's pod takes the name between preflight and create.
    foreign = podman.add_pod(run.pod_name, run.run_id)
    with pytest.raises(harness.PodmanError):
        run.start_containers()
    assert run.pod_id is None
    report = run.teardown()
    assert podman.removals() == []
    assert foreign in podman.pods
    # The foreign pod carries this run's label, so verification must still fail.
    assert report["ok"] is False
    assert report["remaining"] == [foreign]


def test_failed_container_create_keeps_only_recorded_ids(
    tmp_path: Path, podman: FakePodman
) -> None:
    run = harness.Run("postgresql://admin@127.0.0.1:1/postgres", tmp_path / "scratch", podman)
    run.create_scratch()
    podman.fail.add("run")
    with pytest.raises(harness.PodmanError):
        run.start_containers()
    assert run.containers == {}
    assert run.pod_id is not None
    report = run.teardown()
    assert report["ok"] is True
    assert report["removed"] == ["pod"]
    assert podman.removals() == [("pod", "rm", "-f", "-t", "5", run.pod_id)]


def test_replaced_pod_and_container_are_refused(started: HarnessRun, podman: FakePodman) -> None:
    run = started
    pod_id, daprd = run.pod_id, run.containers["daprd"]
    # Replace both: same names and labels, new immutable IDs.
    del podman.containers[daprd]
    replacement = podman.add_container(run.prefix + "daprd", run.run_id, pod_id)
    report = run.teardown()
    assert "daprd: recorded ID" in " ".join(report["errors"])
    assert "unexpected members" in " ".join(report["errors"])
    assert replacement in podman.containers
    assert pod_id in podman.pods
    assert report["ok"] is False


def test_replaced_pod_is_never_removed_by_name(started: HarnessRun, podman: FakePodman) -> None:
    run = started
    for cid in run.containers.values():
        podman.containers.pop(cid)
    old = podman.pods.pop(run.pod_id)
    podman.containers.pop(old["infra"])
    replacement = podman.add_pod(run.pod_name, run.run_id)
    report = run.teardown()
    assert replacement in podman.pods
    assert all(replacement not in call for call in podman.removals())
    assert report["ok"] is False


def test_changed_identity_and_foreign_members_are_refused(
    started: HarnessRun, podman: FakePodman
) -> None:
    run = started
    podman.containers[run.containers["scheduler"]]["label"] = "other-run"
    foreign = podman.add_container("someone-else", "other", run.pod_id)
    report = run.teardown()
    errors = " ".join(report["errors"])
    assert "scheduler: identity changed" in errors
    assert "1 unexpected members" in errors or "2 unexpected members" in errors
    assert foreign in podman.containers
    assert run.pod_id in podman.pods
    assert report["ok"] is False


@pytest.mark.parametrize("failing", ["ps", "pod ps"])
def test_failed_inventory_reports_unverified_cleanup(
    started: HarnessRun, podman: FakePodman, failing: str
) -> None:
    run = started
    podman.fail.add(failing)
    report = run.teardown()
    assert report["verified"] is False
    assert "cleanup unverified" in " ".join(report["errors"])
    assert report["ok"] is False


def test_success_removes_only_recorded_ids_and_owned_files(
    started: HarnessRun, podman: FakePodman
) -> None:
    run = started
    foreign = podman.add_container("unrelated", "", "")
    run.private_dir("components")
    for name in ("components/statestore.yaml", "runtime.dsn", "target.dsn", "crash.marker"):
        path = run.write_private(name, "secret")
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    run.hold("op")
    run.write_private("hold.marker", "op2")  # Rewriting an owned file is allowed.
    (run.scratch / "hold.reached").write_text("op")  # As the worker would.
    os.close(run.worker_log())
    assert stat.S_IMODE(run.scratch.stat().st_mode) == 0o700
    report = run.teardown()
    assert report == {
        "removed": ["placement", "scheduler", "daprd", "pod"],
        "errors": [],
        "kept": ["worker.log"],
        "remaining": [],
        "verified": True,
        "ok": True,
    }
    assert sorted(p.name for p in run.scratch.iterdir()) == ["worker.log"]
    assert set(podman.containers) == {foreign}
    assert podman.pods == {}


def test_unowned_files_are_never_overwritten(tmp_path: Path, podman: FakePodman) -> None:
    run = harness.Run("postgresql://admin@127.0.0.1:1/postgres", tmp_path / "scratch", podman)
    with pytest.raises(RuntimeError, match="not created"):
        run.write_private("runtime.dsn", "x")
    run.create_scratch()
    (run.scratch / "target.dsn").write_text("foreign")
    with pytest.raises(RuntimeError, match="not created by this run"):
        run.write_private("target.dsn", "secret")
    assert (run.scratch / "target.dsn").read_text() == "foreign"
    run.teardown()
    assert (run.scratch / "target.dsn").read_text() == "foreign"
