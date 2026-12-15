"""Offline contract and failure-path tests; these do not prove cluster behavior."""

import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from deploy import local

CHART = Path(__file__).parent / "helm/passish"
PASSWORD = "a" * 48
DATABASE = [
    "--set",
    "database.enabled=true",
    "--set",
    f"database.password={PASSWORD}",
    "--set",
    f"database.adminPassword={'b' * 48}",
    "--set",
    f"database.migrationPassword={'c' * 48}",
]


def render(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["helm", "template", "test", str(CHART), *arguments], capture_output=True, text=True
    )


def test_default_and_database_contracts() -> None:
    assert (
        yaml.safe_load((CHART / "values.yaml").read_text())["database"]["image"]
        == local.POSTGRES_IMAGE
    )
    default = render()
    assert default.returncode == 0
    assert "kind: Secret" not in default.stdout
    result = render(*DATABASE)
    assert result.returncode == 0, result.stderr
    resources = {
        (item["kind"], item["metadata"]["name"]): item for item in yaml.safe_load_all(result.stdout)
    }
    api = resources["Deployment", "test-api"]["spec"]["template"]["spec"]
    postgres = resources["Deployment", "test-postgres"]["spec"]["template"]["spec"]
    assert api["containers"][0]["readinessProbe"]["httpGet"]["path"] == "/healthz"
    assert not any(item["name"] == "PASSISH_DATABASE_URL" for item in api["containers"][0]["env"])
    assert "passish:" in resources["Secret", "test-database"]["stringData"]["database-url"]
    assert (
        "passish_migrator:" in resources["Secret", "test-database"]["stringData"]["migration-url"]
    )
    assert postgres["automountServiceAccountToken"] is False
    assert postgres["containers"][0]["securityContext"]["readOnlyRootFilesystem"] is True
    assert postgres["containers"][0]["env"][0] == {
        "name": "POSTGRES_INITDB_ARGS",
        "value": "--auth-host=scram-sha-256 --auth-local=trust",
    }
    assert "emptyDir" in postgres["volumes"][0]
    assert not any(
        kind in {"PersistentVolume", "PersistentVolumeClaim", "ClusterRole"}
        for kind, _ in resources
    )
    policy = resources["NetworkPolicy", "test-postgres"]["spec"]
    assert policy["egress"] == []
    assert policy["ingress"][0]["from"][0]["podSelector"]["matchLabels"] == {
        "app.kubernetes.io/instance": "test",
        "app.kubernetes.io/name": "passish-api",
    }
    assert not any(kind == "Job" for kind, _ in resources)


@pytest.mark.parametrize(
    "arguments",
    [
        ["--set", "database.enabled=true"],
        [*DATABASE, "--set", "database.password=unsafe:password"],
        ["--set", "readinessPath=/nonexistent"],
        ["--set", "config.logLevel=invalid"],
        ["--set", "migration.enabled=true"],
        [*DATABASE, "--set", "migration.enabled=true"],
        [*DATABASE, "--set", "database.image=postgres:latest"],
    ],
)
def test_invalid_values_rejected(arguments: list[str]) -> None:
    assert render(*arguments).returncode != 0


def test_explicit_migration_and_readiness() -> None:
    result = render(
        *DATABASE,
        "--set",
        "migration.enabled=true",
        "--set",
        "migration.command={python,-m,synthetic_migration}",
        "--set",
        "readinessPath=/readyz",
    )
    assert result.returncode == 0, result.stderr
    documents = list(yaml.safe_load_all(result.stdout))
    job = next(item for item in documents if item["kind"] == "Job")
    assert job["spec"]["backoffLimit"] == 0
    assert job["spec"]["activeDeadlineSeconds"] == 120
    assert job["spec"]["template"]["spec"]["containers"][0]["command"] == [
        "python",
        "-m",
        "synthetic_migration",
    ]
    reference = job["spec"]["template"]["spec"]["containers"][0]["env"][0]["valueFrom"]
    assert reference["secretKeyRef"]["key"] == "migration-url"
    api = next(
        item
        for item in documents
        if item["metadata"]["name"] == "test-api" and item["kind"] == "Deployment"
    )
    assert (
        api["spec"]["template"]["spec"]["containers"][0]["readinessProbe"]["httpGet"]["path"]
        == "/readyz"
    )


