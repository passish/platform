"""Kubernetes Jobs behind the BC12 engine port, and an independent label inventory (#49).

``KubernetesJobEngine`` implements ``WorkflowEngine`` for ``WorkflowDelivery`` and
``RuntimeRelay``, so admission, generation fences, holds and reconciliation apply
unchanged. One Job per scoped assignment generation is named by the deterministic
``instance_id``; a second create of that name is recognised as the same start only when
the existing Job carries the same instance and run labels. Kubernetes never retries a
mutating attempt (``backoffLimit: 0``): a lost pod fails the Job, the relay reports an
unknown effect and reconciliation decides from independent target records. A stop
request deletes only a Job that has not started any container, by UID precondition;
otherwise it is advisory.

The Job runs an image, not ``AttemptExecutor``: its submissions need not record an
intent first (#73). The engine therefore declares ``Submission.EXTERNAL``, and
reconciliation never accepts a missing intent as proof that a paused or delayed pod
cannot still submit; only the target's own fence of that generation can.

The pod reports its v1 result through its termination message. With a queue name the
Job is created suspended for Kueue to admit; Kueue admission is cluster capacity only,
never product priority (BC06). ``KubectlApi`` drives a pinned ``kubectl`` with an
explicit private kubeconfig and context and never reads the ambient configuration. It
adds no Python dependency. Tool output is never included in errors: it can carry
cluster details.
"""

import json
import os
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from passish_api.application.environment import ResourceIdentity
from passish_api.application.mission_contract import Json
from passish_api.application.runtime import (
    EngineState,
    EngineStatus,
    EngineUnavailable,
    Submission,
)

ENGINE_NAME = "kubernetes-jobs"
MANAGED_BY = "passish"
LABEL_RUN = "passish.io/run"
LABEL_INSTANCE = "passish.io/instance"
LABEL_LEASE = "passish.io/lease"
LABEL_QUEUE = "kueue.x-k8s.io/queue-name"
ATTEMPT_ENV = "PASSISH_ATTEMPT"
# A registry reference pinned by manifest digest, or a node-local image ID (its config
# digest) for images staged without a registry; both are content addressed.
_IMAGE = re.compile(r"^([a-z0-9][a-z0-9._/:-]*@)?sha256:[0-9a-f]{64}$")
_NAME = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")


class AlreadyExists(Exception):
    """The API refused a create because the name is taken."""


class ApiUnavailable(Exception):
    """The API did not answer, or answered with an unexpected error."""


class KubernetesApi(Protocol):
    def create(self, manifest: Mapping[str, Any]) -> None: ...
    def job(self, name: str) -> dict[str, Any] | None: ...
    def pods(self, job_name: str) -> list[dict[str, Any]]: ...
    def delete_job(self, name: str, uid: str) -> None:
        """Delete only the object with this UID, propagating to its pods."""
        ...

    def labelled(self, kinds: Sequence[str], selector: str) -> list[str]:
        """``kind/namespace/name`` of every object of ``kinds`` matching ``selector``."""
        ...


@dataclass(frozen=True)
class JobProfile:
    """Execution profile for attempts; the image must be an immutable digest reference."""

    namespace: str
    run_id: str
    image: str
    command: tuple[str, ...]
    cpu: str = "100m"
    memory: str = "64Mi"
    ttl_after_finished_s: int = 600
    queue_name: str | None = None
    # ``Never`` for staged, disconnected clusters: a missing digest fails, never pulls.
    pull_policy: str = "IfNotPresent"

    def __post_init__(self) -> None:
        if self.pull_policy not in ("IfNotPresent", "Never"):
            raise ValueError("pull_policy must be IfNotPresent or Never")
        for value, name in ((self.namespace, "namespace"), (self.run_id, "run_id")):
            if not _NAME.match(value):
                raise ValueError(f"{name} must be a DNS label")
        if self.queue_name is not None and not _NAME.match(self.queue_name):
            raise ValueError("queue_name must be a DNS label")
        if not _IMAGE.match(self.image):
            raise ValueError("image must be pinned by sha256 digest or image ID")
        if not self.command:
            raise ValueError("command is required")


