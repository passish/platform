# Disposable local Kubernetes

Refs [#1](https://github.com/passish/platform/issues/1): O097 / REQ-0097, BC12,
P02, D048 / D063 / D068 / D071, V003. The existing Helm baseline is extended;
this implementation does not accept proposed D071 or establish product validation.
This is the local installation foundation for [#14](https://github.com/passish/platform/issues/14);
backend readiness and migrations remain owned by [#15](https://github.com/passish/platform/issues/15).
The scoped decision index is [ADR LOCAL-0001](decision-local-0001.md), proposed
pending maintainer approval; existing product ADR identities are preserved.

## Prerequisites and execution

Use the repository's frozen Python environment, Helm 4.3.3, kind 0.33.0,
kubectl 1.37.4 and a running **local** Podman machine. The runner validates that
the default Podman connection is an existing machine on a loopback SSH endpoint;
remote engines and existing clusters are refused. Native Linux Podman without a
machine connection is currently unsupported. No machine is created or reconfigured.
Podman 6.1.4 client / 6.0.2 server is the observed pair, not a required upgrade.
The node image remains the reviewed `kindest/node:v1.37.0` baseline.

```sh
uv sync --frozen --all-packages
make infra-check
uv run --frozen python -m pytest deploy -q
uv run --frozen python deploy/local.py
```

If the Podman build-container resolver cannot resolve public package registries,
pass `--build-dns` with an explicitly chosen resolver IP, for example
`uv run --frozen python deploy/local.py --build-dns 1.1.1.1`. This changes DNS for
that image build only; it does not change the Podman machine or global networking.

The last command explicitly starts a disposable local exercise: it builds the
API from the root Dockerfile and frozen lock, pulls the pinned PostgreSQL image
through the local engine, saves local image archives, creates
a random `passish-local-` cluster, loads both images, installs Helm into a dedicated
namespace, checks HTTP liveness and SQL connectivity, upgrades log configuration,
rolls back to revision 1, verifies the restored configuration, uninstalls Helm and
removes the cluster. It never uses the current Kubernetes context. Kubeconfig,
Helm state, generated credentials, values and archive live in a temporary private
directory removed on exit; the uniquely tagged API image is removed too.
Pulled base images and build cache may remain; no global prune is performed.
No registry push, ingress, host port, cloud resource or product schema is created.

Cleanup also runs after failures. Commands have bounded timeouts. Termination, host
failure or cleanup errors can leave resources. Failed tool output is suppressed
because it can expose Secret values. Do not copy raw diagnostic output into public
evidence. Existing kubeconfig and Podman connection configuration are never written.

## Configuration and topology

The API-only default remains compatible with chart 0.1.0: non-root read-only
Deployment, tokenless ServiceAccount without Kubernetes rights, ClusterIP Service,
bounded resources and deny-by-default NetworkPolicy. Chart 0.2.0 adds:

| Value | Behavior |
|---|---|
| `config.logLevel` | Explicit Uvicorn log level, default `info`; ordinary stdout/stderr logging |
| `readinessPath` | `/healthz` by default; `/readyz` is an explicit backend integration target |
| `database.enabled` | Default false; enables one disposable PostgreSQL instance and Secret wiring |
| `database.password`, `database.adminPassword`, `database.migrationPassword` | Separate random 32–64 character lowercase hex credentials; required with local PostgreSQL |
| `migration.enabled`, `migration.command` | Default false and empty; opt-in Job requires an explicit backend-owned executable and database |

PostgreSQL uses `docker.io/library/postgres:19.0-bookworm`, checked against the
[official image manifest](https://github.com/docker-library/official-images/blob/master/library/postgres)
and [PostgreSQL release notes](https://www.postgresql.org/docs/release/) on
2026-12-15. It is a stable explicit tag with arm64 support, not an immutable digest
or evidence of compatibility with an unimplemented product schema. Existing tools
retain the [reviewed baseline](../docs/toolchain.md); no shared lock is changed.

PostgreSQL is a single `Recreate` Deployment with a size-limited `emptyDir`.
**Pod replacement and cluster teardown destroy its data.** There is no PVC,
replication, backup, HA, production persistence or data upgrade strategy. The
bootstrap account creates distinct non-superuser `passish` runtime and
`passish_migrator` database-owner logins and an empty database. The runtime has
CONNECT and no public-schema CREATE right. In explicit registry mode, API and migration containers receive
their respective URL through `PASSISH_DATABASE_URL` from different Secret keys.
TCP authentication requires SCRAM even on loopback; Unix-socket bootstrap remains local.
No tables or product migrations are supplied; live permission checks roll back
their synthetic DDL. Backend migrations own table and history privileges.
Kubernetes Secrets are encoded storage, not a production secret-management system.
Credentials must stay constant across Helm upgrades; rotation requires database
coordination and is outside this disposable workflow.

API egress permits only same-release PostgreSQL and kube-system DNS when the
database is enabled. PostgreSQL ingress permits only same-release API/migration
pods on 5432, and denies egress. API ingress remains limited to same-namespace pods
labeled `passish.io/api-access: "true"`. Policies require a capable CNI; default
kind networking is **not evidence of enforced isolation**. Nodes/probes and
`kubectl exec` are distinct from allowed workload ingress. No isolation claim is
made by an offline render or this default-kind exercise.

## Backend integration gates

The foundation mode serves `/healthz` and a failing `/readyz` until registry is configured. Startup/liveness always use that
route. The default readiness probe therefore also uses `/healthz`; it makes no
claim about database connectivity or migration revision. Enable `readinessPath:
/readyz` only after using an image whose backend implements the agreed read-only
dependency/schema check. The disposable runner currently tests process readiness
plus an independent SQL connection; full backend readiness remains pending.

Migrations are **never inferred** from a module name. First install with migrations
disabled and wait for PostgreSQL, then explicitly supply the backend-owned command
on a subsequent Helm upgrade with `--wait --wait-for-jobs`. The ordinary Job has
zero retries, a 120-second deadline, tokenless non-root identity, read-only root
filesystem, temporary storage and bounded resources. The backend must own
idempotency, locking, revision checks and schema semantics. This is an integration
point, not an implemented migration tool; render tests use a synthetic command.
Disable migration after completion before further configuration upgrades/rollbacks
to avoid unintentionally requesting another Job. Helm rollback restores manifests;
it never reverses database migrations or recovers deleted ephemeral data.

For diagnostics on this disposable cluster only, use its explicit kubeconfig,
context and namespace with `kubectl logs deployment/passish-api`,
`kubectl logs deployment/passish-postgres` or migration Job logs. No centralized
log collector or payload-redaction guarantee is added. Do not log database URLs,
credentials, private payloads or raw conversation material.

## Acceptance evidence and limits

`make infra-check` checks the compatible default and runs the deployment tests
through the existing infrastructure check, with no new CI job. `python -m pytest deploy` checks
optional topology, secret references, permissions, explicit migration command,
invalid credential/image/probe/log configuration, remote-runtime rejection,
existing-cluster refusal and cleanup after build/create/install/upgrade/rollback
failures. Mocked cleanup tests and Helm rendering do not establish live behavior.
See [local verification](verification.md) for observed results and pending gates.

Application contracts, product schema/migrations, production rollback, hostile
workload isolation, storage durability and accessibility are outside this
infrastructure change. No user interface or independent product evaluation is
changed. Maintainers retain acceptance authority; issue closure requires the
remaining live and integration evidence.

## Explicit local registry mode (#15)

Run `uv run --frozen python deploy/local.py --registry --build-dns 1.1.1.1` to exercise the backend registration slice in a uniquely owned disposable cluster. Default mode remains explicitly foundation-only: PostgreSQL SQL checks run independently and no database URL or local identity settings are injected into the API. This is a declared mode choice, not a fallback when registry settings are missing.

Registry mode requires database.enabled plus registry.enabled and registry.identitySecretName. The existing Secret must hold local-identities containing a private generated-token-to-synthetic-principal JSON map. The chart injects PASSISH_ENVIRONMENT=local, PASSISH_DATABASE_URL from the runtime Secret key, and PASSISH_LOCAL_IDENTITIES only via that Secret reference. It never writes identity values in a ConfigMap or chart values. Missing/invalid settings fail startup. Do not use this mode for live environments.

The runner creates a private mode-0600 Secret manifest, upgrades with the explicit command `python -m passish_api.migrate` and separate migration URL, waits for the Job and /readyz, registers two products, then disables the Job before creating the configuration rollback target. Backend migrations default runtime grants to passish, require role separation, serialize schema upgrade and grant history SELECT/INSERT only. An API restart reconnects to stored metadata; PostgreSQL pod replacement still destroys emptyDir data.

The workflow checks missing/invalid identity startup in child processes with output suppressed, persisted records after configuration upgrade/rollback, and removes the identity Secret before Helm teardown. See [backend configuration and evidence](../docs/registry-development.md) for wire contracts, detailed tests and remaining #17 gates. V003, NetworkPolicy enforcement and production durability remain unverified.
