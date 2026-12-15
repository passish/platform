"""Host harness for the isolated V002 Dapr Workflow operations experiment.

Needs Podman, kind and the Python standard library on the host. Each run creates one
kind cluster ``v002ops-<run>`` on its own ``--internal`` network ``v002ops-<run>-net``,
with a ledger, private kubeconfig and CA material under ``<stage>/runs/<run>/``.
Teardown removes only what that ledger proves the run created (see ownership.py).
``kubectl`` and ``helm`` run inside the kind node through ``podman exec``, so the host
never talks to the API server and no shared kubeconfig is read or written.

Usage: python3 harness/ops.py stage | inventory | down --run-id ID
       python3 harness/ops.py run [--only NAME ...] [--keep] [--initial-ca]
"""

import argparse
import base64
import hashlib
import json
import os
import re
import signal
import string
import subprocess
import sys
import tarfile
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import ownership
from switch_eval import approvals
from switch_eval import evaluate as evaluate_switch

ROOT = Path(__file__).resolve().parents[1]
STAGE = Path(os.environ.get("V002OPS_STAGE", str(ROOT / ".stage")))
EVIDENCE = ROOT / "evidence"
P = "v002ops"
NS = P
APP_IMAGE = f"localhost/{P}-app:dev"
# Per-run unique names, bound by bind(); empty until then so nothing can target a
# fixed or foreign name by accident.
CLUSTER = NODE = NET = ""
KUBECONFIG = Path("/nonexistent")
RUN: ownership.Names | None = None
LEDGER: ownership.Ledger | None = None
KIND_NODE = (
    "docker.io/kindest/node:v1.37.0"
    "@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5"
)
DAPR_OLD, DAPR_NEW = "1.18.12", "1.19.3"
DAPR_PARTS = ("injector", "operator", "placement", "scheduler", "sentry", "daprd")
HELM = "4.3.3"
HELM_URL = f"https://get.helm.sh/helm-v{HELM}-linux-arm64.tar.gz"
CHART_REPO = "https://dapr.github.io/helm-charts"
IMAGES = [
    *(f"ghcr.io/dapr/{part}:{v}" for v in (DAPR_OLD, DAPR_NEW) for part in DAPR_PARTS),
    "docker.io/library/postgres:19.0-alpine3.25",
]
# Applied to every Dapr install and upgrade. Metrics are off; workload certificates are
# short-lived on purpose so that automatic renewal happens during the run.
DAPR_VALUES = [
    "global.prometheus.enabled=false",
    "global.mtls.workloadCertTTL=4m",
    "global.mtls.allowedClockSkew=1m",
    "dapr_scheduler.cluster.storageSize=1Gi",
    "dapr_placement.cluster.forceInMemoryLog=false",
]
KUBE_ADMIN = "/etc/kubernetes/admin.conf"


def sh(*args: str, check: bool = True, timeout: float = 300, stdin: bytes | None = None) -> str:
    proc = subprocess.run(args, capture_output=True, input=stdin, timeout=timeout)
    out, err = proc.stdout.decode(errors="replace"), proc.stderr.decode(errors="replace")
    if check and proc.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:6])}: {err.strip()[-1200:] or out.strip()[-600:]}")
    return out.strip()


def podman(*args: str, check: bool = True, timeout: float = 300) -> str:
    return sh("podman", *args, check=check, timeout=timeout)


def node(*args: str, check: bool = True, timeout: float = 300, stdin: bytes | None = None) -> str:
    return sh("podman", "exec", "-i", NODE, *args, check=check, timeout=timeout, stdin=stdin)


def k(*args: str, check: bool = True, timeout: float = 300, stdin: bytes | None = None) -> str:
    return node(
        "kubectl", f"--kubeconfig={KUBE_ADMIN}", *args, check=check, timeout=timeout, stdin=stdin
    )


def helm(*args: str, timeout: float = 600) -> str:
    return node("helm", f"--kubeconfig={KUBE_ADMIN}", *args, timeout=timeout)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bind(run_id: str) -> ownership.Names:
    global CLUSTER, NODE, NET, KUBECONFIG, RUN
    n = ownership.names(run_id, STAGE)
    RUN = n
    CLUSTER, NODE, NET, KUBECONFIG = n.cluster, n.node, n.network, n.kubeconfig
    return n


def runtime() -> ownership.SubprocessRuntime:
    return ownership.SubprocessRuntime(kind_env())


def kind_env() -> dict[str, str]:
    return {
        **os.environ,
        "KIND_EXPERIMENTAL_PROVIDER": "podman",
        "KIND_EXPERIMENTAL_PODMAN_NETWORK": NET,
        "KUBECONFIG": str(KUBECONFIG),
    }


# --- staging (the only online step) ----------------------------------------------------
def stage() -> None:
    """Stage into a fresh, empty directory only. Never reuses or overwrites anything.

    Partial earlier stages are not trusted: a non-empty stage directory is refused.
    Images already present are reused, not re-pulled (a pull could move a shared tag),
    and the app image is never rebuilt over an existing tag. Every staged file is hashed
    into the manifest, and `run` verifies those hashes before use.
    """
    if STAGE.exists() and any(STAGE.iterdir()):
        raise ownership.Refused(f"{STAGE} is not empty; stage into a new V002OPS_STAGE")
    if image_exists(APP_IMAGE):
        raise ownership.Refused(f"{APP_IMAGE} already exists; not rebuilding over it")
    STAGE.mkdir(parents=True, exist_ok=True)
    with (STAGE / "preexisting-images.txt").open("x") as out:
        out.write(podman("images", "--format", "{{.Repository}}:{{.Tag}}") + "\n")
    charts = STAGE / "charts"
    charts.mkdir()
    for v in (DAPR_OLD, DAPR_NEW):
        sh("helm", "pull", "dapr", "--repo", CHART_REPO, "--version", v, "-d", str(charts))
    helm_tgz = STAGE / f"helm-v{HELM}-linux-arm64.tar.gz"
    sh("curl", "-fsSL", "-o", str(helm_tgz), HELM_URL)
    expected = sh("curl", "-fsSL", HELM_URL + ".sha256sum").split()[0]
    if sha256(helm_tgz) != expected:
        raise RuntimeError("helm archive checksum mismatch; stage directory left for review")
    with tarfile.open(helm_tgz) as tar:
        member = tar.extractfile("linux-arm64/helm")
        assert member is not None
        with (STAGE / "helm").open("xb") as out:
            out.write(member.read())
    reused = []
    for image in [*IMAGES, KIND_NODE]:
        if image_exists(image):
            reused.append(image)
        else:
            podman("pull", "-q", image, timeout=900)
    podman(
        "build",
        "-q",
        "-t",
        APP_IMAGE,
        "-f",
        str(ROOT / "images/app.Containerfile"),
        str(ROOT),
        timeout=900,
    )
    archives = STAGE / "images"
    archives.mkdir()
    manifest: dict[str, Any] = {
        "staged_at": now(),
        "images": {},
        "files": {},
        "reused_images": reused,
    }
    for image in [*IMAGES, APP_IMAGE]:
        tar = STAGE / archive_name(image)
        podman("save", "-q", "-o", str(tar), image, timeout=900)
        manifest["images"][image] = {
            "id": podman("image", "inspect", image, "--format", "{{.Id}}"),
            "repo_digests": podman("image", "inspect", image, "--format", "{{.RepoDigests}}"),
        }
    manifest["images"][KIND_NODE] = {"pinned": KIND_NODE.split("@")[1]}
    for name in required_files():
        manifest["files"][name] = sha256(STAGE / name)
    with (STAGE / "manifest.json").open("x") as out:
        out.write(json.dumps(manifest, indent=2))
    print(json.dumps(manifest, indent=2))


def archive_name(image: str) -> str:
    return "images/" + re.sub(r"[^A-Za-z0-9.]+", "_", image) + ".tar"


def required_files() -> list[str]:
    """Every file a complete stage must have (relative to the stage directory)."""
    return sorted(
        [
            *(f"charts/dapr-{v}.tgz" for v in (DAPR_OLD, DAPR_NEW)),
            *(archive_name(image) for image in [*IMAGES, APP_IMAGE]),
            f"helm-v{HELM}-linux-arm64.tar.gz",
            "helm",
        ]
    )


def staged_files() -> list[Path]:
    """Required files plus any other chart or image archive present (which is refused)."""
    found = {*(STAGE / "charts").glob("*.tgz"), *(STAGE / "images").glob("*.tar")}
    return sorted(found | {STAGE / f for f in required_files()})


def verify_stage() -> dict[str, Any]:
    """Refuse a stage whose files do not match its manifest exactly (no partial stages)."""
    path = STAGE / "manifest.json"
    if not path.is_file():
        raise ownership.Refused(f"{STAGE} has no manifest; stage first")
    manifest = json.loads(path.read_text())
    want = manifest.get("files", {})
    have = {str(f.relative_to(STAGE)) for f in staged_files() if f.is_file()}
    required = set(required_files())
    problems = sorted((required ^ set(want)) | (set(want) ^ have))
    if problems:
        raise ownership.Refused(f"stage files differ from manifest or are missing: {problems}")
    bad = [name for name, digest in want.items() if sha256(STAGE / name) != digest]
    if bad:
        raise ownership.Refused(f"stage files changed since staging: {bad}")
    return manifest


def image_exists(image: str) -> bool:
    rc = subprocess.run(["podman", "image", "exists", image], capture_output=True).returncode
    if rc not in (0, 1):
        raise ownership.Refused(f"cannot check image {image}")
    return rc == 0