def job_manifest(
    profile: JobProfile, instance_id: str, attempt: Json, deadline: datetime, now: datetime
) -> dict[str, Any]:
    """A least-privilege, non-retrying Job for one attempt generation."""

    if not _NAME.match(instance_id):
        raise ValueError("instance_id must be a DNS label")
    labels = {
        "app.kubernetes.io/managed-by": MANAGED_BY,
        LABEL_RUN: profile.run_id,
        LABEL_INSTANCE: instance_id,
    }
    job_labels = dict(labels)
    if profile.queue_name is not None:
        job_labels[LABEL_QUEUE] = profile.queue_name
    seconds = max(1, int((deadline - now).total_seconds()))
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": instance_id, "namespace": profile.namespace, "labels": job_labels},
        "spec": {
            # Kueue unsuspends a queued Job when it admits it.
            "suspend": profile.queue_name is not None,
            "backoffLimit": 0,
            "activeDeadlineSeconds": seconds,
            "ttlSecondsAfterFinished": profile.ttl_after_finished_s,
            "template": {
                "metadata": {"labels": labels},
                "spec": {
                    "restartPolicy": "Never",
                    "automountServiceAccountToken": False,
                    "enableServiceLinks": False,
                    "securityContext": {
                        "runAsNonRoot": True,
                        "runAsUser": 65532,
                        "runAsGroup": 65532,
                        "seccompProfile": {"type": "RuntimeDefault"},
                    },
                    "containers": [
                        {
                            "name": "attempt",
                            "image": profile.image,
                            "imagePullPolicy": profile.pull_policy,
                            "command": list(profile.command),
                            "env": [{"name": ATTEMPT_ENV, "value": json.dumps(attempt)}],
                            "terminationMessagePolicy": "File",
                            "resources": {
                                "requests": {"cpu": profile.cpu, "memory": profile.memory},
                                "limits": {"cpu": profile.cpu, "memory": profile.memory},
                            },
                            "securityContext": {
                                "allowPrivilegeEscalation": False,
                                "readOnlyRootFilesystem": True,
                                "capabilities": {"drop": ["ALL"]},
                            },
                        }
                    ],
                },
            },
        },
    }


def _condition(job: Mapping[str, Any], kind: str) -> bool:
    conditions = job.get("status", {}).get("conditions") or []
    return any(c.get("type") == kind and c.get("status") == "True" for c in conditions)


