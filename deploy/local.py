"""Exercise only a newly owned, disposable kind cluster; never use ambient kubeconfig."""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / "deploy/helm/passish"
POSTGRES_IMAGE = "docker.io/library/postgres:19.0-bookworm"


def run(args: list[str], env: dict[str, str], *, timeout: int = 300) -> str:
    """Keep tool output out of logs: Helm failures can contain Secret values."""
    result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        # Deliberately omit stdout/stderr, which can include generated credentials.
        actions = {
            "build",
            "create",
            "install",
            "upgrade",
            "rollback",
            "uninstall",
            "delete",
            "exec",
        }
        action = next((argument for argument in args[1:] if argument in actions), args[1])
        raise RuntimeError(f"{args[0]} {action} exited {result.returncode}")
    return result.stdout


def local_podman(env: dict[str, str]) -> str:
    podman = shutil.which("podman") or "/opt/podman/bin/podman"
    connections = json.loads(run([podman, "system", "connection", "list", "--format", "json"], env))
    selected = [item for item in connections if item["Default"]]
    if len(selected) != 1:
        raise RuntimeError("Require one existing default local Podman machine connection")
    connection = selected[0]
    if not connection.get("IsMachine") or urlparse(connection["URI"]).hostname not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise RuntimeError("Refusing a non-local Podman connection")
    # Pin this validated connection even if the user's default changes during the run.
    env["CONTAINER_CONNECTION"] = connection["Name"]
    env.pop("CONTAINER_HOST", None)
    env.pop("CONTAINER_SSHKEY", None)
    run([podman, "info", "--format", "{{.Host.Hostname}}"], env)
    return podman