def inventory() -> None:
    """Read-only: list staged images and files. The harness never removes images.

    The image store is shared; removing any image is a manual, individually verified
    decision outside this harness.
    """
    pre = (
        set((STAGE / "preexisting-images.txt").read_text().split())
        if (STAGE / "preexisting-images.txt").exists()
        else set()
    )
    for image in [*IMAGES, APP_IMAGE, KIND_NODE]:
        print(
            json.dumps(
                {
                    "image": image,
                    "present": image_exists(image),
                    "present_before_staging": image.split("@")[0] in pre,
                }
            )
        )
    for f in sorted(p for p in STAGE.rglob("*") if p.is_file()):
        print(json.dumps({"file": str(f.relative_to(STAGE)), "bytes": f.stat().st_size}))


# --- evidence ----------------------------------------------------------------------------
@dataclass
class Scenario:
    name: str
    started: float = field(default_factory=time.monotonic)
    timeline: list[dict[str, Any]] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)

    def note(self, event: str, **data: object) -> None:
        entry = {"t": round(time.monotonic() - self.started, 1), "event": event, **data}
        self.timeline.append(entry)
        print(json.dumps({"scenario": self.name, **entry}, default=str)[:600], flush=True)

    def check(self, name: str, ok: bool, observed: object = None) -> bool:
        self.checks.append({"check": name, "ok": bool(ok), "observed": observed})
        print(json.dumps({"scenario": self.name, "check": name, "ok": bool(ok)}), flush=True)
        return ok

    def result(self) -> dict[str, Any]:
        return {
            "scenario": self.name,
            "passed": all(c["ok"] for c in self.checks) and bool(self.checks),
            "duration_s": round(time.monotonic() - self.started, 1),
            "checks": self.checks,
            "data": self.data,
            "timeline": self.timeline,
        }


