"""Owned disposable cluster for the #49 trials: create, verify and tear down only ours.

A run gets a unique identity. It creates its own labelled Podman network and a kind
cluster on it, writes a private kubeconfig in a private directory and records the
immutable network and node container IDs at creation. Teardown deletes nothing by name
alone: it first verifies the recorded IDs, labels and that no other container uses the
network, then removes the cluster and the network by ID, without force. Images are
never removed and nothing is pruned. The ambient kubeconfig and Podman defaults are
never written.
"""

import json
import os
import secrets
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from bounds import run

ROOT = Path(__file__).resolve().parents[2]
KIND_CONFIG = ROOT / "deploy/kind.yaml"
RUN_LABEL = "passish.io/run"


class OwnershipError(RuntimeError):
    """A resource did not match what this run created: stop and leave it alone."""


def podman_binary() -> str:
    found = shutil.which("podman") or "/opt/podman/bin/podman"
    if not Path(found).exists():
        raise RuntimeError("podman not found")
    return found


@dataclass
class OwnedCluster:
    run_id: str = field(default_factory=lambda: secrets.token_hex(4))
    directory: Path = field(default_factory=lambda: Path(tempfile.mkdtemp(prefix="passish-v003-")))
    network_id: str | None = None
    node_id: str | None = None
    created: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.directory.chmod(0o700)
        self.podman = podman_binary()
        self.name = f"passish-v003-{self.run_id}"
        self.kubeconfig = self.directory / "kubeconfig"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("KUBE", "CONTAINER_"))}
        env["PATH"] = str(Path(self.podman).parent) + os.pathsep + env.get("PATH", "")
        env["KIND_EXPERIMENTAL_PROVIDER"] = "podman"
        env["KIND_EXPERIMENTAL_PODMAN_NETWORK"] = self.name
        self.env = env

    @property
    def context(self) -> str:
        return f"kind-{self.name}"

    def _local_machine(self) -> None:
        connections = json.loads(
            run([self.podman, "system", "connection", "list", "--format", "json"], self.env)
        )
        default = [c for c in connections if c.get("Default")]
        if len(default) != 1 or not default[0].get("IsMachine"):
            raise OwnershipError("require one default local Podman machine connection")
        self.env["CONTAINER_CONNECTION"] = default[0]["Name"]

    def create(self) -> None:
        self._local_machine()
        names = run(["kind", "get", "clusters"], self.env).split()
        networks = run([self.podman, "network", "ls", "--format", "{{.Name}}"], self.env).split()
        if self.name in names or self.name in networks:
            raise OwnershipError("name already in use; refusing to reuse")
        run(
            [self.podman, "network", "create", "--label", f"{RUN_LABEL}={self.run_id}", self.name],
            self.env,
        )
        self.network_id = run(
            [self.podman, "network", "inspect", "--format", "{{.Id}}", self.name], self.env
        ).strip()
        self.created.append("network")
        run(
            [
                "kind",
                "create",
                "cluster",
                "--name",
                self.name,
                "--config",
                str(KIND_CONFIG),
                "--kubeconfig",
                str(self.kubeconfig),
                "--wait",
                "180s",
            ],
            self.env,
            timeout=600,
        )
        self.kubeconfig.chmod(0o600)
        ids = run(
            [
                self.podman,
                "ps",
                "-a",
                "--no-trunc",
                "--filter",
                f"label=io.x-k8s.kind.cluster={self.name}",
                "--format",
                "{{.ID}}",
            ],
            self.env,
        ).split()
        if len(ids) != 1:
            raise OwnershipError("expected exactly one owned node container")
        self.node_id = ids[0]
        self.created.append("cluster")

    def node_exec(self, *args: str, timeout: int = 60) -> str:
        if self.node_id is None:
            raise OwnershipError("no owned node")
        return run([self.podman, "exec", self.node_id, *args], self.env, timeout)

    def _verify_node(self) -> None:
        assert self.node_id is not None and self.network_id is not None
        info = json.loads(run([self.podman, "inspect", self.node_id], self.env))[0]
        labels = info.get("Config", {}).get("Labels") or {}
        if labels.get("io.x-k8s.kind.cluster") != self.name:
            raise OwnershipError("node container label does not match this run")
        networks = set((info.get("NetworkSettings", {}).get("Networks") or {}).keys())
        if networks != {self.name}:
            raise OwnershipError("node container is attached to other networks")

    def _network_users(self) -> set[str]:
        return set(
            run(
                [
                    self.podman,
                    "ps",
                    "-a",
                    "--no-trunc",
                    "--filter",
                    f"network={self.name}",
                    "--format",
                    "{{.ID}}",
                ],
                self.env,
            ).split()
        )

    def teardown(self) -> dict[str, str]:
        """Remove only verified owned resources; report anything left behind."""

        outcome: dict[str, str] = {}
        try:
            if self.node_id is not None:
                self._verify_node()
                users = self._network_users()
                if not users <= {self.node_id}:
                    raise OwnershipError("another container uses the run network")
                run(
                    [
                        "kind",
                        "delete",
                        "cluster",
                        "--name",
                        self.name,
                        "--kubeconfig",
                        str(self.kubeconfig),
                    ],
                    self.env,
                    timeout=300,
                )
                exists = subprocess.run(
                    [self.podman, "container", "exists", self.node_id],
                    env=self.env,
                    capture_output=True,
                    check=False,
                )
                outcome["cluster"] = "removed" if exists.returncode == 1 else "remains"
            if self.network_id is not None:
                info = json.loads(
                    run([self.podman, "network", "inspect", self.network_id], self.env)
                )[0]
                if (info.get("labels") or {}).get(RUN_LABEL) != self.run_id:
                    raise OwnershipError("network label does not match this run")
                if self._network_users():
                    outcome["network"] = "in use; left in place"
                else:
                    run([self.podman, "network", "rm", self.network_id], self.env)
                    outcome["network"] = "removed"
        except (OwnershipError, RuntimeError, subprocess.TimeoutExpired) as error:
            outcome["error"] = f"{type(error).__name__}: {error}"[:200]
        finally:
            shutil.rmtree(self.directory, ignore_errors=True)
            outcome["private_directory"] = "removed" if not self.directory.exists() else "remains"
        return outcome
