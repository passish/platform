"""Isolated upstream Dapr Workflow run for the optional #45 adapter.

Uses only official upstream images already present locally (``--pull=never``, image IDs
checked before anything is created), the hash-locked SDK environment of this directory
and run-scoped databases and roles in the operator's own private PostgreSQL server
(``P45_ADMIN_URL``, loopback only). There is no pod: the placement container holds the
network namespace and publishes the loopback ports, and scheduler and daprd join it by
its immutable ID. Every container carries the label ``p45dapr.run=<run-id>`` and a
``p45dapr-<run-id>-`` name. Teardown handles one recorded ID at a time, joiners first:
it checks the name, label and network mode, stops that container only and removes it
without force, so a container that still uses the holder's namespace makes the removal
fail visibly. It never removes anything by name, never stops or removes a pod, keeps
going after any refusal, and fails if the final inventory cannot be read.
Disk is checked before, between and after scenarios; the run stops if host free space
falls by more than 512 MiB.

``--scratch`` must name a directory that does not exist yet. The run creates it with mode
0700, writes every secret with mode 0600 from creation (``O_EXCL``), and deletes only the
files it created, so nothing that existed before the run is touched.

Run with the isolated environment, for example::

    UV_PROJECT_ENVIRONMENT=<venv> uv run --frozen python harness/run.py --scratch <new-dir>
"""

import argparse
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path[:0] = [str(REPO / "apps/api/src"), str(HERE)]

import psycopg  # noqa: E402
from passish_api.adapters.dapr_workflow import DaprWorkflowEngine  # noqa: E402
from passish_api.adapters.inprocess_workflow import (  # noqa: E402
    InProcessEngine,
    InProcessWorker,
    Journal,
)
from passish_api.adapters.postgres import PostgresStore  # noqa: E402
from passish_api.adapters.runtime_postgres import PostgresRuntimeStore  # noqa: E402
from passish_api.application.admission import (  # noqa: E402
    DispatchRequest,
    Readiness,
    Worker,
    wire,
)
from passish_api.application.admission_contract import encode_work  # noqa: E402
from passish_api.application.mission_contract import encode_plan, encode_time  # noqa: E402
from passish_api.application.registration_contract import Registration  # noqa: E402
from passish_api.application.registry import Principal, RegistryService  # noqa: E402
from passish_api.application.runtime import (  # noqa: E402
    AttemptExecutor,
    RelaySettings,
    RuntimeRelay,
    WorkflowDelivery,
    decode_attempt,
)
from passish_api.domain.admission import WorkSpec  # noqa: E402
from passish_api.domain.assignment import PriorityClass, WorkKind  # noqa: E402
from passish_api.domain.mission import (  # noqa: E402
    Command,
    MissionLimits,
    MissionPlan,
    MissionState,
    PlanEdge,
    PlanTask,
)
from passish_api.domain.registry import EntityKind  # noqa: E402
from passish_api.domain.resources import BudgetLevel, ResourceKind, Resources  # noqa: E402
from psycopg import sql  # noqa: E402
from target import SCHEMA, Target, counts  # noqa: E402

DAPR = "1.19.3"
IMAGES = {
    "placement": ("docker.io/daprio/placement:" + DAPR, "814f11dc5c20"),
    "scheduler": ("docker.io/daprio/scheduler:" + DAPR, "91edc79f3f57"),
    "daprd": ("docker.io/daprio/daprd:" + DAPR, "329e84629911"),
}
LABEL = "p45dapr.run"
APP_ID = "p45worker"
MAX_GROWTH = 512 * 1024 * 1024
# Revision 2 added a fresh private scratch and ID-based teardown; revision 3 replaces the
# pod with an owned namespace-holder container and never forces a removal.
HARNESS_REVISION = 3
CONTAINER_VIEW = (
    '{{.Id}}|{{.Name}}|{{index .Config.Labels "p45dapr.run"}}|{{.HostConfig.NetworkMode}}'
)
HOLDER = "placement"
# Joiners first: the holder cannot be removed while anything still uses its namespace.
REMOVAL_ORDER = ("daprd", "scheduler", HOLDER)
LIMITS = MissionLimits(3, 4, 9, 3, 3, 2, timedelta(hours=1))


class PodmanError(RuntimeError):
    pass


class Podman:
    """The podman CLI. Tests replace it with an offline fake of the same shape."""

    def __call__(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["podman", *args], capture_output=True, text=True, timeout=120, check=False
        )


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def res(slots: int) -> Resources:
    return Resources.of({ResourceKind.WORKER_SLOTS: slots, ResourceKind.BROWSER_SLOTS: slots})