def exercise(
    directory: Path,
    env: dict[str, str],
    podman: str,
    suffix: str,
    *,
    build_dns: str | None = None,
    registry: bool = False,
) -> None:
    if build_dns is not None:
        ipaddress.ip_address(build_dns)
    name = f"passish-local-{suffix}"
    image = f"localhost/passish-local:{suffix}"
    env.update(
        {
            "KUBECONFIG": str(directory / "kubeconfig"),
            "KIND_EXPERIMENTAL_PROVIDER": "podman",
            "HELM_CONFIG_HOME": str(directory / "helm-config"),
            "HELM_CACHE_HOME": str(directory / "helm-cache"),
            "HELM_DATA_HOME": str(directory / "helm-data"),
            "HELM_PLUGINS": str(directory / "plugins"),
        }
    )
    # kind resolves the provider via PATH; no symlink or global runtime changes.
    env["PATH"] = str(Path(podman).parent) + os.pathsep + env["PATH"]
    existing = run(["kind", "get", "clusters"], env).splitlines()
    if name in existing:
        raise RuntimeError("Refusing to reuse an existing cluster")
    print(f"Owned disposable resource name: {name}", flush=True)
    values = directory / "values.json"
    values.write_text(
        json.dumps(
            {
                "image": {
                    "repository": "localhost/passish-local",
                    "tag": suffix,
                    "pullPolicy": "Never",
                },
                "database": {
                    "enabled": True,
                    "password": secrets.token_hex(24),
                    "adminPassword": secrets.token_hex(24),
                    "migrationPassword": secrets.token_hex(24),
                },
            }
        )
    )
    values.chmod(0o600)
    kube = [
        "kubectl",
        "--kubeconfig",
        env["KUBECONFIG"],
        "--context",
        f"kind-{name}",
        "--namespace",
        "passish-local",
    ]
    helm = [
        "helm",
        "--kubeconfig",
        env["KUBECONFIG"],
        "--kube-context",
        f"kind-{name}",
        "--namespace",
        "passish-local",
    ]
    cluster_attempted = False
    image_attempted = False
    try:
        image_attempted = True
        dns_arguments = ["--dns", build_dns] if build_dns is not None else []
        run(
            [
                podman,
                "build",
                *dns_arguments,
                "-f",
                str(ROOT / "apps/api/Dockerfile"),
                "-t",
                image,
                str(ROOT),
            ],
            env,
            timeout=900,
        )
        archive = directory / "api.tar"
        run([podman, "save", "--format", "docker-archive", "-o", str(archive), image], env)
        print("Local API image built", flush=True)
        # Pull through the validated local engine, avoiding registry access from cluster pods.
        postgres_archive = directory / "postgres.tar"
        run([podman, "pull", POSTGRES_IMAGE], env)
        run(
            [
                podman,
                "save",
                "--format",
                "docker-archive",
                "-o",
                str(postgres_archive),
                POSTGRES_IMAGE,
            ],
            env,
        )
        cluster_attempted = True
        run(
            [
                "kind",
                "create",
                "cluster",
                "--name",
                name,
                "--config",
                str(ROOT / "deploy/kind.yaml"),
                "--kubeconfig",
                env["KUBECONFIG"],
                "--wait",
                "180s",
            ],
            env,
            timeout=600,
        )
        run(["kind", "load", "image-archive", str(archive), "--name", name], env)
        run(["kind", "load", "image-archive", str(postgres_archive), "--name", name], env)
        print("Owned disposable cluster created", flush=True)
        run(
            [
                *helm,
                "install",
                "passish",
                str(CHART),
                "--create-namespace",
                "-f",
                str(values),
                "--wait",
                "--timeout",
                "180s",
            ],
            env,
        )
        for component in ("api", "postgres"):
            run(
                [*kube, "rollout", "status", f"deployment/passish-{component}", "--timeout=120s"],
                env,
            )
        # Actual HTTP responses, not only the Kubernetes readiness bit.
        request = (
            "import urllib.request; "
            "assert urllib.request.urlopen('http://127.0.0.1:8000/healthz').status == 200"
        )
        run([*kube, "exec", "deployment/passish-api", "--", "python", "-c", request], env)
        run(
            [
                *kube,
                "exec",
                "deployment/passish-postgres",
                "--",
                "sh",
                "-ec",
                'PGPASSWORD="$APP_PASSWORD" psql -h 127.0.0.1 -U passish -d passish -c "SELECT 1"',
            ],
            env,
        )
        permission_check = (
            'if PGPASSWORD="$APP_PASSWORD" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 '
            '-U passish -d passish -c "CREATE TABLE public.local_permission_probe (id integer)" '
            ">/dev/null 2>&1; then exit 1; fi; "
            "if PGPASSWORD=synthetic-invalid psql -h 127.0.0.1 -U passish -d passish "
            '-c "SELECT 1" >/dev/null 2>&1; then exit 1; fi; '
            'PGPASSWORD="$MIGRATION_PASSWORD" psql -v ON_ERROR_STOP=1 -h 127.0.0.1 '
            '-U passish_migrator -d passish -c "BEGIN; '
            'CREATE TABLE public.local_permission_probe (id integer); ROLLBACK;"'
        )
        run(
            [*kube, "exec", "deployment/passish-postgres", "--", "sh", "-ec", permission_check], env
        )
        print("Clean install, HTTP/SQL and database role permissions passed", flush=True)
        rollback_revision = "1"
        registry_check: str | None = None
        if registry:
            registry_check = exercise_registry(directory, env, kube, helm, values)
            rollback_revision = "3"
        run(
            [
                *helm,
                "upgrade",
                "passish",
                str(CHART),
                "-f",
                str(values),
                "--set",
                "config.logLevel=warning",
                "--wait",
                "--timeout",
                "180s",
            ],
            env,
        )
        print("Configuration upgrade passed", flush=True)
        run([*helm, "rollback", "passish", rollback_revision, "--wait", "--timeout", "180s"], env)
        deployment = json.loads(run([*kube, "get", "deployment/passish-api", "-o", "json"], env))
        assert deployment["spec"]["template"]["spec"]["containers"][0]["args"][-1] == "info"
        run([*kube, "exec", "deployment/passish-api", "--", "python", "-c", request], env)
        if registry_check is not None:
            run(
                [*kube, "exec", "deployment/passish-api", "--", "python", "-c", registry_check], env
            )
            run([*kube, "delete", "secret", "passish-registry-identity"], env)
        print("Rollback configuration and HTTP liveness passed", flush=True)
        run(
            [
                *helm,
                "uninstall",
                "passish",
                "--cascade",
                "foreground",
                "--wait",
                "--timeout",
                "120s",
            ],
            env,
        )
        remaining = json.loads(
            run(
                [
                    *kube,
                    "get",
                    "deployments,services,secrets,configmaps,jobs,networkpolicies,serviceaccounts",
                    "-o",
                    "json",
                ],
                env,
            )
        )
        assert all(
            not item["metadata"]["name"].startswith("passish") for item in remaining["items"]
        )
        print("Helm teardown passed", flush=True)
    finally:
        # Unique name was checked absent before creation; never delete an ambient context.
        try:
            if cluster_attempted:
                run(["kind", "delete", "cluster", "--name", name], env)
                assert name not in run(["kind", "get", "clusters"], env).splitlines()
                print("Owned cluster removed", flush=True)
        finally:
            if image_attempted:
                run([podman, "image", "rm", "--ignore", image], env)


