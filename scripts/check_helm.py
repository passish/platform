"""Check meaningful safety properties of the rendered chart, without a cluster."""

import subprocess
import sys
from pathlib import Path

import yaml

CHART = Path(__file__).resolve().parents[1] / "deploy/helm/passish"
rendered = subprocess.check_output(["helm", "template", "foundation-check", str(CHART)], text=True)
resources = {item["kind"]: item for item in yaml.safe_load_all(rendered)}
assert set(resources) == {"ServiceAccount", "Deployment", "Service", "NetworkPolicy"}
spec = resources["Deployment"]["spec"]["template"]["spec"]
assert spec["automountServiceAccountToken"] is False
assert spec["securityContext"]["runAsNonRoot"] is True
container = spec["containers"][0]
assert container["securityContext"]["readOnlyRootFilesystem"] is True
assert container["securityContext"]["allowPrivilegeEscalation"] is False
assert container["securityContext"]["capabilities"]["drop"] == ["ALL"]
assert container["resources"]["requests"] and container["resources"]["limits"]
assert resources["NetworkPolicy"]["spec"]["egress"] == []
assert resources["Service"]["spec"]["type"] == "ClusterIP"
invalid = subprocess.run(
    ["helm", "template", "invalid", str(CHART), "--set", "replicaCount=0"],
    capture_output=True,
)
assert invalid.returncode != 0, "Schema must reject invalid replica count"
print("Rendered Helm security properties and invalid-values rejection passed")
subprocess.run(
    [sys.executable, "-m", "pytest", str(CHART.parents[1] / "test_local.py"), "-q"],
    check=True,
)
