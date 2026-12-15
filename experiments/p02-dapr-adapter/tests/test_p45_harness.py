"""Offline tests for the harness's scratch and resource ownership. No Podman is run."""

import importlib.util
import json
import os
import secrets
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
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
    """A minimal in-memory Podman: containers, labels, shared network namespaces, faults.

    Like Podman, ``rm`` without force refuses a running container and a container whose
    network namespace another container still uses. Pods are never created; ``pod ps``
    lists the (normally empty) ``pods`` table so stray labelled pods stay visible.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.images = {name: expected + "f" * 52 for name, (_, expected) in harness.IMAGES.items()}
        self.pods: dict[str, str] = {}
        self.containers: dict[str, dict[str, str]] = {}
        self.fail: set[str] = set()
        self.exists_status: int | None = None
        self.inspect_override: dict[str, str] = {}
        self.before_stop: dict[str, Callable[[], None]] = {}

    def new_id(self) -> str:
        return secrets.token_hex(32)

    def add_container(self, name: str, label: str, network: str = "bridge") -> str:
        cid = self.new_id()
        self.containers[cid] = {"name": name, "label": label, "net": network, "state": "running"}
        return cid

    def labelled(self, label: str) -> list[str]:
        return [c for c, v in self.containers.items() if v["label"] == label]

    def dependents(self, cid: str) -> list[str]:
        return [c for c, v in self.containers.items() if v["net"] == f"container:{cid}"]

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
        if args[:2] == ("container", "exists"):
            if self.exists_status is not None:
                return done(code=self.exists_status)
            taken = any(v["name"] == args[2] for v in self.containers.values())
            return done(code=0 if taken else 1)
        if args[:2] == ("pod", "ps"):
            label = run_filter(args)
            return done("\n".join(p for p, v in self.pods.items() if v == label))
        if args[0] == "ps":
            return done("\n".join(self.labelled(run_filter(args))))
        if args[0] == "run":
            label = option(args, "--label").split("=", 1)[1]
            network = option(args, "--network") if "--network" in args else "bridge"
            if any(v["name"] == option(args, "--name") for v in self.containers.values()):
                return done(code=125)
            return done(self.add_container(option(args, "--name"), label, network) + "\n")
        if args[0] == "inspect":
            cid = args[3]
            if cid in self.inspect_override:
                return done(self.inspect_override[cid])
            item = self.containers.get(cid)
            if item is None:
                return done(code=125)
            return done(f"{cid}|{item['name']}|{item['label']}|{item['net']}")
        if args[0] == "stop":
            cid = args[-1]
            if cid in self.before_stop:
                self.before_stop.pop(cid)()
            if cid not in self.containers:
                return done(code=125)
            self.containers[cid]["state"] = "exited"
            return done(cid)
        if args[0] == "rm":
            cid = args[-1]
            item = self.containers.get(cid)
            if item is None or item["state"] == "running" or self.dependents(cid):
                return done(code=125)
            del self.containers[cid]
            return done(cid)
        if args[0] == "exec":
            return done("1.19.3")
        raise AssertionError(f"unexpected podman call {args}")

    def removals(self) -> list[tuple[str, ...]]:
        mutating = ("rm", "stop", "kill", "pod")
        return [c for c in self.calls if c[0] in mutating and c[:2] != ("pod", "ps")]

    def assert_never_forced_or_pod_wide(self) -> None:
        for call in self.calls:
            assert call[0] != "pod" or call[:2] == ("pod", "ps"), call
            assert "-f" not in call and "--force" not in call, call
            assert call[0] != "kill", call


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
        ("name-in-use", "in use", 1),
        ("exists-failed", "container exists check failed", 1),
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
    elif fault == "name-in-use":
        podman.exists_status = 0
    elif fault == "exists-failed":
        podman.exists_status = 125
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


def new_run(tmp_path: Path, podman: FakePodman) -> HarnessRun:
    run = harness.Run("postgresql://admin@127.0.0.1:1/postgres", tmp_path / "scratch", podman)
    run.create_scratch()
    run.wait_sidecar = lambda timeout=90: None
    return run


def test_containers_join_the_owned_holder_by_id_and_no_pod_exists(
    started: HarnessRun, podman: FakePodman
) -> None:
    run = started
    holder = run.containers[harness.HOLDER]
    assert podman.containers[holder]["net"] == "bridge"
    for name in ("scheduler", "daprd"):
        assert podman.containers[run.containers[name]]["net"] == f"container:{holder}"
    assert not any(call[0] == "pod" for call in podman.calls)


def test_failed_holder_creation_removes_nothing_by_name(tmp_path: Path, podman: FakePodman) -> None:
    run = new_run(tmp_path, podman)
    run.preflight()
    # Someone else's container takes the holder's name between preflight and create.
    foreign = podman.add_container(run.prefix + harness.HOLDER, run.run_id)
    with pytest.raises(harness.PodmanError):
        run.start_containers()
    assert run.containers == {}
    report = run.teardown()
    assert podman.removals() == []
    assert foreign in podman.containers
    # The foreign container carries this run's label, so verification must still fail.
    assert report["ok"] is False
    assert report["remaining"] == [foreign]


def test_failed_joiner_create_removes_only_recorded_ids(tmp_path: Path, podman: FakePodman) -> None:
    run = new_run(tmp_path, podman)
    original = podman.__call__

    def fail_scheduler(*args: str) -> subprocess.CompletedProcess[str]:
        if args[0] == "run" and option(args, "--name").endswith("scheduler"):
            podman.calls.append(args)
            return done(code=125)
        return original(*args)

    run.podman = fail_scheduler
    with pytest.raises(harness.PodmanError):
        run.start_containers()
    assert list(run.containers) == [harness.HOLDER]
    report = run.teardown()
    assert report["ok"] is True
    assert report["removed"] == [harness.HOLDER]
    podman.assert_never_forced_or_pod_wide()


def test_late_foreign_running_member_is_not_stopped_or_removed(
    started: HarnessRun, podman: FakePodman
) -> None:
    run = started
    holder = run.containers[harness.HOLDER]
    joined: list[str] = []
    # A foreign container joins the holder's namespace after the holder was inspected.
    podman.before_stop[holder] = lambda: joined.append(
        podman.add_container("someone-else", "", f"container:{holder}")
    )
    run.private_dir("components")
    run.write_private("runtime.dsn", "secret")
    report = run.teardown()
    (foreign,) = joined
    assert podman.containers[foreign]["state"] == "running"
    assert holder in podman.containers  # Removal without force was refused, visibly.
    assert report["removed"] == ["daprd", "scheduler"]
    assert any(e.startswith(f"{harness.HOLDER}: podman rm failed") for e in report["errors"])
    # Later cleanup still ran: files removed and the inventory reports the holder.
    assert not (run.scratch / "runtime.dsn").exists()
    assert report["verified"] is True
    assert report["remaining"] == [holder]
    assert report["ok"] is False
    assert all(call[-1] != foreign for call in podman.calls)
    podman.assert_never_forced_or_pod_wide()


def test_replaced_container_is_refused_and_cleanup_continues(
    started: HarnessRun, podman: FakePodman
) -> None:
    run = started
    daprd = run.containers["daprd"]
    holder = run.containers[harness.HOLDER]
    del podman.containers[daprd]
    replacement = podman.add_container(run.prefix + "daprd", run.run_id, f"container:{holder}")
    report = run.teardown()
    errors = " ".join(report["errors"])
    assert "daprd: recorded ID" in errors
    assert "scheduler" in report["removed"]
    # The replacement still uses the holder's namespace, so the holder is refused too.
    assert f"{harness.HOLDER}: podman rm failed" in errors
    assert replacement in podman.containers
    assert report["ok"] is False
    podman.assert_never_forced_or_pod_wide()


@pytest.mark.parametrize(
    "view",
    ["", "garbage", "a|b|c", "a|b|c|d|e", "||x|bridge"],
)
def test_malformed_inspection_is_refused_and_cleanup_continues(
    started: HarnessRun, podman: FakePodman, view: str
) -> None:
    run = started
    scheduler = run.containers["scheduler"]
    podman.inspect_override[scheduler] = view
    report = run.teardown()
    assert "scheduler: malformed inspection, not removed" in report["errors"]
    assert scheduler in podman.containers
    assert "daprd" in report["removed"]
    assert report["verified"] is True
    assert report["ok"] is False
    podman.assert_never_forced_or_pod_wide()


def test_changed_identity_or_network_is_refused(started: HarnessRun, podman: FakePodman) -> None:
    run = started
    podman.containers[run.containers["scheduler"]]["label"] = "other-run"
    podman.containers[run.containers["daprd"]]["net"] = "bridge"
    report = run.teardown()
    errors = " ".join(report["errors"])
    assert "scheduler: identity changed" in errors
    assert "daprd: identity changed" in errors
    assert report["ok"] is False
    podman.assert_never_forced_or_pod_wide()


def test_a_raising_phase_does_not_skip_later_cleanup(
    started: HarnessRun, podman: FakePodman, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = started
    run.write_private("runtime.dsn", "secret")

    def explode(report: dict[str, object]) -> None:
        raise ValueError("boom")

    monkeypatch.setattr(run, "remove_containers", explode)
    report = run.teardown()
    assert "remove_containers: ValueError: boom" in report["errors"]
    assert not (run.scratch / "runtime.dsn").exists()
    assert report["verified"] is True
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
    foreign = podman.add_container("unrelated", "")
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
        "removed": ["daprd", "scheduler", harness.HOLDER],
        "errors": [],
        "kept": ["worker.log"],
        "remaining": [],
        "verified": True,
        "ok": True,
    }
    assert sorted(p.name for p in run.scratch.iterdir()) == ["worker.log"]
    assert set(podman.containers) == {foreign}
    # Each container is stopped and removed by its own ID, joiners first, never forced.
    assert [c for c in podman.calls if c[0] in ("stop", "rm")] == [
        (verb, *extra, run.containers[name])
        for name in harness.REMOVAL_ORDER
        for verb, *extra in (("stop", "-t", "5"), ("rm",))
    ]
    podman.assert_never_forced_or_pod_wide()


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