def exercise_registry(
    directory: Path,
    env: dict[str, str],
    kube: list[str],
    helm: list[str],
    values: Path,
) -> str:
    """Explicit local mode: create private identities, migrate once, test persisted records."""
    identity = {
        secrets.token_urlsafe(32): {
            "principal_id": "synthetic-local-owner",
            "can_create_organizations": True,
        }
    }
    secret = directory / "identity-secret.json"
    secret.write_text(
        json.dumps(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {"name": "passish-registry-identity"},
                "type": "Opaque",
                "stringData": {"local-identities": json.dumps(identity)},
            }
        )
    )
    secret.chmod(0o600)
    run([*kube, "apply", "-f", str(secret)], env)
    configuration = json.loads(values.read_text())
    configuration.update(
        {
            "registry": {"enabled": True, "identitySecretName": "passish-registry-identity"},
            "migration": {"enabled": True, "command": ["python", "-m", "passish_api.migrate"]},
            "readinessPath": "/readyz",
        }
    )
    values.write_text(json.dumps(configuration))
    run(
        [
            *helm,
            "upgrade",
            "passish",
            str(CHART),
            "-f",
            str(values),
            "--wait",
            "--wait-for-jobs",
            "--timeout",
            "180s",
        ],
        env,
    )
    # Read credentials from injected environment only, never interpolate them in commands/output.
    prelude = (
        "import json,os,urllib.request,urllib.error,subprocess,sys; "
        "base='http://127.0.0.1:8000'; "
        "token=next(iter(json.loads(os.environ['PASSISH_LOCAL_IDENTITIES']))); "
        "headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'}; "
        "send=lambda path,body=None:json.load(urllib.request.urlopen(urllib.request.Request("
        "base+path,data=json.dumps(body).encode() if body is not None else None,"
        "headers=headers))); "
    )
    create = prelude + (
        "assert send('/readyz')=={'status':'ready'}; "
        "org=send('/api/v1/organizations',"
        "{'key':'synthetic-local','display_name':'Synthetic Local'}); "
        "root='/api/v1/organizations/'+org['organization_id']+'/products'; "
        "products=[send(root,{'key':k,'display_name':k.title()}) for k in ['shop','booking']]; "
        "assert len({p['product_id'] for p in products})==2; "
        "print(json.dumps({'root':root,'products':products}))"
    )
    snapshot = json.loads(
        run([*kube, "exec", "deployment/passish-api", "--", "python", "-c", create], env)
    )
    configuration["migration"]["enabled"] = False
    values.write_text(json.dumps(configuration))
    # Disable the Job before configuration upgrades or rollback targets are created.
    run(
        [*helm, "upgrade", "passish", str(CHART), "-f", str(values), "--wait", "--timeout", "180s"],
        env,
    )
    check = prelude + (
        f"snapshot=json.loads({json.dumps(json.dumps(snapshot))}); "
        "assert send('/readyz')=={'status':'ready'}; "
        "actual=send(snapshot['root'])['items']; "
        "order=lambda p:p['product_id']; "
        "assert sorted(actual,key=order)==sorted(snapshot['products'],key=order); "
        "bad=dict(os.environ);bad.pop('PASSISH_LOCAL_IDENTITIES'); "
        "assert subprocess.run([sys.executable,'-c','import passish_api.main'],env=bad,"
        "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode!=0; "
        "bad['PASSISH_LOCAL_IDENTITIES']='{}'; "
        "assert subprocess.run([sys.executable,'-c','import passish_api.main'],env=bad,"
        "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode!=0"
    )
    run([*kube, "exec", "deployment/passish-api", "--", "python", "-c", check], env)
    print(
        "Explicit registry migration, readiness, two products and negative startup checks passed",
        flush=True,
    )
    return check


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dns", help="Optional IP resolver for this image build only")
    parser.add_argument(
        "--registry",
        action="store_true",
        help="Explicit disposable registry/migration/identity acceptance",
    )
    arguments = parser.parse_args()
    env = dict(os.environ)
    # Never inherit an arbitrary remote endpoint or provider override.
    for key in (
        "CONTAINER_HOST",
        "CONTAINER_CONNECTION",
        "DOCKER_HOST",
        "KIND_EXPERIMENTAL_PROVIDER",
    ):
        env.pop(key, None)
    podman = local_podman(env)
    with tempfile.TemporaryDirectory(prefix="passish-local-") as temporary:
        exercise(
            Path(temporary),
            env,
            podman,
            secrets.token_hex(6),
            build_dns=arguments.build_dns,
            registry=arguments.registry,
        )


if __name__ == "__main__":
    main()