def test_registry_identity_is_explicit_and_secret_referenced() -> None:
    for arguments in [
        ["--set", "registry.enabled=true"],
        [*DATABASE, "--set", "registry.enabled=true"],
        [
            *DATABASE,
            "--set",
            "registry.enabled=true",
            "--set",
            "registry.identitySecretName=INVALID",
        ],
    ]:
        assert render(*arguments).returncode != 0
    result = render(
        *DATABASE,
        "--set",
        "registry.enabled=true",
        "--set",
        "registry.identitySecretName=synthetic-local-identities",
    )
    assert result.returncode == 0
    resources = list(yaml.safe_load_all(result.stdout))
    api = next(
        r for r in resources if r["kind"] == "Deployment" and r["metadata"]["name"] == "test-api"
    )
    env = {
        entry["name"]: entry for entry in api["spec"]["template"]["spec"]["containers"][0]["env"]
    }
    assert env["PASSISH_ENVIRONMENT"]["value"] == "local"
    assert env["PASSISH_DATABASE_URL"]["valueFrom"]["secretKeyRef"]["key"] == "database-url"
    assert env["PASSISH_LOCAL_IDENTITIES"]["valueFrom"]["secretKeyRef"] == {
        "name": "synthetic-local-identities",
        "key": "local-identities",
    }
    assert "can_create_organizations" not in result.stdout


def test_registry_runner_disables_migration_before_rollback_target(tmp_path: Path) -> None:
    values = tmp_path / "values.json"
    values.write_text("{}")
    calls = []

    def fake_run(arguments: list[str], env: dict[str, str], **kwargs: object) -> str:
        calls.append((arguments, json.loads(values.read_text())))
        if "exec" in arguments and "print(json.dumps" in arguments[-1]:
            return json.dumps({"root": "/synthetic", "products": []})
        return ""

    with patch.object(local, "run", fake_run):
        check = local.exercise_registry(tmp_path, {}, ["kubectl"], ["helm"], values)
    assert "PASSISH_LOCAL_IDENTITIES" in check
    upgrades = [(arguments, config) for arguments, config in calls if "upgrade" in arguments]
    assert len(upgrades) == 2
    assert upgrades[0][1]["migration"]["command"] == ["python", "-m", "passish_api.migrate"]
    assert upgrades[0][1]["migration"]["enabled"] is True
    assert upgrades[1][1]["migration"]["enabled"] is False
    secret = tmp_path / "identity-secret.json"
    assert secret.stat().st_mode & 0o777 == 0o600
    assert "local-identities" in json.loads(secret.read_text())["stringData"]


def test_remote_podman_rejected() -> None:
    remote = [
        {
            "Default": True,
            "IsMachine": True,
            "Name": "remote",
            "URI": "ssh://root@remote.invalid/run/podman.sock",
        }
    ]
    with patch.object(local, "run", return_value=json.dumps(remote)):
        with pytest.raises(RuntimeError, match="non-local"):
            local.local_podman({})


def test_existing_cluster_never_mutated(tmp_path: Path) -> None:
    with patch.object(local, "run", return_value="passish-local-collision\n") as runner:
        with pytest.raises(RuntimeError, match="reuse"):
            local.exercise(tmp_path, {"PATH": os.defpath}, "/usr/bin/podman", "collision")
    assert runner.call_count == 1
    assert runner.call_args.args[0] == ["kind", "get", "clusters"]


