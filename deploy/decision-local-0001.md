# ADR LOCAL-0001: Disposable local installation reference

## Metadata

Scope: [#1](https://github.com/passish/platform/issues/1), O097 / REQ-0097, BC12,
P02, D048 / D063 / D068 / D071, V003. Identity is scoped to deployment records
to avoid collision with the product ADR sequence. Acceptance: proposed, pending
maintainer approval. Implementation: local workflow and optional chart resources
implemented. Validation: see [observed evidence](verification.md); product
validation, backend readiness and schema migration integration remain untested.
Indexed by the [deployment guide](README.md); no earlier ADR is superseded.

## Context and options

The Helm baseline had no exercised local lifecycle or database integration point.
Options were reuse an existing cluster, create a fresh kind cluster, or add a
Compose-only path. Existing clusters risk unrelated data and configuration;
Compose does not exercise the accepted Helm direction. A unique kind cluster
with an isolated kubeconfig exercises Kubernetes without those shared mutations.
Docker is unavailable in the observed environment; an existing loopback Podman
machine provides the local runtime without changing machine or global settings.

For PostgreSQL, options were an external database, a PVC-backed StatefulSet, or a
single disposable Deployment. External data violates this test's scope; durable
storage needs backup, recovery and upgrade policies beyond the first foundation.
An opt-in `Recreate` Deployment with bounded `emptyDir` makes data disposal explicit.

## Proposed choice and rationale

Use the existing chart, explicit release tags and local image archives. The runner
builds the API using frozen locks and preloads the reviewed PostgreSQL image.
Require separate random bootstrap, migration-owner and runtime credentials; pass
only the corresponding URL to each application process. Runtime login cannot
create product tables. Backend migrations own product schema and grants.
Keep database provisioning, read-only readiness and explicit migration execution
separate; no startup migration or absent readiness route is enabled by default.

## Trade-offs and consequences

This reference supports the observed local Podman-machine topology, not every
kind provider. Optional per-build DNS addresses a demonstrated local resolver
failure without changing global configuration. Pulls and ordinary build cache
can remain; destructive global pruning is deliberately excluded. Abrupt process
termination can interrupt automatic cleanup. Ephemeral storage is destroyed on
pod replacement; Helm rollback restores configuration, not data or schema.
Default kind networking does not establish NetworkPolicy enforcement. These are
local test resources, not production deployment, HA or hostile-workload isolation.

## Validation and Implementation

The [verification record](verification.md) separates offline assertions, live
infrastructure evidence and pending backend integration. Negative tests reject
unsafe values, remote engines and existing clusters; failure-path tests assert
owned-resource cleanup. Maintainer acceptance and the wider V003 program remain
independent gates; no decision or validation register is promoted by this record.
