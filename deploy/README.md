# Infrastructure baseline

Run `make infra-check` to lint and render the chart. No install or cluster creation is automatic. Build the root-context API image before any authorized deployment; the default tag is a local development image, not a published registry reference. Pin image digests and review base-image provenance before release.

The chart exposes only ClusterIP liveness HTTP on port 8000. Ingress is limited to same-namespace pods labeled `passish.io/api-access: "true"`; egress is denied. These policies require a NetworkPolicy-capable CNI. kind's default networking may not enforce them; verify enforcement with an appropriate CNI before isolation claims. kubelet probes are distinct from authorized workload access.

The readiness probe currently reuses liveness because the skeleton has no dependencies. Replace with explicit dependency readiness when adding services. The tokenless service account has no Kubernetes execution rights. No secrets, persistence, ingress/TLS, control-plane permissions or worker Jobs are configured. Helm rendering is not a deployment test.