# --- cluster operations ---------------------------------------------------------------
class Ops:
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.out = EVIDENCE / run_id
        self.out.mkdir(parents=True, exist_ok=True)
        self.resources: list[dict[str, Any]] = []
        self.ca: tuple[str, str] | None = None  # (name, root fingerprint) when Helm-managed
        self.initial_ca = False
        self.version = DAPR_OLD

    # infrastructure
    def up(self, sc: Scenario) -> None:
        assert RUN is not None and LEDGER is not None
        podman(
            "network",
            "create",
            "--internal",
            "--label",
            f"{ownership.RUN_LABEL}={self.run_id}",
            NET,
        )
        ownership.record_network(runtime(), RUN, LEDGER)
        sc.note("network", internal=podman("network", "inspect", NET, "--format", "{{.Internal}}"))
        cfg = RUN.run_dir / "kind.yaml"
        cfg.write_text(
            "kind: Cluster\napiVersion: kind.x-k8s.io/v1alpha4\n"
            f"name: {CLUSTER}\nnodes:\n- role: control-plane\n  image: {KIND_NODE}\n"
        )
        t0 = time.monotonic()
        ownership.create_and_capture(
            runtime(),
            RUN,
            LEDGER,
            lambda: subprocess.run(
                ["kind", "create", "cluster", "--config", str(cfg), "--wait", "4m", "--retain"],
                env=kind_env(),
                check=True,
                capture_output=True,
                timeout=600,
            ),
        )
        sc.note("kind-created", seconds=round(time.monotonic() - t0, 1))
        sc.data["service_route"] = service_route()
        sc.data["egress_node"] = self.egress_probe()
        sc.check(
            "egress blocked from node", sc.data["egress_node"]["blocked"], sc.data["egress_node"]
        )
        t0 = time.monotonic()
        for tar in sorted((STAGE / "images").glob("*.tar")):
            subprocess.run(
                ["kind", "load", "image-archive", str(tar), "--name", CLUSTER],
                env=kind_env(),
                check=True,
                capture_output=True,
                timeout=900,
            )
        sc.note("images-loaded", seconds=round(time.monotonic() - t0, 1))
        podman("cp", str(STAGE / "helm"), f"{NODE}:/usr/local/bin/helm")
        node("chmod", "0755", "/usr/local/bin/helm")
        node("mkdir", "-p", "/root/charts")
        for chart in (STAGE / "charts").glob("*.tgz"):
            podman("cp", str(chart), f"{NODE}:/root/charts/{chart.name}")
        sc.data["helm_version"] = helm("version", "--short")
        t0 = time.monotonic()
        if self.initial_ca:
            self.use_ca("ca1")
            sc.data["initial_custom_ca_fingerprint"] = self.ca[1] if self.ca else None
        self.dapr_install(DAPR_OLD)
        sc.note("dapr-installed", version=DAPR_OLD, seconds=round(time.monotonic() - t0, 1))
        k("apply", "-f", "-", stdin=(ROOT / "deploy/base.yaml").read_bytes())
        init = (
            "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: pg-init, namespace: v002ops}\n"
            "data:\n"
            + "".join(
                f"  {name}: |\n" + "".join(f"    {line}\n" for line in src.read_text().splitlines())
                for name, src in (
                    ("init.sh", ROOT / "sql/init.sh"),
                    ("target.sql.in", ROOT / "sql/target.sql"),
                )
            )
        )
        k("apply", "-f", "-", stdin=init.encode())
        k("rollout", "status", "-n", NS, "statefulset/pg", "--timeout=180s", timeout=200)
        self.wait_pg()
        self.deploy_worker("v1", 2)
        sc.data["versions"] = self.versions()

    def use_ca(self, name: str) -> None:
        """Generate a CA in the stage dir and copy it into the node; keys never leave them."""
        workdir = run_ca_dir(name)
        certs = _new_ca(workdir)
        node("mkdir", "-p", f"/root/ca/{name}")
        for fname in certs:
            podman("cp", str(workdir / fname), f"{NODE}:/root/ca/{name}/{fname}")
        self.ca = (name, _fingerprint(certs["ca.crt"]))

    def egress_probe(self) -> dict[str, Any]:
        dns = node("sh", "-c", "getent hosts example.com || echo DNS_FAILED", check=False)
        tcp = node(
            "sh",
            "-c",
            "timeout 3 bash -c 'echo > /dev/tcp/1.1.1.1/443' 2>&1"
            " && echo TCP_OPEN || echo TCP_BLOCKED",
            check=False,
        )
        return {
            "dns": dns[-120:],
            "tcp": tcp[-120:],
            "blocked": "DNS_FAILED" in dns and "TCP_BLOCKED" in tcp,
        }

    def dapr_install(self, version: str, extra: Iterable[str] = ()) -> None:
        """helm upgrade --install from the staged chart, CRDs applied first (helm skips them)."""
        node(
            "sh",
            "-c",
            f"rm -rf /root/crds && mkdir -p /root/crds && tar -xzf "
            f"/root/charts/dapr-{version}.tgz -C /root/crds dapr/crds",
        )
        k("apply", "--server-side", "--force-conflicts", "-f", "/root/crds/dapr/crds")
        sets = [arg for v in [*DAPR_VALUES, *extra] for arg in ("--set", v)]
        if self.ca:  # supported Helm path: one set of values renders Secret and ConfigMap
            d = f"/root/ca/{self.ca[0]}"
            sets += [
                "--set-file",
                f"dapr_sentry.tls.root.certPEM={d}/ca.crt",
                "--set-file",
                f"dapr_sentry.tls.issuer.certPEM={d}/issuer.crt",
                "--set-file",
                f"dapr_sentry.tls.issuer.keyPEM={d}/issuer.key",
            ]
        self.version = version
        helm(
            "upgrade",
            "--install",
            "dapr",
            f"/root/charts/dapr-{version}.tgz",
            "-n",
            "dapr-system",
            "--create-namespace",
            "--wait",
            "--timeout",
            "8m",
            *sets,
            timeout=700,
        )

    def wait_pg(self) -> None:
        for _ in range(60):
            if "accepting" in k(
                "exec",
                "-n",
                NS,
                "pg-0",
                "--",
                "pg_isready",
                "-U",
                "v002ops",
                "-d",
                "target",
                check=False,
            ):
                return
            time.sleep(2)
        raise RuntimeError("postgres not ready")

    def deploy_worker(self, variant: str, replicas: int, wait: bool = True) -> None:
        tpl = string.Template((ROOT / "deploy/worker.yaml").read_text())
        k("apply", "-f", "-", stdin=tpl.substitute(variant=variant, replicas=replicas).encode())
        if wait:
            self.rollout()

    def rollout(self, timeout: int = 300) -> None:
        k(
            "rollout",
            "status",
            "-n",
            NS,
            "deploy/worker",
            f"--timeout={timeout}s",
            timeout=timeout + 20,
        )
        # Wait until only the desired pods remain (terminating pods hold old code).
        for _ in range(60):
            pods = self.worker_pods()
            if pods and all(p["ready"] and not p["terminating"] for p in pods):
                return
            time.sleep(2)
        raise RuntimeError(f"worker pods not settled: {self.worker_pods()}")

    def restart_workers(self) -> None:
        k("rollout", "restart", "-n", NS, "deploy/worker")
        self.rollout()

    def worker_pods(self) -> list[dict[str, Any]]:
        raw = json.loads(k("get", "pods", "-n", NS, "-l", "app=worker", "-o", "json"))
        pods = []
        for item in raw["items"]:
            statuses = item["status"].get("containerStatuses", [])
            images = {c["name"]: c["image"] for c in item["spec"]["containers"]}
            env = {e["name"]: e.get("value") for e in item["spec"]["containers"][0]["env"]}
            pods.append(
                {
                    "name": item["metadata"]["name"],
                    "ready": bool(statuses)
                    and all(s["ready"] for s in statuses)
                    and "daprd" in images,
                    "terminating": "deletionTimestamp" in item["metadata"],
                    "daprd": images.get("daprd", "").rsplit(":", 1)[-1],
                    "variant": env.get("WORKFLOW_VARIANT"),
                }
            )
        return pods

    def versions(self) -> dict[str, Any]:
        raw = json.loads(k("get", "pods", "-n", "dapr-system", "-o", "json"))
        cp = sorted({c["image"] for i in raw["items"] for c in i["spec"]["containers"]})
        return {"control_plane": cp, "workers": self.worker_pods()}

    def ctl_async(self, *args: str) -> subprocess.Popen[str]:
        """Start one ctl call without waiting (used while a control-plane part is down)."""
        pod = next(p["name"] for p in self.worker_pods() if p["ready"] and not p["terminating"])
        return subprocess.Popen(
            [
                "podman",
                "exec",
                NODE,
                "kubectl",
                f"--kubeconfig={KUBE_ADMIN}",
                "exec",
                "-n",
                NS,
                pod,
                "-c",
                "app",
                "--",
                "python",
                "-m",
                "v002ops.ctl",
                *args,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def ctl(self, *args: str, attempts: int = 15) -> dict[str, Any]:
        last = ""
        for _ in range(attempts):
            pods = [p for p in self.worker_pods() if p["ready"] and not p["terminating"]]
            if pods:
                try:
                    out = self._ctl_once(pods[0]["name"], args)
                except subprocess.TimeoutExpired as error:
                    # Unknown outcome: never retried blindly (an approval may have landed).
                    raise RuntimeError(f"ctl {args[:2]} timed out; outcome unknown") from error
                line = out.splitlines()[-1] if out else ""
                if line.startswith("{"):
                    result = json.loads(line)
                    if "error" not in result or "UNAVAILABLE" not in result.get("detail", ""):
                        return result
                last = out[-300:]
            time.sleep(3)
        raise RuntimeError(f"ctl {args[:2]} failed: {last}")

    @staticmethod
    def _ctl_once(pod: str, args: tuple[str, ...]) -> str:
        return k(
            "exec",
            "-n",
            NS,
            pod,
            "-c",
            "app",
            "--",
            "python",
            "-m",
            "v002ops.ctl",
            *args,
            check=False,
            timeout=120,
        )

    def states(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        out = self.ctl("status", "--ids", ",".join(ids))
        if "states" not in out:
            raise RuntimeError(f"status failed: {out}")
        return {s["id"]: s for s in out["states"]}

    def wait_states(
        self, ids: list[str], want: Callable[[dict[str, Any]], bool], timeout: float
    ) -> tuple[bool, dict[str, dict[str, Any]]]:
        deadline = time.monotonic() + timeout
        states: dict[str, dict[str, Any]] = {}
        while time.monotonic() < deadline:
            try:
                states = self.states(ids)
            except RuntimeError as error:
                states = {"error": {"detail": str(error)[:300]}}
            else:
                if all(want(s) for s in states.values()):
                    return True, states
            time.sleep(3)
        return False, states

    def schedule(self, ids: list[str], **data: object) -> dict[str, Any]:
        return self.ctl("schedule", "--ids", ",".join(ids), "--input", json.dumps(data))

    def awaiting(self, ids: list[str], timeout: float = 120) -> tuple[bool, Any]:
        return self.wait_states(
            ids,
            lambda s: (
                s.get("status") == "RUNNING"
                and "awaiting-approval" in (s.get("custom_status") or "")
            ),
            timeout,
        )

    def completed(self, ids: list[str], timeout: float = 180) -> tuple[bool, Any]:
        return self.wait_states(ids, lambda s: s.get("status") == "COMPLETED", timeout)

    def counts(self, prefix: str) -> list[dict[str, Any]]:
        return self.ctl("counts", "--prefix", prefix)["counts"]

    def exactly_once(self, sc: Scenario, prefix: str, ids: list[str]) -> None:
        rows = self.counts(prefix)
        sc.data[f"counts:{prefix}"] = rows
        per = {(r["instance_id"], r["step"]): r for r in rows}
        missing = [(i, s) for i in ids for s in ("prepare", "commit") if (i, s) not in per]
        dup = [r for r in rows if r["effects"] != 1]
        sc.check(
            f"{prefix}: each step has exactly one effect",
            not missing and not dup,
            {"missing": missing, "not_one": dup},
        )

    # resources --------------------------------------------------------------------------
    def snapshot(self, label: str) -> dict[str, Any]:
        total = json.loads(podman("stats", "--no-stream", "--format", "json", NODE) or "[]")
        stats = json.loads(node("crictl", "stats", "-o", "json"))
        per: dict[str, dict[str, float]] = {}
        for s in stats.get("stats", []):
            labels = s["attributes"]["labels"]
            pod = re.sub(
                r"-[a-z0-9]{8,10}-[a-z0-9]{5}$", "", labels.get("io.kubernetes.pod.name", "")
            )
            key = "/".join(
                (
                    labels.get("io.kubernetes.pod.namespace", ""),
                    pod,
                    labels.get("io.kubernetes.container.name", ""),
                )
            )
            mem = int(s.get("memory", {}).get("workingSetBytes", {}).get("value", 0))
            agg = per.setdefault(key, {"containers": 0, "working_set_mib": 0.0})
            agg["containers"] += 1
            agg["working_set_mib"] = round(agg["working_set_mib"] + mem / 2**20, 1)
        disk = node(
            "sh",
            "-c",
            "du -sk /var/local-path-provisioner/* 2>/dev/null | "
            "sed 's#/var/local-path-provisioner/pvc-[0-9a-f-]*_##'",
            check=False,
        )
        db = k(
            "exec",
            "-n",
            NS,
            "pg-0",
            "--",
            "psql",
            "-U",
            "v002ops",
            "-d",
            "postgres",
            "-tAc",
            "select datname, pg_database_size(datname) from pg_database "
            "where datname in ('dapr','target')",
            check=False,
        )
        snap = {
            "label": label,
            "at": now(),
            "node": {
                key: t.get(key)
                for t in total[:1]
                for key in ("cpu_percent", "mem_usage", "CPU", "MemUsage")
            },
            "containers": dict(sorted(per.items())),
            "pvc_kib": dict(line.split("\t")[::-1] for line in disk.splitlines() if "\t" in line),
            "db_bytes": dict(line.split("|") for line in db.splitlines() if "|" in line),
        }
        self.resources.append(snap)
        return snap

    def daprd_log_lines(self, pattern: str, limit: int = 40) -> list[str]:
        out: list[str] = []
        for pod in self.worker_pods():
            logs = k("logs", "-n", NS, pod["name"], "-c", "daprd", check=False, timeout=60)
            out += [
                f"{pod['name']}: {redact(line)[:300]}"
                for line in logs.splitlines()
                if re.search(pattern, line, re.IGNORECASE)
            ]
        return out[-limit:]


def service_route() -> str:
    """Route the Service CIDR inside the node's own network namespace.

    On an --internal network the node has no default route, so host-network components
    (kube-apiserver calling the Dapr injector webhook) get ENETUNREACH for ClusterIPs and
    the webhook fails open: pods start without a sidecar. Lost on node restart.
    """
    node("ip", "route", "replace", "10.96.0.0/16", "dev", "eth0")
    return node("ip", "route", "show", "10.96.0.0/16")


def redact(line: str) -> str:
    return re.sub(r"password=\S+", "password=<redacted>", line)


def run_ca_dir(name: str) -> Path:
    """A fresh CA directory owned by this run, recorded before any key is written."""
    assert RUN is not None and LEDGER is not None
    LEDGER.ca_dirs.append(name)
    LEDGER.save(RUN)
    return RUN.run_dir / "ca" / name


def down(run_id: str) -> dict[str, Any]:
    """Tear down exactly what this run's ledger proves it created; fail closed otherwise."""
    n = bind(run_id)
    report = ownership.teardown(runtime(), n).as_dict()
    result = {"at": now(), "run_id": run_id, **report}
    print(json.dumps(result), flush=True)
    return result


# --- scenarios ---------------------------------------------------------------------------
def ids(prefix: str, n: int) -> list[str]:
    return [f"{prefix}-{i}" for i in range(1, n + 1)]


def s_runtime_upgrade(ops: Ops, sc: Scenario) -> None:
    wf, tm = ids("up", 6), ["up-t1"]
    sc.data["before"] = ops.versions()
    ops.schedule(wf)
    ops.schedule(tm, timer_s=150)
    ok, st = ops.awaiting(wf)
    sc.check("instances waiting for approval on old runtime", ok, st)
    ops.ctl("approve", "--ids", "up-t1")  # buffered while the durable timer is pending
    t0 = time.monotonic()
    ops.dapr_install(DAPR_NEW)
    sc.note("control-plane-upgraded", seconds=round(time.monotonic() - t0, 1))
    sc.data["mixed"] = ops.versions()
    try:
        mixed_status = ops.states(wf[:1])
    except RuntimeError as error:
        mixed_status = {"error": str(error)[:200]}
    sc.data["status_via_old_sidecar_new_control_plane"] = mixed_status
    t0 = time.monotonic()
    ops.restart_workers()
    sc.note("sidecars-upgraded", seconds=round(time.monotonic() - t0, 1))
    sc.data["after"] = ops.versions()
    sc.check(
        "all sidecars on new runtime",
        all(p["daprd"] == DAPR_NEW for p in sc.data["after"]["workers"]),
        sc.data["after"]["workers"],
    )
    ok, st = ops.awaiting(wf, timeout=60)
    sc.check("in-flight waits survive upgrade", ok, st)
    ops.ctl("approve", "--ids", ",".join(wf))
    ok, st = ops.completed(wf)
    sc.check("approved instances complete after upgrade", ok, st)
    ok, st = ops.completed(tm, timeout=240)
    sc.check("durable timer created before upgrade fires after it", ok, st)
    ops.exactly_once(sc, "up-", wf + tm)


def s_runtime_rollback(ops: Ops, sc: Scenario) -> None:
    wf = ids("rb", 4)
    ops.schedule(wf)
    ok, st = ops.awaiting(wf)
    sc.check("instances waiting on new runtime", ok, st)
    sc.data["helm_history_before"] = helm("history", "dapr", "-n", "dapr-system")
    t0 = time.monotonic()
    # Roll back by installing the older staged chart (CRDs stay at the newer schema).
    ops.dapr_install(DAPR_OLD)
    ops.restart_workers()
    sc.note("rolled-back", seconds=round(time.monotonic() - t0, 1))
    sc.data["after_rollback"] = ops.versions()
    sc.check(
        "sidecars on old runtime",
        all(p["daprd"] == DAPR_OLD for p in sc.data["after_rollback"]["workers"]),
        sc.data["after_rollback"]["workers"],
    )
    ok, st = ops.awaiting(wf, timeout=60)
    sc.check("waits started on new runtime visible after rollback", ok, st)
    ops.ctl("approve", "--ids", ",".join(wf))
    ok, st = ops.completed(wf, timeout=120)
    sc.check("instances started on new runtime complete on old runtime", ok, st)
    ops.exactly_once(sc, "rb-", wf)
    ops.dapr_install(DAPR_NEW)
    ops.restart_workers()
    sc.data["restored"] = ops.versions()
    sc.data["helm_history_after"] = helm("history", "dapr", "-n", "dapr-system")


def s_app_patch_upgrade(ops: Ops, sc: Scenario) -> None:
    old, new = ids("pv-old", 4), ids("pv-new", 4)
    ops.schedule(old)
    ok, st = ops.awaiting(old)
    sc.check("v1 instances waiting", ok, st)
    t0 = time.monotonic()
    ops.deploy_worker("v2", 2)
    sc.note("rolled-to-v2", seconds=round(time.monotonic() - t0, 1))
    ops.schedule(new)
    ok, st = ops.awaiting(new)
    sc.check("v2 instances waiting", ok, st)
    ops.ctl("approve", "--ids", ",".join(old + new))
    ok, st = ops.completed(old + new)
    sc.check("all complete after patched upgrade", ok, st)
    rows = ops.counts("pv-")
    prep = {r["instance_id"]: r["made_by"] for r in rows if r["step"] == "prepare"}
    sc.check(
        "in-flight v1 histories kept the original prepare activity",
        all(prep.get(i, "").startswith("effect@v1") for i in old),
        prep,
    )
    sc.check(
        "new instances took the patched branch",
        all(prep.get(i, "").startswith("effect_v2@v2") for i in new),
        prep,
    )
    sc.data["history_new"] = ops.ctl("history", "--ids", new[0])
    ops.exactly_once(sc, "pv-", old + new)


def s_incompatible_unpatched(ops: Ops, sc: Scenario) -> None:
    """Unpatched change to an already-executed step, then the recovery options.

    full1 (r12151017a40d) expected redeploying compatible code to recover the instances.
    It did not: a changed activity name fails the instance terminally. This scenario now
    records that behaviour and tries rerun_workflow_from_event as the recovery path.
    """
    wf = ids("un", 3)
    ops.deploy_worker("v1", 2)
    ops.schedule(wf)
    ok, st = ops.awaiting(wf)
    sc.check("v1 instances waiting", ok, st)
    ops.deploy_worker("v2unsafe", 2)
    ops.ctl("approve", "--ids", ",".join(wf))
    ok, st = ops.wait_states(wf, lambda s: s.get("status") in ("FAILED", "STALLED"), 60)
    sc.data["after_unsafe_change"] = st
    sc.check(
        "unpatched activity change fails in-flight instances with NonDeterminismError",
        ok and all("NonDeterminism" in (s.get("failure") or "") for s in st.values()),
        st,
    )
    sc.data["history_unsafe"] = ops.ctl("history", "--ids", wf[0])
    ops.deploy_worker("v2", 2)
    time.sleep(30)
    st = ops.states(wf)
    sc.data["after_redeploy"] = st
    sc.check(
        "FAILED is terminal: redeploying compatible code does not revive the instances",
        all(s["status"] == "FAILED" for s in st.values()),
        st,
    )
    reruns: dict[str, Any] = {}
    for i in wf:
        history = ops.ctl("history", "--ids", i)["history"][i]
        timers = [h.split(":")[0] for h in history if ":TIMER_CREATED:" in h]
        reruns[i] = ops.ctl("rerun", "--ids", i, "--event", timers[-1], "--new-id", f"{i}-r")
    sc.data["reruns"] = reruns
    new = [f"{i}-r" for i in wf]
    # A rerun does not carry the custom status forward (observed in r12151041f780), so wait
    # for RUNNING and record the custom status separately.
    ok, st = ops.wait_states(new, lambda s: s.get("status") == "RUNNING", 90)
    sc.check("rerun from the approval wait creates running instances", ok, st)
    sc.data["rerun_custom_status"] = {i: s.get("custom_status") for i, s in st.items()}
    # RUNNING alone does not show a wait: give it time, then check independent records.
    time.sleep(10)
    before = {(r["instance_id"], r["step"]) for r in ops.counts("un-")}
    sc.data["rerun_history_before_approval"] = ops.ctl("history", "--ids", ",".join(new))
    sc.check(
        "rerun instances made no commit attempt before approval (target records)",
        not any((i, "commit") in before for i in new),
        sorted(before),
    )
    ops.ctl("approve", "--ids", ",".join(new))
    ok, st = ops.completed(new)
    sc.check("rerun instances complete under compatible code", ok, st)
    rows = ops.counts("un-")
    sc.data["counts:un-"] = rows
    per = {(r["instance_id"], r["step"]): r["effects"] for r in rows}
    sc.check(
        "rerun replays prepare: one prepare effect per original, one commit per rerun",
        all(per.get((i, "prepare")) == 1 and (f"{i}-r", "prepare") not in per for i in wf)
        and all(per.get((f"{i}-r", "commit")) == 1 for i in wf)
        and not any((i, "commit") in per for i in wf),
        rows,
    )


def s_rollback_and_drain(ops: Ops, sc: Scenario) -> None:
    nd, dr = ids("rd", 3), ids("dr", 2)
    ops.deploy_worker("v2", 2)
    ops.schedule(nd)
    ok, st = ops.awaiting(nd)
    sc.check("v2 instances waiting", ok, st)
    ops.deploy_worker("v1", 2)
    ops.ctl("approve", "--ids", ",".join(nd))
    ok, st = ops.completed(nd, timeout=45)
    sc.data["undrained_rollback"] = st
    sc.check("undrained code rollback does not complete v2 histories", not ok, st)
    ops.deploy_worker("v2", 2)
    ok, st = ops.completed(nd, timeout=120)
    sc.data["after_roll_forward"] = st
    sc.check("rolling forward again recovers them", ok, st)
    # Drained rollback: finish every v2 instance, verify none in flight, then roll back.
    ops.schedule(dr[:1])
    ok, _ = ops.awaiting(dr[:1])
    ops.ctl("approve", "--ids", dr[0])
    ok, st = ops.completed(dr[:1])
    listed = ops.ctl("list", "--prefix", "")["listed"]
    open_ = [
        s
        for s in ops.states(listed).values()
        if s["status"] not in ("COMPLETED", "TERMINATED", "FAILED")
    ]
    sc.data["open_before_drained_rollback"] = open_
    sc.check("drain leaves no open instance", not open_, open_)
    ops.deploy_worker("v1", 2)
    ops.schedule(dr[1:])
    ok, _ = ops.awaiting(dr[1:])
    ops.ctl("approve", "--ids", dr[1])
    ok, st = ops.completed(dr[1:])
    sc.check("work continues after drained rollback", ok, st)
    ops.exactly_once(sc, "dr-", dr)
    rows = ops.counts("rd-")
    sc.data["counts:rd-"] = rows
    sc.check("rd: no step repeated its effect", all(r["effects"] == 1 for r in rows), rows)
    ops.deploy_worker("v2", 2)


def s_worker_failover(ops: Ops, sc: Scenario) -> None:
    wf = ids("fo", 6)
    ops.schedule(wf, commit_sleep=10)
    ok, st = ops.awaiting(wf)
    sc.check("instances waiting", ok, st)
    ops.ctl("approve", "--ids", ",".join(wf))
    time.sleep(4)
    rows = ops.ctl("counts", "--prefix", "fo-")["counts"]
    attempts = k(
        "exec",
        "-n",
        NS,
        "pg-0",
        "--",
        "psql",
        "-U",
        "v002ops",
        "-d",
        "target",
        "-tAc",
        "select pod, count(*) from attempts where instance_id like 'fo-%' and step='commit'"
        " group by pod order by 2 desc",
    )
    sc.data["commit_attempts_by_pod_before_kill"] = attempts
    victim = attempts.split("|")[0] if "|" in attempts else ops.worker_pods()[0]["name"]
    t0 = time.monotonic()
    k("delete", "pod", "-n", NS, victim, "--grace-period=0", "--force", check=False)
    sc.note("worker-force-deleted", pod=victim, rows_before=len(rows))
    ok, st = ops.completed(wf, timeout=240)
    sc.data["recovery_s"] = round(time.monotonic() - t0, 1)
    sc.check("all instances complete after abrupt worker loss", ok, st)
    rows = ops.counts("fo-")
    sc.data["counts:fo-"] = rows
    sc.check(
        "every step has at least one effect",
        all(r["effects"] >= 1 for r in rows) and len(rows) == 12,
        rows,
    )
    sc.data["repeated_commit_effects"] = [r for r in rows if r["effects"] > 1]
    sc.data["repeated_commit_attempts"] = [r for r in rows if r["attempts"] > 1]
    ops.rollout()


def _cert_info(ops: Ops) -> dict[str, Any]:
    raw = k(
        "get", "secret", "dapr-trust-bundle", "-n", "dapr-system", "-o", "jsonpath={.data.ca\\.crt}"
    )
    pem = subprocess.run(["base64", "-d"], input=raw.encode(), capture_output=True).stdout
    text = subprocess.run(
        ["openssl", "x509", "-noout", "-subject", "-enddate", "-fingerprint", "-sha256"],
        input=pem,
        capture_output=True,
    ).stdout.decode()
    distributed = k(
        "get",
        "configmap",
        "dapr-root-ca.crt",
        "-n",
        NS,
        "-o",
        "jsonpath={.data.ca\\.crt}",
        check=False,
    )
    fp = subprocess.run(
        ["openssl", "x509", "-noout", "-fingerprint", "-sha256"],
        input=distributed.encode(),
        capture_output=True,
    ).stdout.decode()
    issuer_b64 = k(
        "get",
        "secret",
        "dapr-trust-bundle",
        "-n",
        "dapr-system",
        "-o",
        "jsonpath={.data.issuer\\.crt}",
        check=False,
    )
    issuer_pem = subprocess.run(
        ["base64", "-d"], input=issuer_b64.encode(), capture_output=True
    ).stdout
    issuer = subprocess.run(
        ["openssl", "x509", "-noout", "-text"], input=issuer_pem, capture_output=True
    ).stdout.decode()
    keep = r"Subject:|Issuer:|Not After|CA:|Key Usage|URI:|DNS:|Public Key Algorithm|pathlen"
    return {
        "root": text.strip().splitlines(),
        "namespace_root_ca": fp.strip(),
        "issuer": [line.strip() for line in issuer.splitlines() if re.search(keep, line)][:20],
    }


def _new_ca(workdir: Path) -> dict[str, bytes]:
    """Self-generated root and issuer for the rotation test; keys stay in the stage dir.

    full1 (ECDSA, PKCS#8 issuer key) and focus2 (ECDSA, SEC1 key) used our own subjects and
    Sentry replaced them with its own root both times. r12151117485c showed that Sentry's
    own issuer is Ed25519 with subject O=spiffe://cluster.local/ns/dapr-system/dapr-sentry
    under a root O=cluster.local, so this version mirrors that algorithm and those subjects.
    Adoption is checked by fingerprint, not by subject.
    """
    workdir.mkdir(parents=True, exist_ok=False)  # never reuse or overwrite key material
    w = str(workdir)

    def ossl(*args: str) -> None:
        sh("openssl", *args)

    for key in ("ca.key", "issuer.key"):
        ossl("genpkey", "-algorithm", "ED25519", "-out", f"{w}/{key}")
    ossl(
        "req",
        "-x509",
        "-new",
        "-key",
        f"{w}/ca.key",
        "-days",
        "30",
        "-subj",
        "/O=cluster.local",
        "-addext",
        "basicConstraints=critical,CA:TRUE",
        "-addext",
        "keyUsage=critical,keyCertSign,cRLSign",
        "-out",
        f"{w}/ca.crt",
    )
    ossl(
        "req",
        "-new",
        "-key",
        f"{w}/issuer.key",
        "-subj",
        r"/O=spiffe:\/\/cluster.local\/ns\/dapr-system\/dapr-sentry",
        "-out",
        f"{w}/issuer.csr",
    )
    (workdir / "ext.cnf").write_text(
        "basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n"
    )
    ossl(
        "x509",
        "-req",
        "-in",
        f"{w}/issuer.csr",
        "-CA",
        f"{w}/ca.crt",
        "-CAkey",
        f"{w}/ca.key",
        "-CAcreateserial",
        "-days",
        "30",
        "-extfile",
        f"{w}/ext.cnf",
        "-out",
        f"{w}/issuer.crt",
    )
    return {n: (workdir / n).read_bytes() for n in ("ca.crt", "issuer.crt", "issuer.key")}


def _fingerprint(pem: bytes) -> str:
    return (
        subprocess.run(
            ["openssl", "x509", "-noout", "-fingerprint", "-sha256"], input=pem, capture_output=True
        )
        .stdout.decode()
        .strip()
        .split("=", 1)[-1]
    )


def _trust_fingerprints(ops: Ops) -> dict[str, str]:
    """Root fingerprints where workloads get trust from: Secret, ConfigMap, sidecar env."""

    def b64(kind: str, key: str) -> bytes:
        raw = k(
            "get",
            kind,
            "dapr-trust-bundle",
            "-n",
            "dapr-system",
            "-o",
            f"jsonpath={{.data.{key}}}",
            check=False,
        )
        if kind == "secret":
            return base64.b64decode(raw or "")
        return raw.encode()

    out = {
        "secret": _fingerprint(b64("secret", "ca\\.crt")),
        "configmap": _fingerprint(b64("configmap", "ca\\.crt")),
    }
    for pod in ops.worker_pods():
        spec = json.loads(k("get", "pod", "-n", NS, pod["name"], "-o", "json"))
        env = {
            e["name"]: e.get("value", "")
            for c in spec["spec"]["containers"]
            if c["name"] == "daprd"
            for e in c.get("env", [])
        }
        out[f"sidecar:{pod['name']}"] = (
            _fingerprint(env["DAPR_TRUST_ANCHORS"].encode())
            if env.get("DAPR_TRUST_ANCHORS")
            else "absent"
        )
    return out


def _expected_sidecars(ops: Ops) -> int:
    return int(k("get", "deploy/worker", "-n", NS, "-o", "jsonpath={.spec.replicas}") or 0)


def _pod_spec_anchors(ops: Ops) -> tuple[dict[str, str], dict[str, str], int]:
    """(bundle objects, per-sidecar DAPR_TRUST_ANCHORS fingerprints, expected sidecars)."""
    fps = _trust_fingerprints(ops)
    objs = {n: fps[n] for n in ("secret", "configmap")}
    cars = {n: v for n, v in fps.items() if n.startswith("sidecar:")}
    return objs, cars, _expected_sidecars(ops)


def _workload_chains(ops: Ops, ca_names: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Verify each sidecar's issued workload certificate against supplied CAs.

    Handshakes with daprd's internal mTLS port 50002 from inside the node; the server
    certificate arrives before client authentication fails, so no client key is needed.
    """
    out: dict[str, dict[str, Any]] = {}
    for pod in ops.worker_pods():
        ip = k("get", "pod", "-n", NS, pod["name"], "-o", "jsonpath={.status.podIP}")
        script = (
            "d=$(mktemp -d); cd $d; "
            f"openssl s_client -connect {ip}:50002 -showcerts </dev/null 2>/dev/null"
            ' | awk \'/BEGIN CERT/{n++} n{print > ("c" n ".pem")}\'; '
            "ls c*.pem 2>/dev/null | wc -l; "
            "openssl x509 -in c1.pem -noout -issuer -enddate 2>&1; "
            + "".join(
                f"echo verify:{n}:$(openssl verify -CAfile /root/ca/{n}/ca.crt "
                f"-untrusted /root/ca/{n}/issuer.crt c1.pem 2>&1 | tail -1); "
                for n in ca_names
            )
            + "cd /; rm -rf $d"
        )
        lines = node("sh", "-c", script, check=False, timeout=60).splitlines()
        res: dict[str, Any] = {"presented_certs": int(lines[0]) if lines else 0}
        res["leaf"] = [x for x in lines[1:] if not x.startswith("verify:")]
        for x in lines:
            if x.startswith("verify:"):
                _, name, verdict = x.split(":", 2)
                res[f"verifies_to_{name}"] = verdict.strip().endswith("OK")
        out[pod["name"]] = res
    return out


def s_mtls_custom_ca(ops: Ops, sc: Scenario) -> None:
    """Initial custom CA and rotation through Helm values (Secret and ConfigMap together).

    Upstream v1.19.3 pkg/sentry/server/ca/kube.go compares the Secret's and ConfigMap's
    ca.crt and generates a new CA when they differ; the earlier Secret-only attempts
    (mtls-rotation) are kept as negative controls.
    """
    if not ops.ca:
        raise RuntimeError("blocked setup: run with --initial-ca")
    ca1 = ops.ca

    def phase(label: str, root: tuple[str, str], cas: list[str], chain_ca: str | None) -> None:
        objs, cars, want = _pod_spec_anchors(ops)
        chains = _workload_chains(ops, cas)
        sc.data[label] = {
            "supplied_root": root[1],
            "bundle_objects": objs,
            "pod_spec_anchors": cars,
            "expected_sidecars": want,
            "issued_chains": chains,
        }
        sc.check(
            f"{label}: bundle Secret and ConfigMap hold the supplied root",
            all(v == root[1] for v in objs.values()),
            objs,
        )
        sc.check(
            f"{label}: pod-spec trust anchors of all {want} sidecars are the supplied root",
            want > 0 and len(cars) == want and all(v == root[1] for v in cars.values()),
            cars,
        )
        if chain_ca:
            sc.check(
                f"{label}: issued workload certificate of all {want} sidecars chains to {chain_ca}",
                want > 0
                and len(chains) == want
                and all(c.get(f"verifies_to_{chain_ca}") for c in chains.values()),
                chains,
            )

    phase("initial", ca1, ["ca1"], "ca1")
    wf = ids("ca", 3)
    ops.schedule(wf)
    ok, st = ops.awaiting(wf)
    sc.check("instances waiting under the initial custom CA", ok, st)
    ops.use_ca("ca2")
    ca2 = ops.ca
    t0 = time.monotonic()
    ops.dapr_install(ops.version)
    objs, _, _ = _pod_spec_anchors(ops)
    sc.data["after_helm_upgrade"] = {"supplied_root": ca2[1], "bundle_objects": objs}
    sc.check(
        "Helm upgrade wrote the new root to Secret and ConfigMap together",
        all(v == ca2[1] for v in objs.values()),
        objs,
    )
    for kind, name in (
        ("deploy", "dapr-sentry"),
        ("statefulset", "dapr-placement-server"),
        ("statefulset", "dapr-scheduler-server"),
        ("deploy", "dapr-operator"),
        ("deploy", "dapr-sidecar-injector"),
    ):
        k("rollout", "restart", "-n", "dapr-system", f"{kind}/{name}")
        k("rollout", "status", "-n", "dapr-system", f"{kind}/{name}", "--timeout=300s", timeout=320)
    sc.data["control_plane_restarted_s"] = round(time.monotonic() - t0, 1)
    try:
        sc.data["old_sidecar_status"] = ops.ctl("status", "--ids", wf[0], attempts=2)
    except RuntimeError as error:
        sc.data["old_sidecar_status"] = {"error": str(error)[:300]}
    sc.data["old_sidecar_errors"] = ops.daprd_log_lines(r"x509|unknown authority", 10)
    # Old sidecars before their restart: recorded, not asserted (renewal timing varies).
    sc.data["old_sidecars_before_restart"] = {
        "pod_spec_anchors": _pod_spec_anchors(ops)[1],
        "issued_chains": _workload_chains(ops, ["ca1", "ca2"]),
    }
    ops.restart_workers()
    sc.data["rotation_window_s"] = round(time.monotonic() - t0, 1)
    phase("after_worker_restart", ca2, ["ca1", "ca2"], "ca2")
    sentry = k("logs", "-n", "dapr-system", "deploy/dapr-sentry", "--tail=200", check=False)
    sc.data["sentry_log"] = [
        redact(x)[:300]
        for x in sentry.splitlines()
        if re.search(r"root|issuer|trust|generat|error", x, re.I)
    ][-15:]
    ok, st = ops.awaiting(wf, timeout=90)
    sc.check("waits survive the custom CA rotation", ok, st)
    ops.ctl("approve", "--ids", ",".join(wf))
    ok, st = ops.completed(wf)
    sc.check("instances complete after the custom CA rotation", ok, st)
    ops.exactly_once(sc, "ca-", wf)
    sc.data["ca_fingerprints"] = {"ca1": ca1[1], "ca2": ca2[1]}


def s_mtls_rotation(ops: Ops, sc: Scenario) -> None:
    sc.data["daprsystem_mtls"] = k(
        "get",
        "configurations.dapr.io",
        "daprsystem",
        "-n",
        "dapr-system",
        "-o",
        "jsonpath={.spec.mtls}",
    )
    sc.check(
        "mTLS enabled in control-plane configuration",
        '"enabled":true' in sc.data["daprsystem_mtls"],
        sc.data["daprsystem_mtls"],
    )
    sc.data["root_before"] = _cert_info(ops)
    sc.data["renewal_log_lines"] = ops.daprd_log_lines(r"renew|certificate|sentry", 30)
    wf = ids("mt", 3)
    ops.schedule(wf)
    ok, st = ops.awaiting(wf)
    sc.check("instances waiting before root rotation", ok, st)
    certs = _new_ca(run_ca_dir("rotated-ca"))
    sc.data["supplied_root_fingerprint"] = _fingerprint(certs["ca.crt"])
    secret = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": "dapr-trust-bundle", "namespace": "dapr-system"},
        "data": {n: base64.b64encode(v).decode() for n, v in certs.items()},
    }
    t0 = time.monotonic()
    k("apply", "--server-side", "--force-conflicts", "-f", "-", stdin=json.dumps(secret).encode())
    for kind, name in (
        ("deploy", "dapr-sentry"),
        ("statefulset", "dapr-placement-server"),
        ("statefulset", "dapr-scheduler-server"),
        ("deploy", "dapr-operator"),
        ("deploy", "dapr-sidecar-injector"),
    ):
        k("rollout", "restart", "-n", "dapr-system", f"{kind}/{name}")
    for kind, name in (
        ("deploy", "dapr-sentry"),
        ("statefulset", "dapr-placement-server"),
        ("statefulset", "dapr-scheduler-server"),
        ("deploy", "dapr-operator"),
        ("deploy", "dapr-sidecar-injector"),
    ):
        k("rollout", "status", "-n", "dapr-system", f"{kind}/{name}", "--timeout=300s", timeout=320)
    sc.note("control-plane-on-new-root", seconds=round(time.monotonic() - t0, 1))
    sc.data["root_after"] = _cert_info(ops)
    sentry = k("logs", "-n", "dapr-system", "deploy/dapr-sentry", "--tail=200", check=False)
    sc.data["sentry_log"] = [
        redact(line)[:300]
        for line in sentry.splitlines()
        if re.search(r"root|issuer|trust|cert|error|fatal", line, re.IGNORECASE)
    ][-25:]
    sc.check(
        "Sentry uses the supplied root (not a self-generated replacement)",
        any(sc.data["supplied_root_fingerprint"] in line for line in sc.data["root_after"]["root"]),
        {"supplied": sc.data["supplied_root_fingerprint"], "after": sc.data["root_after"]},
    )
    sc.check(
        "trust bundle replaced",
        sc.data["root_after"] != sc.data["root_before"],
        sc.data["root_after"],
    )
    # Old sidecars still hold workload certificates from the old root.
    try:
        sc.data["old_sidecar_status"] = ops.ctl("status", "--ids", wf[0], attempts=2)
    except RuntimeError as error:
        sc.data["old_sidecar_status"] = {"error": str(error)[:300]}
    sc.data["old_sidecar_errors"] = ops.daprd_log_lines(r"x509|certificate|tls|unauthenti", 20)
    ops.restart_workers()
    sc.note("sidecars-restarted", seconds=round(time.monotonic() - t0, 1))
    ok, st = ops.awaiting(wf, timeout=90)
    sc.check("waits survive root rotation", ok, st)
    ops.ctl("approve", "--ids", ",".join(wf))
    ok, st = ops.completed(wf)
    sc.check("instances complete after root rotation", ok, st)
    ops.exactly_once(sc, "mt-", wf)


def s_ha_control_plane(ops: Ops, sc: Scenario) -> None:
    root_before = _cert_info(ops)
    sw = ids("hasw", 3)
    ops.schedule(sw)
    ok, st = ops.awaiting(sw)
    sc.check("instances waiting before the placement mode switch", ok, st)
    t0 = time.monotonic()
    down_at = datetime.now(UTC)
    approval: subprocess.Popen[str] | None = None
    ha_ok = fallback = False
    try:
        # Placement HA adds a raft-log volumeClaimTemplate, which a StatefulSet cannot change
        # in place: full1 showed helm upgrade failing on it. Orphan-delete it first.
        _orphan_placement()
        left = [
            n
            for n in k("get", "pods", "-n", "dapr-system", "-o", "name").split()
            if n.startswith("pod/dapr-placement-server")
        ]
        sc.data["placement_pods_before_approval"] = left
        sc.check("no placement pod exists before approval (by name prefix)", not left, left)
        sc.note("placement-down")
        down_at = datetime.now(UTC)
        # r12151117485c: a synchronous approval blocked while placement was down and the
        # reinstall never ran, so the approval is a single asynchronous call.
        approval = ops.ctl_async("approve", "--ids", ",".join(sw))
        time.sleep(5)
        sc.data["approval_returned_within_5s"] = approval.poll() is not None
        sc.data["counts_5s_after_approval_request"] = ops.counts("hasw-")
        try:
            ops.dapr_install(DAPR_NEW, extra=["dapr_placement.ha=true"])
        except RuntimeError as error:
            sc.data["ha_install_error"] = str(error)[-400:]
    finally:
        try:
            sc.data["placement_interruption_upper_bound_s"] = round(time.monotonic() - t0, 1)
            ha_ok = _placement_ready(want=3)
            if not _placement_ready():
                fallback = True
                ops.dapr_install(DAPR_NEW)  # restore a working single placement
        finally:
            if approval is not None:
                try:
                    out, err = approval.communicate(timeout=120)
                except subprocess.TimeoutExpired:
                    approval.kill()
                    out, err = approval.communicate()
                sc.data["approval_call"] = {
                    "rc": approval.returncode,
                    "out": out[-400:],
                    "err": err[-400:],
                    # When the harness saw the call's result, not when Dapr accepted it.
                    "result_observed_after_s": round(time.monotonic() - t0, 1),
                    "outcome": "acknowledged" if '"approved"' in out else "unknown",
                }
    sc.data["placement_fallback_used"] = fallback
    sc.note("placement-switch-finished", ha=ha_ok, fallback=fallback)
    hist = ops.ctl("history", "--ids", ",".join(sw)).get("history", {})
    sc.data["history_after_recovery"] = hist
    sc.data["approval_accepted_after_placement_down_s"] = {
        i: [
            round((datetime.fromisoformat(t).replace(tzinfo=UTC) - down_at).total_seconds(), 1)
            for t in approvals(hist.get(i, []))
        ]
        for i in sw
    }
    accepted = [i for i in sw if approvals(hist.get(i, []))]
    ok, st = ops.completed(accepted, timeout=180) if accepted else (False, {})
    sc.data["pending_completed_after_s"] = round(time.monotonic() - t0, 1)
    sc.check("accepted approvals complete after the switch", ok, st)
    hist = ops.ctl("history", "--ids", ",".join(sw)).get("history", {})
    rows = ops.counts("hasw-")
    sc.data["counts:hasw-"] = rows
    checks, inconclusive = evaluate_switch(sw, hist, rows)
    sc.data["inconclusive_no_accepted_approval"] = inconclusive  # never re-approved
    for name, passed, observed in checks:
        sc.check(name, passed, observed)
    sc.check(
        "placement HA procedure succeeded without error or fallback",
        ha_ok and not fallback and "ha_install_error" not in sc.data,
        {"ha_ok": ha_ok, "fallback": fallback, "error": sc.data.get("ha_install_error")},
    )
    if not ha_ok or fallback:
        raise RuntimeError("blocked setup: placement HA not established; HA checks skipped")
    root_after = _cert_info(ops)
    sc.check(
        "helm upgrade keeps an out-of-band rotated root",
        root_before == root_after,
        {"before": root_before, "after": root_after},
    )
    sc.data["control_plane_pods"] = k("get", "pods", "-n", "dapr-system", "-o", "wide")
    wf, tm = ids("ha", 4), ["ha-t1"]
    ops.schedule(wf)
    ops.schedule(tm, timer_s=45)
    ok, st = ops.awaiting(wf)
    sc.check("instances waiting", ok, st)
    ops.ctl("approve", "--ids", "ha-t1")
    k(
        "delete",
        "pod",
        "-n",
        "dapr-system",
        "dapr-scheduler-server-0",
        "dapr-placement-server-0",
        "--grace-period=0",
        "--force",
        check=False,
    )
    sc.note("one-scheduler-and-one-placement-killed")
    ops.ctl("approve", "--ids", "ha-1,ha-2")
    ok, st = ops.completed(["ha-1", "ha-2"], timeout=120)
    sc.check("progress with one scheduler and one placement replica lost", ok, st)
    # Scheduler quorum loss: 1 of 3 etcd members left.
    k("scale", "statefulset", "-n", "dapr-system", "dapr-scheduler-server", "--replicas=1")
    for _ in range(30):
        if "dapr-scheduler-server-2" not in k("get", "pods", "-n", "dapr-system"):
            break
        time.sleep(2)
    sc.note("scheduler-quorum-lost")
    # focus3 (r12151153dd41): a synchronous approve hung >120 s here and the restore
    # never ran. Approve asynchronously and restore quorum on every path.
    approval: subprocess.Popen[str] | None = None
    tq = time.monotonic()
    try:
        approval = ops.ctl_async("approve", "--ids", "ha-3")
        time.sleep(60)
        sc.data["quorum_lost_approval_returned"] = approval.poll() is not None
        sc.data["quorum_lost_counts_ha3"] = [
            r for r in ops.counts("ha-") if r["instance_id"] == "ha-3"
        ]
        sc.check(
            "no commit while scheduler quorum is lost (expected limit)",
            not any(r["step"] == "commit" for r in sc.data["quorum_lost_counts_ha3"]),
            sc.data["quorum_lost_counts_ha3"],
        )
    finally:
        try:
            k("scale", "statefulset", "-n", "dapr-system", "dapr-scheduler-server", "--replicas=3")
            k(
                "rollout",
                "status",
                "-n",
                "dapr-system",
                "statefulset/dapr-scheduler-server",
                "--timeout=300s",
                timeout=320,
            )
            sc.data["quorum_restored_after_s"] = round(time.monotonic() - tq, 1)
        finally:
            if approval is not None:
                try:
                    out, err = approval.communicate(timeout=180)
                except subprocess.TimeoutExpired:
                    approval.kill()
                    out, err = approval.communicate()
                sc.data["quorum_approval_call"] = {
                    "rc": approval.returncode,
                    "out": out[-400:],
                    "err": err[-400:],
                    "result_observed_after_s": round(time.monotonic() - tq, 1),
                    "outcome": "acknowledged" if '"approved"' in out else "unknown",
                }
    hist = ops.ctl("history", "--ids", "ha-3").get("history", {})
    sc.data["quorum_history_ha3"] = hist
    if not approvals(hist.get("ha-3", [])):
        sc.data["quorum_inconclusive"] = "ha-3 has no recorded approval; not re-approved"
        sc.check("approval sent during quorum loss was recorded", False, hist)
    t0 = time.monotonic()
    ok, st = ops.completed(["ha-3"], timeout=240)
    sc.data["quorum_recovery_s"] = round(time.monotonic() - t0, 1)
    sc.check("quorum restored: blocked instance completes", ok, st)
    ops.ctl("approve", "--ids", "ha-4")
    ok, st = ops.completed(["ha-4", *tm], timeout=240)
    sc.check("remaining instance and timer complete", ok, st)
    ops.exactly_once(sc, "ha-", wf + tm)
    _orphan_placement()
    ops.dapr_install(DAPR_NEW)  # back to a single placement replica


def _placement_ready(want: int | None = None) -> bool:
    out = k(
        "get",
        "statefulset",
        "-n",
        "dapr-system",
        "dapr-placement-server",
        "-o",
        "jsonpath={.status.readyReplicas}/{.spec.replicas}",
        check=False,
    )
    ready, _, spec = out.partition("/")
    return bool(spec) and ready == spec and (want is None or spec == str(want))


def _orphan_placement() -> None:
    """Switch placement replica mode: the StatefulSet's volume templates are immutable.

    focus2 (r12151041f780) showed that keeping the orphaned pod deadlocks the new raft
    cluster (Replicas 1/3 until helm timed out), so the old pods are deleted as well. This
    causes a short placement outage during the switch.
    """
    k("delete", "statefulset", "-n", "dapr-system", "dapr-placement-server", "--cascade=orphan")
    k("delete", "pod", "-n", "dapr-system", "-l", "app=dapr-placement-server", "--wait=true")


def _scheduler_dirs(ops: Ops) -> list[str]:
    """Host-path data directory of each scheduler member, ordered by ordinal, from PVCs."""
    raw = json.loads(k("get", "pvc", "-n", "dapr-system", "-o", "json"))
    dirs = {
        item["metadata"]["name"]: "/var/local-path-provisioner/"
        f"{item['spec']['volumeName']}_dapr-system_{item['metadata']['name']}"
        for item in raw["items"]
        if "dapr-scheduler-server" in item["metadata"]["name"]
    }
    return [dirs[name] for name in sorted(dirs, key=lambda n: n.rsplit("-", 1)[-1])]


def _set_scheduler(replicas: int) -> None:
    k(
        "scale",
        "statefulset",
        "-n",
        "dapr-system",
        "dapr-scheduler-server",
        f"--replicas={replicas}",
    )
    if replicas:
        k(
            "rollout",
            "status",
            "-n",
            "dapr-system",
            "statefulset/dapr-scheduler-server",
            "--timeout=300s",
            timeout=320,
        )
    else:
        for _ in range(60):
            if "dapr-scheduler-server" not in k("get", "pods", "-n", "dapr-system"):
                return
            time.sleep(2)


def _wipe_engine_state(ops: Ops, sc: Scenario) -> None:
    _set_scheduler(0)
    k(
        "delete",
        "pvc",
        "-n",
        "dapr-system",
        "-l",
        "app=dapr-scheduler-server",
        "--wait=true",
        check=False,
    )
    k(
        "exec",
        "-n",
        NS,
        "pg-0",
        "--",
        "psql",
        "-U",
        "v002ops",
        "-d",
        "postgres",
        "-c",
        "DROP DATABASE dapr WITH (FORCE)",
        "-c",
        "CREATE DATABASE dapr",
    )
    sc.note("engine-state-wiped", note="scheduler PVCs deleted, dapr database recreated")


def healthy_control(ops: Ops, sc: Scenario, tag: str) -> None:
    """Prove the stack schedules and completes work before a scenario's setup.

    r12151117485c ran the restore scenarios on a cluster without placement; they timed
    out while scheduling, which is a blocked setup, not a restore verdict.
    """
    cid = f"{tag}-control"
    try:
        ops.schedule([cid])
        ok, _ = ops.awaiting([cid], timeout=90)
        ops.ctl("approve", "--ids", cid)
        ok2, st = ops.completed([cid], timeout=90)
    except RuntimeError as error:
        ok, ok2, st = False, False, {"error": str(error)[:300]}
    if not sc.check("setup: healthy control workflow completes", ok and ok2, st):
        raise RuntimeError("blocked setup: control workflow did not complete")


def s_backup_restore(ops: Ops, sc: Scenario, full: bool) -> None:
    tag = "brf" if full else "brp"
    healthy_control(ops, sc, tag)
    wf, tm = ids(tag, 3), [f"{tag}-t1"]
    ops.schedule(wf)
    ops.schedule(tm, timer_s=100)
    ok, st = ops.awaiting(wf)
    sc.check("instances waiting before backup", ok, st)
    ops.ctl("approve", "--ids", tm[0])
    # Quiesce: stop workers so engine state is not changing, then back up.
    k("scale", "deploy/worker", "-n", NS, "--replicas=0")
    k(
        "wait",
        "--for=delete",
        "pod",
        "-n",
        NS,
        "-l",
        "app=worker",
        "--timeout=120s",
        check=False,
        timeout=140,
    )
    t0 = time.monotonic()
    k(
        "exec",
        "-n",
        NS,
        "pg-0",
        "--",
        "sh",
        "-c",
        "pg_dump -U v002ops -Fc -d dapr -f /tmp/dapr.dump",
    )
    sc.data["pg_dump_bytes"] = k(
        "exec", "-n", NS, "pg-0", "--", "stat", "-c", "%s", "/tmp/dapr.dump"
    )
    if full:
        _set_scheduler(0)
        dirs = _scheduler_dirs(ops)
        node(
            "sh",
            "-c",
            "mkdir -p /root/backup && "
            + " && ".join(
                f"tar -C {d} -czf /root/backup/scheduler-{i}.tgz ." for i, d in enumerate(dirs)
            ),
        )
        sc.data["scheduler_backup_bytes"] = node("sh", "-c", "du -cb /root/backup/*.tgz | tail -1")
    sc.note("backup-taken", seconds=round(time.monotonic() - t0, 1), scheduler=full)
    _wipe_engine_state(ops, sc)
    t0 = time.monotonic()
    k(
        "exec",
        "-n",
        NS,
        "pg-0",
        "--",
        "sh",
        "-c",
        "pg_restore -U v002ops -d dapr --no-owner /tmp/dapr.dump && rm /tmp/dapr.dump",
    )
    if full:
        # Recreate the PVCs, stop the members again, then restore each member's data dir.
        _set_scheduler(3)
        _set_scheduler(0)
        for i, d in enumerate(_scheduler_dirs(ops)):
            node("sh", "-c", f"rm -rf {d}/* && tar -C {d} -xzf /root/backup/scheduler-{i}.tgz")
        node("rm", "-rf", "/root/backup")
    _set_scheduler(3)
    sc.note("restored", seconds=round(time.monotonic() - t0, 1), scheduler=full)
    k("scale", "deploy/worker", "-n", NS, "--replicas=2")
    ops.rollout()
    ok, st = ops.awaiting(wf, timeout=120)
    sc.check("restored instances are waiting for approval", ok, st)
    ops.ctl("approve", "--ids", ",".join(wf))
    ok, st = ops.completed(wf)
    sc.check("restored instances complete", ok, st)
    ok, st = ops.completed(tm, timeout=200)
    sc.data["timer_state"] = st
    if full:
        sc.check("durable timer survives full restore", ok, st)
    else:
        # A stranded timer is a restore failure even though the instance reports RUNNING.
        sc.check("durable timer fires after PostgreSQL-only restore", ok, st)
        sc.data["timer_rows"] = ops.counts(tm[0])
    ops.exactly_once(sc, f"{tag}-", wf + tm)


def s_offline_restart_admin(ops: Ops, sc: Scenario) -> None:
    healthy_control(ops, sc, "ofc")
    wf = ids("of", 3)
    ops.schedule(wf)
    ok, st = ops.awaiting(wf)
    sc.check("instances waiting before node restart", ok, st)
    t0 = time.monotonic()
    podman("stop", "-t", "30", NODE, timeout=120)
    podman("start", NODE)
    sc.data["service_route_after_restart"] = service_route()
    for _ in range(90):
        if " Ready" in k("get", "nodes", "--no-headers", check=False, timeout=20):
            break
        time.sleep(2)
    k(
        "wait",
        "--for=condition=Ready",
        "pods",
        "--all",
        "-n",
        "dapr-system",
        "--timeout=300s",
        timeout=320,
    )
    k("rollout", "status", "-n", NS, "statefulset/pg", "--timeout=180s", timeout=200)
    ops.rollout(timeout=300)
    sc.data["restart_to_ready_s"] = round(time.monotonic() - t0, 1)
    sc.data["egress_after_restart"] = ops.egress_probe()
    sc.check(
        "egress still blocked after restart",
        sc.data["egress_after_restart"]["blocked"],
        sc.data["egress_after_restart"],
    )
    ok, st = ops.awaiting(wf, timeout=120)
    sc.check("waits survive full node restart offline", ok, st)
    ops.ctl("approve", "--ids", "of-1")
    ok, st = ops.completed(["of-1"])
    sc.check("approve completes after restart", ok, st)
    ops.ctl("pause", "--ids", "of-2")
    ok, st = ops.wait_states(["of-2"], lambda s: s["status"] == "SUSPENDED", 60)
    sc.check("admin pause", ok, st)
    ops.ctl("approve", "--ids", "of-2")
    time.sleep(5)
    held = ops.states(["of-2"])
    sc.check("paused instance holds the approval", held["of-2"]["status"] == "SUSPENDED", held)
    ops.ctl("resume", "--ids", "of-2")
    ok, st = ops.completed(["of-2"])
    sc.check("admin resume completes", ok, st)
    ops.ctl("terminate", "--ids", "of-3")
    ok, st = ops.wait_states(["of-3"], lambda s: s["status"] == "TERMINATED", 60)
    sc.check("admin terminate", ok, st)
    listed = ops.ctl("list", "--prefix", "of-")
    sc.data["listed"] = listed
    sc.check("admin list", listed.get("listed") == wf, listed)
    sc.data["history_of1"] = ops.ctl("history", "--ids", "of-1")
    ops.ctl("purge", "--ids", "of-3")
    gone = ops.states(["of-3"])
    sc.check("admin purge", gone["of-3"]["status"] == "NOT_FOUND", gone)
    rows = ops.counts("of-")
    sc.data["counts:of-"] = rows
    sc.check("no step repeated its effect", all(r["effects"] == 1 for r in rows), rows)


SCENARIOS: dict[str, Callable[[Ops, Scenario], None]] = {
    "runtime-upgrade": s_runtime_upgrade,
    "runtime-rollback": s_runtime_rollback,
    "app-patch-upgrade": s_app_patch_upgrade,
    "incompatible-unpatched": s_incompatible_unpatched,
    "rollback-and-drain": s_rollback_and_drain,
    "worker-failover": s_worker_failover,
    "mtls-rotation": s_mtls_rotation,
    "mtls-custom-ca": s_mtls_custom_ca,
    "ha-control-plane": s_ha_control_plane,
    "backup-restore-full": lambda o, s: s_backup_restore(o, s, full=True),
    "backup-restore-pg-only": lambda o, s: s_backup_restore(o, s, full=False),
    "offline-restart-admin": s_offline_restart_admin,
}


EXIT_REFUSED, EXIT_UNCLEAN, EXIT_KEPT = 3, 4, 5


def final_status(scenario_status: int, cleanup: dict[str, Any]) -> tuple[int, str]:
    """Exit status and cleanup state: an unclean or kept stack never exits 0.

    0 all passed and clean; 2 a scenario failed, clean; 130 interrupted, clean;
    4 cleanup unclean or unverified (overrides everything); 5 kept on purpose (--keep).
    """
    if cleanup.get("kept"):
        return (EXIT_KEPT if scenario_status == 0 else scenario_status), "kept"
    if cleanup.get("clean") is not True:
        return EXIT_UNCLEAN, "unclean"
    return scenario_status, "clean"


def run(only: list[str], keep: bool, initial_ca: bool = False) -> int:
    global LEDGER
    run_id = "r" + datetime.now(UTC).strftime("%m%d%H%M") + uuid.uuid4().hex[:4]
    n = bind(run_id)
    try:
        manifest = verify_stage()
        LEDGER = ownership.preflight(runtime(), n)
    except ownership.Refused as error:
        print(json.dumps({"run_id": run_id, "refused": str(error)}), flush=True)
        return EXIT_REFUSED  # nothing created, nothing to clean up
    ops = Ops(run_id)
    ops.initial_ca = initial_ca
    results: list[dict[str, Any]] = []

    def on_signal(signum: int, _frame: object) -> None:
        raise KeyboardInterrupt(f"signal {signum}")

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    status = 1
    try:
        sc = Scenario("install-offline")
        ops.up(sc)
        ops.snapshot("after-install")
        results.append(sc.result())
        for name, fn in SCENARIOS.items():
            if only and name not in only:
                continue
            sc = Scenario(name)
            try:
                fn(ops, sc)
            except Exception as error:  # noqa: BLE001 - record and continue with the next
                sc.check("scenario ran to completion", False, f"{type(error).__name__}: {error}")
            results.append(sc.result())
            (ops.out / f"{name}.json").write_text(json.dumps(results[-1], indent=2, default=str))
            ops.snapshot(f"after-{name}")
        status = 0 if all(r["passed"] for r in results) else 2
    except KeyboardInterrupt as error:
        print(json.dumps({"interrupted": str(error)}), flush=True)
        status = 130
    finally:
        (ops.out / "install-offline.json").write_text(
            json.dumps(results[0] if results else {}, indent=2, default=str)
        )
        (ops.out / "resources.json").write_text(json.dumps(ops.resources, indent=2))
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        if keep:
            cleanup: dict[str, Any] = {
                "kept": True,
                "clean": False,
                "manual": [f"python3 harness/ops.py down --run-id {run_id}"],
            }
        else:
            try:
                cleanup = down(run_id)
            except Exception as error:  # noqa: BLE001 - an exception is an unverified cleanup
                cleanup = {"clean": False, "error": f"{type(error).__name__}: {error}"}
        scenario_status = status
        status, cleanup_state = final_status(scenario_status, cleanup)
        summary = {
            "run_id": run_id,
            "finished_at": now(),
            "exit_status": status,
            "scenario_status": scenario_status,
            "cleanup_state": cleanup_state,
            "scenarios": {r["scenario"]: r["passed"] for r in results},
            "cleanup": cleanup,
            "stage_manifest": manifest,
        }
        (ops.out / "summary.json").write_text(json.dumps(summary, indent=2))
        print(
            json.dumps(
                {k_: summary[k_] for k_ in ("run_id", "scenarios", "exit_status", "cleanup_state")}
            )
        )
    return status


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["stage", "run", "down", "inventory"])
    parser.add_argument("--run-id", help="run whose ledger `down` tears down")
    parser.add_argument("--only", nargs="*", default=[])
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--initial-ca", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "stage":
        stage()
        return 0
    if args.command == "down":
        if not args.run_id:
            parser.error("down needs --run-id (ownership comes from that run's ledger)")
        return 0 if down(args.run_id)["clean"] else 1
    if args.command == "inventory":
        inventory()
        return 0
    return run(args.only, args.keep, args.initial_ca)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