@pytest.mark.parametrize("failure", ["build", "create", "install", "upgrade", "rollback"])
def test_failure_cleans_only_owned_resources(tmp_path: Path, failure: str) -> None:
    calls = []

    def fake_run(args: list[str], env: dict[str, str], *, timeout: int = 300) -> str:
        calls.append(args)
        if failure in args and "delete" not in args:
            raise RuntimeError("synthetic failure")
        if "get" in args and "deployment/passish-api" in args:
            return json.dumps(
                {"spec": {"template": {"spec": {"containers": [{"args": ["info"]}]}}}}
            )
        return ""

    with patch.object(local, "run", side_effect=fake_run):
        with pytest.raises(RuntimeError, match="synthetic failure"):
            local.exercise(tmp_path, {"PATH": os.defpath}, "/usr/bin/podman", "owned")
    assert ["/usr/bin/podman", "image", "rm", "--ignore", "localhost/passish-local:owned"] in calls
    deletion = ["kind", "delete", "cluster", "--name", "passish-local-owned"]
    assert (deletion in calls) == (failure != "build")
    assert all(
        "--kubeconfig" in call and "kind-passish-local-owned" in call
        for call in calls
        if call[0] in {"kubectl", "helm"}
    )


def test_failed_command_does_not_disclose_secrets() -> None:
    failure = subprocess.CompletedProcess(["helm", "install"], 1, PASSWORD, PASSWORD)
    with patch.object(subprocess, "run", return_value=failure):
        with pytest.raises(RuntimeError) as caught:
            local.run(["helm", "install"], {})
    assert PASSWORD not in str(caught.value)


def test_complete_lifecycle_is_isolated_and_cleans_up(tmp_path: Path) -> None:
    calls = []

    def fake_run(args: list[str], env: dict[str, str], *, timeout: int = 300) -> str:
        calls.append(args)
        assert env["KUBECONFIG"] == str(tmp_path / "kubeconfig")
        if "get" in args and "deployment/passish-api" in args:
            return json.dumps(
                {"spec": {"template": {"spec": {"containers": [{"args": ["info"]}]}}}}
            )
        if "get" in args and args[0] == "kubectl":
            return json.dumps({"items": []})
        return ""

    with patch.object(local, "run", side_effect=fake_run):
        local.exercise(
            tmp_path, {"PATH": os.defpath}, "/usr/bin/podman", "success", build_dns="192.0.2.53"
        )
    build = next(call for call in calls if "build" in call)
    assert build[2:4] == ["--dns", "192.0.2.53"]
    for action in ("install", "upgrade", "rollback", "uninstall"):
        assert any(call[0] == "helm" and action in call for call in calls)
    assert ["kind", "delete", "cluster", "--name", "passish-local-success"] in calls
    assert calls[-1] == [
        "/usr/bin/podman",
        "image",
        "rm",
        "--ignore",
        "localhost/passish-local:success",
    ]
    assert (tmp_path / "values.json").stat().st_mode & 0o777 == 0o600


def test_validated_podman_connection_is_pinned() -> None:
    connection = [
        {
            "Default": True,
            "IsMachine": True,
            "Name": "synthetic-local",
            "URI": "ssh://root@127.0.0.1:50000/run/podman.sock",
        }
    ]
    env = {"CONTAINER_HOST": "ssh://remote.invalid", "CONTAINER_SSHKEY": "unused"}
    with patch.object(local, "run", side_effect=[json.dumps(connection), "local-vm"]):
        local.local_podman(env)
    assert env == {"CONTAINER_CONNECTION": "synthetic-local"}


def test_invalid_build_dns_rejected_before_mutation(tmp_path: Path) -> None:
    with patch.object(local, "run") as runner:
        with pytest.raises(ValueError):
            local.exercise(
                tmp_path,
                {"PATH": os.defpath},
                "/usr/bin/podman",
                "unused",
                build_dns="remote.invalid",
            )
    runner.assert_not_called()