class Run:
    def __init__(
        self,
        admin_url: str,
        scratch: Path,
        podman: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self.admin_url = admin_url
        self.scratch = scratch
        self.podman = podman or Podman()
        self.run_id = "r" + datetime.now(UTC).strftime("%m%d%H%M") + secrets.token_hex(2)
        self.prefix = f"p45dapr-{self.run_id}-"
        # Immutable IDs, recorded only after the create that returned them succeeded.
        self.containers: dict[str, str] = {}
        self.databases: list[str] = []
        self.roles: list[str] = []
        self.worker: subprocess.Popen[bytes] | None = None
        self.evidence: dict[str, Any] = {
            "run_id": self.run_id,
            "harness_revision": HARNESS_REVISION,
            "scenarios": {},
            "disk": [],
        }
        self.baseline = shutil.disk_usage("/").free
        self.secrets: list[str] = []
        self.scratch_created = False
        self.owned_files: list[Path] = []
        self.owned_dirs: list[Path] = []

    # -- podman ------------------------------------------------------------------------------

    def sh(self, *args: str) -> str:
        done = self.podman(*args)
        if done.returncode != 0:
            raise PodmanError(f"podman {args[0]} failed: {done.stderr.strip()[:300]}")
        return done.stdout.strip()

    def disk(self) -> dict[str, float]:
        host = shutil.disk_usage("/").free
        done = self.podman("machine", "ssh", "--", "df", "-k", "/var")
        vm = done.stdout.strip().splitlines() if done.returncode == 0 else []
        vm_free = float(vm[-1].split()[3]) * 1024 if len(vm) > 1 else -1.0
        return {"host_free_gib": round(host / 2**30, 3), "vm_free_gib": round(vm_free / 2**30, 3)}

    # -- scratch -----------------------------------------------------------------------------

    def create_scratch(self) -> None:
        """Create a fresh private directory; refuse one that already exists."""
        self.scratch.mkdir(mode=0o700)  # FileExistsError for an existing path.
        self.scratch.chmod(0o700)
        self.scratch_created = True

    def private_dir(self, name: str) -> Path:
        path = self.scratch / name
        path.mkdir(mode=0o700)
        path.chmod(0o700)
        self.owned_dirs.append(path)
        return path

    def own(self, name: str) -> Path:
        """Claim a path the run or its worker will create inside the fresh scratch."""
        if not self.scratch_created:
            raise RuntimeError("scratch directory was not created by this run")
        path = self.scratch / name
        if path not in self.owned_files:
            if path.exists() or path.is_symlink():
                raise RuntimeError(f"{name} exists but was not created by this run")
            self.owned_files.append(path)
        return path

    def write_private(self, name: str, text: str) -> Path:
        path = self.own(name)
        path.unlink(missing_ok=True)  # Only ever a file this run created.
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags, 0o600), "w") as handle:
            handle.write(text)
        return path

    def redact(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, "[redacted]")
        return text

    # -- guards and resources ---------------------------------------------------------------

    def guard(self, label: str) -> None:
        sample = {"at": label, **self.disk()}
        self.evidence["disk"].append(sample)
        if self.baseline - shutil.disk_usage("/").free > MAX_GROWTH:
            raise RuntimeError("host free space fell by more than 512 MiB; stopping")

    def preflight(self) -> None:
        images = {}
        for name, (image, expected) in IMAGES.items():
            image_id = self.sh("image", "inspect", image, "--format", "{{.Id}}")
            if not image_id.startswith(expected):
                raise RuntimeError(f"{name} image ID {image_id[:12]} is not {expected}")
            digests = self.sh("image", "inspect", image, "--format", "{{json .RepoDigests}}")
            images[name] = {"image": image, "id": image_id, "repo_digests": json.loads(digests)}
        self.evidence["images"] = images
        if self.sh("ps", "-a", "--filter", f"label={LABEL}={self.run_id}", "-q"):
            raise RuntimeError("resources already carry this run's label")
        # ``container exists`` answers with its exit status: 0 exists, 1 absent, else failed.
        for name in REMOVAL_ORDER:
            exists = self.podman("container", "exists", self.prefix + name).returncode
            if exists == 0:
                raise RuntimeError(f"container name {self.prefix + name} in use")
            if exists != 1:
                raise PodmanError(f"container exists check failed with status {exists}")

    def database(self, name: str, owner: str | None = None) -> str:
        with psycopg.connect(self.admin_url, autocommit=True) as conn:
            statement = sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name))
            if owner is not None:
                statement += sql.SQL(" OWNER {}").format(sql.Identifier(owner))
            conn.execute(statement)
        self.databases.append(name)
        return psycopg.conninfo.make_conninfo(self.admin_url, dbname=name)

    def role(self, name: str, password: str) -> None:
        with psycopg.connect(self.admin_url, autocommit=True) as conn:
            conn.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB").format(
                    sql.Identifier(name), sql.Literal(password)
                )
            )
        self.roles.append(name)

    def setup_databases(self) -> None:
        suffix = self.run_id
        password = secrets.token_urlsafe(24)
        self.secrets.append(password)
        migration, runtime, state = f"p45m_{suffix}", f"p45r_{suffix}", f"p45s_{suffix}"
        for role in (migration, runtime, state):
            self.role(role, password)
        admin = psycopg.conninfo.conninfo_to_dict(self.admin_url)
        host, port = str(admin["host"]), int(str(admin.get("port", 5432)))
        assert host in ("127.0.0.1", "localhost"), "private server must be loopback"
        self.database(f"p45passish_{suffix}", migration)
        migration_url = f"postgresql://{migration}:{password}@{host}:{port}/p45passish_{suffix}"
        # Alembic lives in the repository's frozen environment, not this isolated one: drop
        # the isolated environment's variables so uv neither uses nor modifies it.
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV")
        }
        migrated = subprocess.run(
            [
                "uv",
                "run",
                "--frozen",
                "--project",
                str(REPO),
                "python",
                "-c",
                "import sys; from passish_api.migrate import upgrade; "
                "upgrade(sys.argv[1], sys.argv[2])",
                migration_url,
                runtime,
            ],
            cwd=REPO,
            env=env,
            capture_output=True,
            text=True,
        )
        if migrated.returncode != 0:
            raise RuntimeError("migration failed: " + migrated.stderr[-1500:])
        self.runtime_url = psycopg.conninfo.make_conninfo(
            self.admin_url, dbname=f"p45passish_{suffix}", user=runtime, password=password
        )
        self.target_url = self.database(f"p45target_{suffix}")
        with psycopg.connect(self.target_url) as conn:
            for statement in SCHEMA:
                conn.execute(statement)  # ty: ignore[invalid-argument-type]
        self.database(f"p45state_{suffix}", state)
        connection = (
            f"host=host.containers.internal port={port} user={state} password={password} "
            f"dbname=p45state_{suffix} sslmode=disable"
        )
        self.private_dir("components")
        template = (HERE.parent / "components/statestore.template.yaml").read_text()
        statestore = template.replace("@CONNECTION@", connection)
        self.write_private("components/statestore.yaml", statestore)
        self.write_private("runtime.dsn", self.runtime_url)
        self.write_private("target.dsn", self.target_url)

    def start_containers(self) -> None:
        self.grpc, self.http = free_port(), free_port()
        label = ("--label", f"{LABEL}={self.run_id}", "--pull=never")
        # The holder publishes the ports; the others join its namespace by immutable ID.
        self.containers[HOLDER] = self.sh(
            "run", "-d", "--name", self.prefix + HOLDER, *label,
            "-p", f"127.0.0.1:{self.grpc}:50001", "-p", f"127.0.0.1:{self.http}:3500",
            "--entrypoint", "/placement", IMAGES["placement"][0],
            "--port", "50005", "--mode", "standalone", "--healthz-port", "8081",
            "--enable-metrics=false",
        )  # fmt: skip
        common = ("--network", f"container:{self.containers[HOLDER]}", *label)
        self.containers["scheduler"] = self.sh(
            "run", "-d", "--name", self.prefix + "scheduler", *common,
            "--entrypoint", "/scheduler", IMAGES["scheduler"][0],
            "--port", "50006", "--mode", "standalone", "--etcd-data-dir", "/tmp/etcd",
            "--healthz-port", "8082", "--enable-metrics=false",
        )  # fmt: skip
        self.containers["daprd"] = self.sh(
            "run", "-d", "--name", self.prefix + "daprd", *common,
            "-v", f"{self.scratch / 'components'}:/components:ro",
            "--entrypoint", "/daprd", IMAGES["daprd"][0],
            "--app-id", APP_ID, "--mode", "standalone", "--resources-path", "/components",
            "--placement-host-address", "localhost:50005",
            "--scheduler-host-address", "localhost:50006",
            "--dapr-grpc-port", "50001", "--dapr-http-port", "3500",
            "--dapr-listen-addresses", "0.0.0.0", "--enable-metrics=false",
            "--log-level", "info",
        )  # fmt: skip
        self.wait_sidecar()
        version = self.podman("exec", self.containers["daprd"], "/daprd", "--version").stdout
        self.evidence["daprd_version"] = version

    def wait_sidecar(self, timeout: float = 90) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                url = f"http://127.0.0.1:{self.http}/v1.0/healthz"
                with urllib.request.urlopen(url, timeout=2) as response:  # noqa: S310
                    if response.status == 204:
                        return
            except OSError:
                pass
            time.sleep(1)
        logs = self.podman("logs", "--tail", "30", self.containers["daprd"]).stdout
        raise RuntimeError("sidecar not healthy:\n" + logs[-2000:])

    def worker_log(self) -> int:
        path = self.own("worker.log")
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        return os.open(path, flags, 0o600)

    def start_worker(self) -> None:
        env = {**os.environ, "DAPR_API_TIMEOUT_SECONDS": "10"}
        log = self.worker_log()
        try:
            self.worker = subprocess.Popen(
                [
                    sys.executable,
                    str(HERE / "worker.py"),
                    "--grpc-port",
                    str(self.grpc),
                    "--shop",
                    str(self.shop),
                    "--crash-marker",
                    str(self.scratch / "crash.marker"),
                ],
                env={**env, "PYTHONPATH": f"{REPO / 'apps/api/src'}:{HERE}"},
                stdout=subprocess.DEVNULL,
                stderr=log,
            )
        finally:
            os.close(log)
        time.sleep(3)

    def kill_worker(self) -> int | None:
        """Crash the worker process: no shutdown, no acknowledgement of in-flight work."""
        if self.worker is None:
            return None
        self.worker.kill()
        code = self.worker.wait()
        self.worker = None
        return code

    def hold(self, operation_key: str) -> None:
        self.own("hold.reached").unlink(missing_ok=True)
        self.write_private("hold.marker", operation_key)

    def held(self) -> bool:
        return (self.scratch / "hold.reached").exists()

    def release(self) -> None:
        (self.scratch / "hold.marker").unlink(missing_ok=True)

    def stop_worker(self) -> int | None:
        if self.worker is None:
            return None
        if self.worker.poll() is None:
            self.worker.send_signal(signal.SIGTERM)
            try:
                self.worker.wait(20)
            except subprocess.TimeoutExpired:
                self.worker.kill()
                self.worker.wait()
        code = self.worker.returncode
        self.worker = None
        return code

    def teardown(self) -> dict[str, Any]:
        report: dict[str, Any] = {
            "removed": [], "errors": [], "kept": [], "remaining": [], "verified": False,
        }  # fmt: skip
        # Every phase runs even if an earlier one raised; failures are reported, not hidden.
        for phase in (
            "stop_worker_phase",
            "remove_containers",
            "drop_databases",
            "remove_files",
            "inventory",
        ):
            try:
                getattr(self, phase)(report)
            except Exception as error:  # noqa: BLE001 - reported; later phases still run
                message = f"{phase}: {type(error).__name__}: {error}"
                report["errors"].append(self.redact(message)[:300])
        report["ok"] = report["verified"] and not report["errors"] and not report["remaining"]
        return report

    def stop_worker_phase(self, report: dict[str, Any]) -> None:
        self.stop_worker()

    def remove_containers(self, report: dict[str, Any]) -> None:
        for name in REMOVAL_ORDER:
            cid = self.containers.get(name)
            if cid is None:
                continue  # Never created, or its create failed: nothing to remove by name.
            try:
                self.remove_container(name, cid, report)
            except PodmanError as error:
                report["errors"].append(f"{name}: {error}")

    def remove_container(self, name: str, cid: str, report: dict[str, Any]) -> None:
        done = self.podman("inspect", "--type", "container", cid, "--format", CONTAINER_VIEW)
        if done.returncode != 0:
            report["errors"].append(f"{name}: recorded ID {cid[:12]} not inspectable")
            return
        fields = done.stdout.strip().split("|")
        if len(fields) != 4 or not all(fields[:3]):
            report["errors"].append(f"{name}: malformed inspection, not removed")
            return
        got_id, got_name, got_label, mode = fields
        if name == HOLDER:
            mode_ok = not mode.startswith("container:")
        else:
            mode_ok = mode == f"container:{self.containers.get(HOLDER, '')}"
        if [got_id, got_name, got_label] != [cid, self.prefix + name, self.run_id] or not mode_ok:
            report["errors"].append(f"{name}: identity changed, not removed")
            return
        self.sh("stop", "-t", "5", cid)  # This container only; never a pod.
        # Never forced: Podman refuses while another container still uses this namespace.
        self.sh("rm", cid)
        report["removed"].append(name)

    def drop_databases(self, report: dict[str, Any]) -> None:
        if not self.databases and not self.roles:
            return
        try:
            with psycopg.connect(self.admin_url, autocommit=True) as conn:
                for name in self.databases:
                    conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                        sql.Identifier(name)))  # fmt: skip
                for role in self.roles:
                    conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
        except psycopg.Error as error:
            report["errors"].append(self.redact(f"databases: {type(error).__name__}"))

    def remove_files(self, report: dict[str, Any]) -> None:
        log = self.scratch / "worker.log"
        for path in self.owned_files:
            if path == log:
                if path.exists():
                    report["kept"].append(path.name)  # Diagnostics only; no secrets.
                continue
            path.unlink(missing_ok=True)
        for directory in reversed(self.owned_dirs):
            try:
                directory.rmdir()
            except OSError:
                report["errors"].append(f"{directory.name}: not empty, kept")

    def inventory(self, report: dict[str, Any]) -> None:
        """Verify nothing labelled for this run remains; an unreadable inventory fails."""
        report["verified"] = True
        # Pods are listed too, read-only, so a stray labelled pod still fails verification.
        for kind in (("ps", "-a"), ("pod", "ps")):
            done = self.podman(*kind, "--filter", f"label={LABEL}={self.run_id}", "-q")
            if done.returncode != 0:
                report["verified"] = False
                report["errors"].append(f"{' '.join(kind)} failed: cleanup unverified")
                continue
            report["remaining"] += done.stdout.split()

    # -- synthetic world ---------------------------------------------------------------------

    def seed(self) -> None:
        registry = RegistryService(PostgresStore(self.runtime_url))
        self.owner = Principal("p45-owner-" + self.run_id, True)
        self.org = registry.create_organization(
            self.owner, Registration("p45-" + self.run_id, "Synthetic"), "seed"
        ).entity_id
        self.shop, self.booking = (
            registry.register(
                self.owner, EntityKind.PRODUCT, self.org, None, Registration(k, k.title()), "seed"
            ).entity_id
            for k in ("shop", "booking")
        )
        self.env = {
            p: registry.register(
                self.owner, EntityKind.ENVIRONMENT, self.org, p,
                Registration("staging", "Staging"), "seed",
            ).entity_id
            for p in (self.shop, self.booking)
        }  # fmt: skip
        self.store = PostgresRuntimeStore(self.runtime_url)
        self.service = wire(self.store)
        for p in (self.shop, self.booking):
            self.service.configure_budget(self.owner, self.org, p, BudgetLevel.PRODUCT, res(8))
            self.service.record_readiness(
                self.org, p,
                Readiness(str(self.env[p]), "r7", "fp-1", True,
                          datetime.now(UTC) + timedelta(days=1)),
            )  # fmt: skip
        self.service.configure_budget(
            self.owner, self.org, self.shop, BudgetLevel.ORGANIZATION, res(16), res(1)
        )
        self.worker_id = "p45-worker"
        self.service.register_worker(
            self.owner,
            self.org,
            self.shop,
            Worker(self.worker_id, frozenset({str(self.shop), str(self.booking)}),
                   frozenset({"browser"}), True),
        )  # fmt: skip
        self.engine = DaprWorkflowEngine.connect("127.0.0.1", self.grpc)
        self.journal = Journal()
        self.fallback = InProcessEngine(self.journal, "in-process")
        self.relay_for("dapr-workflow")

    def relay_for(self, default: str) -> None:
        engines = {"dapr-workflow": self.engine, "in-process": self.fallback}
        self.delivery = WorkflowDelivery(
            self.store, engines, default, send_window=timedelta(seconds=15)
        )
        self.relay = RuntimeRelay(self.service, self.store, self.delivery, RelaySettings())

    def mission(self, product: UUID, key: str) -> str:
        work = WorkSpec(
            "Checkout regression on synthetic release r7", "r7", str(self.env[product]),
            "browser-default", frozenset({"order_record"}), frozenset({"submit_order"}),
            frozenset({"browser"}), WorkKind.REGRESSION, PriorityClass.STANDARD, res(1), res(3),
            LIMITS,
        )  # fmt: skip
        admitted = self.service.admit(
            self.owner, self.org, product, key, {"work": encode_work(work), "fresh": True}
        )
        assert admitted.mission is not None
        mission_id = UUID(admitted.mission.ref.mission_id)
        plan = encode_plan(
            MissionPlan(1, None, "checkout regression",
                        (PlanTask("seed", 1), PlanTask("order", 2, frozenset({"submit_order"}))),
                        (PlanEdge("seed", "order"),), frozenset())
        )  # fmt: skip
        approval = {
            "plan_revision": 1,
            "permitted_actions": ["submit_order"],
            "expires_at": encode_time(datetime.now(UTC) + timedelta(minutes=30)),
        }
        for command, arguments in (
            (Command.BEGIN_PLANNING, {}),
            (Command.SUBMIT_PLAN, {"plan": plan}),
            (Command.APPROVE, approval),
        ):
            current = self.service.missions.get(self.owner, self.org, product, mission_id)
            if command is Command.APPROVE and current.state is not MissionState.AWAITING_APPROVAL:
                break
            self.service.missions.command(
                self.owner, self.org, product, mission_id, uuid4().hex, command,
                current.revision, arguments,
            )  # fmt: skip
        return str(mission_id)

    def state(self, product: UUID, mission_id: str) -> MissionState:
        return self.service.missions.get(self.owner, self.org, product, UUID(mission_id)).state

    def drive(self, until: Callable[[], bool], timeout: float = 60) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.relay.consume_outbox()
            while self.service.claim(self.org, self.worker_id) is not None:
                pass
            self.relay.tick()
            if until():
                return True
            time.sleep(0.5)
        return False

    def dispatches(self, mission_id: str) -> list[dict[str, Any]]:
        url = self.admin_url.replace("/postgres", "/p45passish_" + self.run_id)
        with psycopg.connect(url) as c:
            rows = c.execute(
                "SELECT attempt, state, callback, engine_status, engine FROM runtime_dispatches "
                "WHERE mission_id = %s ORDER BY created_at",
                (mission_id,),
            ).fetchall()
        result = []
        for attempt, state, callback, status, engine in rows:
            decoded = decode_attempt(attempt)
            item = {
                "task": decoded.operation_key.rsplit(":", 1)[1],
                "generation": decoded.generation,
                "instance_id": decoded.instance_id,
                "engine": engine,
                "mapping_state": state,
                "callback": callback,
                "engine_status": status,
                **counts(self.target_url, decoded.operation_key),
            }
            if engine == "dapr-workflow":
                item.update(self.engine_view(decoded.instance_id))
            result.append(item)
        return result

    def engine_view(self, instance_id: str) -> dict[str, Any]:
        view: dict[str, Any] = {}
        try:
            state = self.engine.state(instance_id)
            view["dapr_status"] = None if state is None else state.status.value
            output = None if state is None else state.output
            view["dapr_output_detail"] = output.get("detail") if isinstance(output, dict) else None
            history = self.engine.client.get_workflow_history(instance_id)  # ty: ignore[unresolved-attribute]
            names = [event.event_type.name for event in history]
            view["history"] = {n: names.count(n) for n in sorted(set(names))}
        except Exception as error:  # noqa: BLE001 - recorded as evidence
            view["dapr_error"] = type(error).__name__
            cause = error.__cause__ or error
            code = getattr(cause, "code", None)
            if callable(code):
                view["dapr_error_code"] = str(code())
        return view

    # -- scenarios ---------------------------------------------------------------------------

    def record(self, name: str, passed: bool, **detail: object) -> None:
        self.evidence["scenarios"][name] = {"passed": passed, **detail}
        print(f"{'PASS' if passed else 'FAIL'} {name}", flush=True)
        self.guard(name)

    def s0_no_worker(self) -> None:
        """Before any worker connects, the adapter must fail closed and start nothing."""
        mission = self.mission(self.shop, "s0")
        self.drive(lambda: False, timeout=8)
        rows = self.dispatches(mission)
        ok = bool(rows) and all(
            r["mapping_state"] == "intended" and r["submissions"] == 0 for r in rows
        )
        self.record("no_worker_fails_closed", ok, dispatches=rows)
        self.s0_mission = mission

    def s1_dispatch(self) -> str:
        mission = self.mission(self.shop, "s1")
        done = self.drive(lambda: self.state(self.shop, mission) is MissionState.EVALUATING)
        rows = self.dispatches(mission)
        ok = done and len(rows) == 2 and all(
            r["callback"] == "accepted" and r["effects"] == 1 and r["submissions"] == 1
            and r.get("dapr_status") == "completed" for r in rows
        )  # fmt: skip
        self.record("dispatch_correlation_settlement", ok, mission_state=str(
            self.state(self.shop, mission)), dispatches=rows)  # fmt: skip
        return mission

    def s2_reuse(self, mission: str) -> None:
        with psycopg.connect(self.runtime_url) as conn:
            row = conn.execute(
                "SELECT attempt FROM runtime_dispatches WHERE mission_id = %s "
                "ORDER BY created_at LIMIT 1",
                (mission,),
            ).fetchone()
        assert row is not None
        attempt = decode_attempt(row[0])
        before = self.engine_view(attempt.instance_id)
        request = DispatchRequest(
            attempt.scope.organization_id, attempt.scope.product_id, attempt.mission_id,
            attempt.assignment_id, attempt.operation_key, attempt.attempt, attempt.generation,
            attempt.worker_id, attempt.deadline,
        )  # fmt: skip
        receipt = self.delivery.deliver(request)
        time.sleep(3)
        after_redelivery = self.engine_view(attempt.instance_id)
        # Negative control: schedule the finished ID directly, bypassing the adapter.
        self.engine.start(attempt.instance_id, row[0])
        rerun = {}
        for _ in range(30):
            time.sleep(1)
            rerun = self.engine_view(attempt.instance_id)
            if rerun.get("dapr_status") == "completed" and rerun != after_redelivery:
                break
        self.relay.observe()
        effect = counts(self.target_url, attempt.operation_key)
        ok = (
            receipt is True
            and after_redelivery == before
            and effect == {"submissions": 1, "effects": 1}
        )
        self.record(
            "redelivery_and_upstream_id_reuse",
            ok,
            receipt=receipt,
            before=before,
            after_redelivery=after_redelivery,
            after_direct_reschedule=rerun,
            upstream_reran_finished_id=(
                rerun.get("dapr_output_detail") != before.get("dapr_output_detail")
            ),
            effects=effect,
        )

    def s3_crash_restart(self) -> None:
        mission = self.mission(self.booking, "s3")
        self.drive(lambda: bool(self.dispatches(mission)), timeout=20)
        seed = self.dispatches(mission)[0]
        with psycopg.connect(self.runtime_url) as conn:
            row = conn.execute(
                "SELECT attempt->>'operation_key' FROM runtime_dispatches WHERE mission_id = %s",
                (mission,),
            ).fetchone()
        assert row is not None
        # The marker arms the next submission of this key; the seed may already run, so
        # the scenario uses the order task, which starts only after the seed completes.
        order_key = row[0].rsplit(":", 1)[0] + ":order"
        self.write_private("crash.marker", order_key)
        assert self.worker is not None
        crashed = self.drive(lambda: self.worker is not None and self.worker.poll() is not None,
                             timeout=60)  # fmt: skip
        exit_code = self.worker.poll() if self.worker else None
        mid = counts(self.target_url, order_key)
        self.worker = None
        self.start_worker()  # Replacement worker process.
        done = self.drive(lambda: self.state(self.booking, mission) is MissionState.EVALUATING,
                          timeout=120)  # fmt: skip
        rows = self.dispatches(mission)
        order = next((r for r in rows if r["task"] == "order"), {})
        ok = (
            crashed and done and mid == {"submissions": 1, "effects": 1}
            and order.get("submissions") == 1 and order.get("effects") == 1
            and order.get("dapr_output_detail") == "attached"
        )  # fmt: skip
        self.record("worker_crash_after_commit_and_restart", ok, worker_exit=exit_code,
                    effects_after_crash=mid, seed=seed, dispatches=rows)  # fmt: skip

    def s4_sidecar_restart_replay(self) -> None:
        """Hold an activity in flight, restart the sidecar and crash the worker under it."""
        mission = self.mission(self.shop, "s4")
        key = f"{mission}:1:seed"
        self.hold(key)
        reached = self.drive(self.held, timeout=60)
        pending = self.dispatches(mission)
        self.sh("restart", "-t", "10", self.containers["daprd"])
        worker_exit = self.kill_worker()
        self.release()
        self.wait_sidecar()
        self.start_worker()
        done = self.drive(
            lambda: self.state(self.shop, mission) is MissionState.EVALUATING, timeout=180
        )
        rows = self.dispatches(mission)
        ok = (
            reached
            and done
            and any(r["mapping_state"] == "started" for r in pending)
            and all(r["effects"] == 1 and r["submissions"] == 1 for r in rows)
        )
        self.record(
            "sidecar_restart_and_worker_crash_with_activity_in_flight",
            ok,
            hold_reached=reached,
            worker_exit=worker_exit,
            before_restart=pending,
            dispatches=rows,
        )

    def s5_cancel(self) -> None:
        """Cancel while the activity is in flight but before its intent; nothing is submitted."""
        mission = self.mission(self.booking, "s5")
        self.hold(f"{mission}:1:seed")
        reached = self.drive(self.held, timeout=60)
        current = self.service.missions.get(self.owner, self.org, self.booking, UUID(mission))
        self.service.missions.command(
            self.owner, self.org, self.booking, UUID(mission), uuid4().hex, Command.CANCEL,
            current.revision, {"reason": {"code": "operator_request", "detail": ""}},
        )  # fmt: skip
        with psycopg.connect(self.runtime_url) as conn:

            def stop_sent() -> bool:
                row = conn.execute(
                    "SELECT bool_and(stop_sent) FROM runtime_dispatches WHERE mission_id = %s",
                    (mission,),
                ).fetchone()
                return bool(row and row[0])

            sent = self.drive(stop_sent, timeout=20)
        self.release()
        settled = self.drive(
            lambda: all(r["mapping_state"] == "settled" for r in self.dispatches(mission)),
            timeout=60,
        )
        rows = self.dispatches(mission)
        ok = (
            reached
            and sent
            and settled
            and all(r["submissions"] == 0 for r in rows)
            and all(
                r["callback"] == "accepted" and r.get("dapr_output_detail") == "stop_requested"
                for r in rows
            )
        )
        state = str(self.state(self.booking, mission))
        self.record(
            "cancellation_before_submission",
            ok,
            hold_reached=reached,
            stop_sent=sent,
            mission_state=state,
            dispatches=rows,
        )

    def s6_fallback(self) -> None:
        pinned = self.mission(self.shop, "s6-pinned")
        self.drive(lambda: any(r["callback"] == "accepted" for r in self.dispatches(pinned)),
                   timeout=60)  # fmt: skip
        self.sh("stop", "-t", "10", self.containers["daprd"])
        self.relay_for("in-process")
        fresh = self.mission(self.booking, "s6-fresh")
        executor = AttemptExecutor(self.service, self.store,
                                   Target(self.target_url, str(self.shop)))  # fmt: skip
        local = InProcessWorker(self.journal, executor.execute)

        def fresh_done() -> bool:
            local.run()
            return self.state(self.booking, fresh) is MissionState.EVALUATING

        fresh_ok = self.drive(fresh_done, timeout=30)
        while_down = self.dispatches(pinned)
        self.sh("start", self.containers["daprd"])
        self.wait_sidecar()
        self.stop_worker()
        self.start_worker()
        pinned_ok = self.drive(lambda: self.state(self.shop, pinned) is MissionState.EVALUATING,
                               timeout=120)  # fmt: skip
        pinned_rows, fresh_rows = self.dispatches(pinned), self.dispatches(fresh)
        ok = (
            fresh_ok and pinned_ok
            and {r["engine"] for r in pinned_rows} == {"dapr-workflow"}
            and {r["engine"] for r in fresh_rows} == {"in-process"}
            and all(r["effects"] == 1 for r in pinned_rows + fresh_rows)
        )  # fmt: skip
        self.record("fallback_only_for_new_missions", ok, pinned_while_sidecar_down=while_down,
                    pinned=pinned_rows, fresh=fresh_rows)  # fmt: skip