def _owned_by(pods: list[dict[str, Any]], job: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Pods this Job controls, by owner UID: a ``job-name`` label alone can be copied."""

    uid = job.get("metadata", {}).get("uid")
    return [
        pod
        for pod in pods
        if uid
        and any(
            ref.get("kind") == "Job" and ref.get("uid") == uid and ref.get("controller") is True
            for ref in pod.get("metadata", {}).get("ownerReferences") or []
        )
    ]


def _result(pods: list[dict[str, Any]]) -> Json | None:
    for pod in pods:
        for status in pod.get("status", {}).get("containerStatuses") or []:
            message = (status.get("state", {}).get("terminated") or {}).get("message")
            if message:
                try:
                    return json.loads(message)
                except ValueError:
                    return None
    return None


def _started(pods: list[dict[str, Any]]) -> bool:
    """Whether any container of the attempt may have run."""

    for pod in pods:
        if pod.get("status", {}).get("phase") != "Pending":
            return True
        for status in pod.get("status", {}).get("containerStatuses") or []:
            if "waiting" not in (status.get("state") or {}):
                return True
    return False


class KubernetesJobEngine:
    def __init__(
        self, api: KubernetesApi, profile: JobProfile, clock: Callable[[], datetime]
    ) -> None:
        self.api = api
        self.profile = profile
        self.clock = clock

    @property
    def name(self) -> str:
        return ENGINE_NAME

    @property
    def submission(self) -> Submission:
        """The image may submit without an intent, whatever it runs (#73)."""

        return Submission.EXTERNAL

    def _ours(self, job: Mapping[str, Any], instance_id: str) -> bool:
        labels = job.get("metadata", {}).get("labels") or {}
        return bool(
            (labels.get(LABEL_INSTANCE), labels.get(LABEL_RUN))
            == (
                instance_id,
                self.profile.run_id,
            )
        )

    def start(self, instance_id: str, attempt: Json) -> None:
        if not isinstance(attempt, dict) or not isinstance(attempt.get("deadline"), str):
            raise ValueError("attempt must be a v1 attempt document")
        deadline = datetime.fromisoformat(str(attempt["deadline"]).replace("Z", "+00:00"))
        manifest = job_manifest(self.profile, instance_id, attempt, deadline, self.clock())
        try:
            self.api.create(manifest)
        except AlreadyExists:
            try:
                existing = self.api.job(instance_id)
            except ApiUnavailable as error:
                raise EngineUnavailable("job lookup failed") from error
            if existing is None or not self._ours(existing, instance_id):
                raise EngineUnavailable("name taken by another object") from None
        except ApiUnavailable as error:
            raise EngineUnavailable("job create outcome unknown") from error

    def state(self, instance_id: str) -> EngineState | None:
        try:
            job = self.api.job(instance_id)
            if job is None:
                return None
            if not self._ours(job, instance_id):
                raise EngineUnavailable("job is not owned by this run")
            if job.get("metadata", {}).get("deletionTimestamp"):
                return EngineState(EngineStatus.TERMINATED, None)
            if _condition(job, "Complete"):
                pods = _owned_by(self.api.pods(instance_id), job)
                return EngineState(EngineStatus.COMPLETED, _result(pods))
            if _condition(job, "Failed"):
                return EngineState(EngineStatus.FAILED, None)
        except ApiUnavailable as error:
            raise EngineUnavailable("job state unknown") from error
        if job.get("spec", {}).get("suspend"):
            return EngineState(EngineStatus.SUSPENDED, None)
        if job.get("status", {}).get("active"):
            return EngineState(EngineStatus.RUNNING, None)
        return EngineState(EngineStatus.PENDING, None)

    def request_stop(self, instance_id: str) -> None:
        """Delete a Job none of whose containers started; otherwise only advise."""

        try:
            job = self.api.job(instance_id)
            if job is None or not self._ours(job, instance_id):
                return
            if _condition(job, "Complete") or _condition(job, "Failed"):
                return
            if _started(_owned_by(self.api.pods(instance_id), job)):
                return
            self.api.delete_job(instance_id, str(job["metadata"]["uid"]))
        except ApiUnavailable as error:
            raise EngineUnavailable("stop outcome unknown") from error


class KubectlInventory:
    """Independent inventory of what this run's provisioner created for a lease.

    A provisioner must stamp the managed-by, run and lease labels on every object it
    creates. Release fails closed: anything still carrying the lease label keeps the
    lease an orphan. Objects without this run's managed-by and run labels appear only
    as an opaque ``unmanaged:<count>`` marker, so their names never enter tenant-visible
    lease records; an operator inspects them out of band. A copied label can therefore
    hold a lease open, which is visible and safe, but never hide a leftover.
    """

    KINDS = (
        "namespaces",
        "jobs",
        "pods",
        "deployments",
        "services",
        "configmaps",
        "secrets",
        "persistentvolumeclaims",
        "resourcequotas",
        "networkpolicies",
    )

    def __init__(self, api: KubernetesApi, run_id: str) -> None:
        if not _NAME.match(run_id):
            raise ValueError("run_id must be a DNS label")
        self.api = api
        self.run_id = run_id

    def _selectors(self, identity: ResourceIdentity) -> tuple[str, str]:
        lease = f"{LABEL_LEASE}={identity.lease_id}"
        managed = f"app.kubernetes.io/managed-by={MANAGED_BY},{LABEL_RUN}={self.run_id},{lease}"
        return lease, managed

    def owned(self, identity: ResourceIdentity) -> frozenset[str]:
        lease, managed = self._selectors(identity)
        ours = set(self.api.labelled(self.KINDS, managed))
        unmanaged = len(set(self.api.labelled(self.KINDS, lease)) - ours)
        return frozenset(ours | ({f"unmanaged:{unmanaged}"} if unmanaged else set()))


class KubectlApi:
    """``kubectl`` against an explicit private kubeconfig and context only."""

    def __init__(
        self,
        kubectl: str,
        kubeconfig: Path,
        context: str,
        namespace: str,
        timeout_s: int = 30,
    ) -> None:
        if not kubeconfig.is_absolute() or not kubeconfig.is_file():
            raise ValueError("an explicit absolute kubeconfig file is required")
        if kubeconfig.stat().st_mode & 0o077:
            raise ValueError("kubeconfig must be private (mode 0600)")
        if not context or not _NAME.match(namespace):
            raise ValueError("explicit context and namespace are required")
        self.base = [
            kubectl,
            "--kubeconfig",
            str(kubeconfig),
            "--context",
            context,
            "--namespace",
            namespace,
        ]
        self.namespace = namespace
        self.timeout_s = timeout_s
        # Never inherit an ambient kubeconfig or plugin search path.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("KUBE")}

    def _run(self, args: list[str], stdin: str | None = None) -> str:
        try:
            result = subprocess.run(
                self.base + args,
                input=stdin,
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                env=self.env,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise ApiUnavailable("kubectl did not answer") from None
        if result.returncode:
            if "AlreadyExists" in result.stderr:
                raise AlreadyExists("name taken")
            if "NotFound" in result.stderr:
                raise LookupError("not found")
            raise ApiUnavailable(f"kubectl exited {result.returncode}")
        return result.stdout

    def create(self, manifest: Mapping[str, Any]) -> None:
        self._run(["create", "-f", "-", "-o", "name"], json.dumps(manifest))

    def job(self, name: str) -> dict[str, Any] | None:
        try:
            return json.loads(self._run(["get", "job", name, "-o", "json"]))
        except LookupError:
            return None

    def pods(self, job_name: str) -> list[dict[str, Any]]:
        text = self._run(["get", "pods", "-l", f"job-name={job_name}", "-o", "json"])
        return list(json.loads(text).get("items") or [])

    def delete_job(self, name: str, uid: str) -> None:
        body = json.dumps(
            {
                "kind": "DeleteOptions",
                "apiVersion": "v1",
                "propagationPolicy": "Background",
                "preconditions": {"uid": uid},
            }
        )
        uri = f"/apis/batch/v1/namespaces/{self.namespace}/jobs/{name}"
        try:
            self._run(["delete", "--raw", uri, "-f", "-"], body)
        except LookupError:
            return

    def labelled(self, kinds: Sequence[str], selector: str) -> list[str]:
        text = self._run(["get", ",".join(kinds), "--all-namespaces", "-l", selector, "-o", "json"])
        found = []
        for item in json.loads(text).get("items") or []:
            meta = item.get("metadata", {})
            found.append(f"{item.get('kind')}/{meta.get('namespace', '')}/{meta.get('name')}")
        return sorted(found)