def main(
    argv: list[str] | None = None,
    podman: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, required=True, help="a path that must not exist")
    parser.add_argument("--evidence", type=Path, default=HERE.parent / "evidence")
    args = parser.parse_args(argv)
    admin = os.environ.get("P45_ADMIN_URL")
    if admin is None:
        parser.error("set P45_ADMIN_URL to the private loopback server's admin URL")
    run = Run(admin, args.scratch, podman)
    try:
        run.create_scratch()
    except OSError as error:
        print(f"refusing scratch {args.scratch}: {type(error).__name__}", file=sys.stderr)
        return 4
    run.evidence["started_at"] = datetime.now(UTC).isoformat()
    status = 1
    try:
        run.guard("before")
        run.preflight()
        run.setup_databases()
        run.start_containers()
        run.guard("started")
        run.seed()
        run.s0_no_worker()
        run.start_worker()
        mission = run.s1_dispatch()
        run.s2_reuse(mission)
        run.s3_crash_restart()
        run.s4_sidecar_restart_replay()
        run.s5_cancel()
        run.s6_fallback()
        status = 0 if all(s["passed"] for s in run.evidence["scenarios"].values()) else 2
    except Exception as error:  # noqa: BLE001 - recorded, then torn down
        run.evidence["harness_error"] = run.redact(f"{type(error).__name__}: {error}")[-2000:]
        print(run.evidence["harness_error"], file=sys.stderr)
    finally:
        run.evidence["cleanup"] = run.teardown()
        run.guard("after")
        run.evidence["finished_at"] = datetime.now(UTC).isoformat()
        args.evidence.mkdir(exist_ok=True)
        out = args.evidence / f"{run.run_id}.json"
        text = json.dumps(run.evidence, indent=2, sort_keys=True, default=str) + "\n"
        out.write_text(run.redact(text))
        print(f"evidence: {out.name} cleanup_ok={run.evidence['cleanup']['ok']}")
    if not run.evidence["cleanup"]["ok"]:
        return 3
    return status


if __name__ == "__main__":
    raise SystemExit(main())
