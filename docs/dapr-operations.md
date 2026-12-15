# V002 Dapr Workflow operations evidence

[Issue #10](https://github.com/passish/platform/issues/10) · [ADR 0024](adr/0024-dependency-freedom.md) · [RFC 0002](mission-orchestration.md) · [Validation V002](validation.md#v002-durable-orchestration) · [Comparison protocol](adr/orchestration-comparison.md)

Operations experiment recorded 2026-12-15. It complements the failure-point prototype
(`experiments/v002-dapr/`, PR #27). That prototype interrupts business mutations. This
experiment asks how the same community runtime behaves while it is operated: upgraded,
rolled back, re-versioned, failed over, re-keyed, backed up and restored, and restarted
offline.

This page records observations on one disposable single-node cluster on one host. It
does not accept or select Dapr. It does not change the V002 validation state, and it
gives no V003 (Kubernetes execution) or V007 (provisioning) evidence. The kind cluster
here is a test fixture, not a Kubernetes execution trial. Each result below is marked
observed, adverse, partly observed or open.

## Question and scope

Can a self-hosted Dapr Workflow installation be operated disconnected, with approval
waits in flight, without losing workflows or repeating business effects? Which
operational limits must an engine decision record account for?

In scope: `experiments/v002-operations/`, a synthetic target, one kind cluster on a
Podman network with no gateway, and this page. Out of scope: Passish application code,
shared registers, production, external clusters, real credentials and models.

## Artifacts, versions and licenses

Versions were checked against their official registries on 2026-12-15, and
prereleases were excluded. 1.18.12 is the latest 1.18 patch and serves as the upgrade
source. The SDK uses the same 7-day `exclude-newer` cooldown as PR #27, so it is
`dapr==1.19.0`.

| Artifact | Exact identity (linux/arm64) | License |
|---|---|---|
| Dapr Helm chart | `dapr-1.18.12.tgz` sha256 `af51c1a7068e1adb37060401687106f6974c3c650898b60f0513723cde23f8d5`, `dapr-1.19.3.tgz` sha256 `9ed6cc11de044e234f47f25860ecd610b9bcc663b0388fc49412a84698ff7d23` | Apache-2.0 |
| Dapr control plane | `ghcr.io/dapr/{operator,placement,scheduler,sentry,injector}` 1.18.12 and 1.19.3; image IDs and repo digests in `summary.json` | Apache-2.0 |
| Dapr sidecar | `ghcr.io/dapr/daprd` 1.18.12 (`021d174d…`) and 1.19.3 (`329e8462…`, same image as `docker.io/daprio/daprd:1.19.3` in PR #27) | Apache-2.0 |
| Scheduler embedded etcd | inside `ghcr.io/dapr/scheduler` | Apache-2.0 |
| Dapr Python SDK | `dapr==1.19.0` (workflow extension bundled) | Apache-2.0 |
| PostgreSQL | `postgres:19.0-alpine3.25`, `sha256:5ff02674…f552c89` | PostgreSQL License |
| Python base | `python:3.15.3-slim-trixie`, `sha256:b70a7fb3…743e41d` | PSF-2.0 plus Debian package licenses |
| Helm (in-node) | `helm-v4.3.3-linux-arm64.tar.gz` sha256 `4df87b2e…ca462637`, verified against the published checksum | Apache-2.0 |
| kind / node image | kind v0.33.0, `kindest/node:v1.37.0@sha256:a1ed56cf…adff580ae5` | Apache-2.0 (Kubernetes, containerd and others inside the node image: not audited) |
| Prototype adapter only | `psycopg[binary]==3.3.9` | LGPL-3.0-only |

The full chart and archive hashes, image IDs and repo digests are in each run's
`summary.json` under `stage_manifest`. The licenses come from upstream repository
license files and package metadata. A transitive license and CVE audit of the images
(distroless bases, the kind node image) has not been done. psycopg belongs to the
prototype and needs review against the [licensing policy](licensing.md) before any
distribution.

## Topology and isolation

```mermaid
flowchart LR
  subgraph net["Podman --internal network v002ops-net (no gateway)"]
    subgraph node["kind node v002ops (Kubernetes v1.37.0)"]
      subgraph cp["dapr-system"]
        sentry & operator & injector
        placement["placement (1 or 3)"]
        scheduler["scheduler x3 (etcd, PVC each)"]
      end
      subgraph ns["namespace v002ops"]
        w1["worker pod: app + daprd"] & w2["worker pod: app + daprd"]
        pg[("PostgreSQL: db dapr (engine) + db target (synthetic)")]
      end
    end
  end
```

- The workflow is `approval`: `prepare` activity, then wait for the `approve` external
  event (optionally after a durable timer), then `commit` activity. Every activity
  commits an attempt row, then an effect row, in a target table with no uniqueness. A
  repeated execution therefore stays visible.
- Engine state uses `state.postgresql` v2 with `actorStateStore: true`. Durable timers
  and activity reminders live in the Dapr scheduler (embedded etcd, 3 members always).
- `kubectl` and a staged Linux `helm` run inside the node via `podman exec`. The host
  never uses a kubeconfig. Everything owned is named `v002ops` and removed on every
  exit path.
- **Required deviation:** on a network with no gateway, the node has no default route.
  Host-network components such as kube-apiserver then get `ENETUNREACH` for ClusterIP
  addresses. The Dapr injector webhook (`failurePolicy: Ignore`) failed open, and
  worker pods started **without sidecars** (first smoke run). The harness adds a
  `10.96.0.0/16` route inside the node's own network namespace, after creation and
  again after a node restart. Any disconnected Kubernetes installation needs an
  equivalent route, and a check that pods actually received `daprd`.

## Runs

| Run | Scope | Result |
|---|---|---|
| `r12151017a40d` (full1) | install + 11 scenarios | 10/12 passed; 2 failed (below). Teardown clean. |
| `r12151036b3cf` | focused, interrupted by SIGTERM during cluster creation (shared-VM slot conflict) | Exit 130, teardown clean |
| `r12151041f780` (focus2) | install, runtime-upgrade, incompatible-unpatched, mtls-rotation, ha-control-plane | 2/5 passed; failures diagnosed below. Teardown clean. |
| `CONFIRMATION_RUN` | install + 11 scenarios with the corrected harness | CONFIRMATION_RESULT |

Failed checks are preserved in the evidence. A failed expectation is not rewritten as
a pass. Where a scenario's expectation was wrong, the scenario was changed to record
the observed behaviour, and its docstring names the run that showed it.

## Results

### Rolling runtime upgrade and rollback: observed

- **1.18.12 → 1.19.3** (`runtime-upgrade`, passed in full1 and focus2). Six instances
  waited for approval and one waited on a 150 s durable timer with its approval already
  buffered. The Helm upgrade of the control plane took 12.8–28.9 s. A worker status
  query through an old 1.18.12 sidecar against the new control plane succeeded. A
  rolling restart moved both sidecars to 1.19.3 (7.7–11.1 s). All waits survived,
  approvals completed them, the timer fired after the upgrade, and every step had
  exactly one effect.
- Helm does not upgrade CRDs. The harness applies the chart's `crds/` first. This
  manual step must be part of any runbook.
- **1.19.3 → 1.18.12** (`runtime-rollback`, passed in full1). Four instances started on
  1.19.3 resumed and completed on 1.18.12, with one effect per step, and the stack was
  rolled forward again. CRDs stayed at the 1.19.3 schema during the rollback. That
  worked here but is not a supported-downgrade claim. SDK 1.19.0 talked to both runtime
  versions in these paths only.

### Workflow code versioning, replay and drain: observed, with adverse limits

- **Patched change** (`app-patch-upgrade`, passed). Four v1 instances were waiting when
  a rolling update deployed code that uses `ctx.is_patched("v2-prepare")`. Their replay
  kept the original `effect` activity, while new instances took `effect_v2`. All
  completed once.
- **Unpatched change** (`incompatible-unpatched`). Renaming an already-executed
  activity without a patch made the SDK raise `NonDeterminismError`, and the instances
  went to **FAILED, which is terminal**. full1 expected redeploying compatible code to
  recover them, and it did not (check failed, preserved). focus2 confirmed that FAILED
  stays FAILED after redeploying. Recovery: `rerun_workflow_from_event` from the
  approval-wait timer event created new instances. The original `prepare` was
  replayed, not re-executed, and the reruns completed after a fresh approval (one
  prepare effect per original, one commit per rerun). Operators must re-approve, and a
  rerun does not carry the custom status forward.
- **Undrained code rollback** (`rollback-and-drain`, passed). Rolling v2 back to v1
  while v2-started instances waited made them **STALLED**, a different outcome from
  the FAILED above: patch-history mismatch stalls, while activity mismatch fails.
  Rolling forward to v2 recovered them with no repeated effect. A **drained rollback**
  (complete all v2 instances, verify that none is open via the list API, then roll
  back) caused no stall.
- Implication for an adoption decision: code changes need `is_patched` (or named
  versions, untested here), an automated replay or compatibility gate before rollout,
  and a drain or roll-forward-only rollback policy. One unguarded deploy can
  terminally fail every in-flight mission it touches.

### Worker failover: observed

`worker-failover`, passed. With two worker replicas and six commit activities sleeping
10 s, the pod holding five of them was force-deleted. All six instances completed in
12.6 s. Five commit activities **ran again** (attempts 2, effects 1). The kill happened
before the effect write, so no duplicate effect occurred. Activities are at least
once: a kill after the effect write would duplicate it unless the target or ledger
deduplicates, as PR #27's reconciliation does.

### mTLS and certificate rotation: partly observed, one adverse result

- mTLS was enabled (`daprsystem` configuration). Workload certificates were issued
  with a 4-minute TTL, and every component logged renewal at about 62% of the TTL. Renewal
  ran continuously throughout each run without disrupting workflows.
- **Root rotation**: the trust-bundle Secret was replaced and the control plane
  restarted. Until they were restarted, old sidecars failed `x509: certificate signed by
  unknown authority` against placement and scheduler. Waits survived, and instances
  completed once after the worker restart, with an outage of about 30 s.
- **Adverse:** the supplied CA was not adopted. An openssl-generated ECDSA P-256 root
  and issuer was tried in two formats: PKCS#8 key in full1, SEC1 key in focus2. Both
  times Sentry ended up with its own new self-generated `O=cluster.local` root. The
  Secret's field managers were only `helm` and `sentry`, and Sentry logged `Issuer
  credentials changed; reloading` every 2 s for at least 8 s. Supplying our own CA
  through this out-of-band path is therefore **failed/unknown**. The documented
  Helm-values path (`dapr_sentry.tls.*`) and the Dapr CLI path were not tried. Note that
  values-managed certificates are removed by any later `helm upgrade` that omits
  them. An out-of-band root survived a later upgrade in focus2.

### High availability: partly observed, harness corrected

- The scheduler always runs 3 etcd members (not configurable down). Placement runs 1,
  or 3 with HA.
- Switching placement to HA in place failed in full1: `helm upgrade` cannot change the
  StatefulSet's immutable `volumeClaimTemplates`. Orphan-deleting the StatefulSet let
  the upgrade through in focus2. The orphaned single-replica pod then deadlocked the
  3-replica raft (1/3 ready until Helm's 8-minute timeout). The corrected procedure
  deletes the old placement pods too, with a short placement outage. Results with that
  procedure: CONFIRMATION_HA.
- The single node gives no node-failure tolerance. Replicas share one kernel and disk.

### Backup and restore: partly observed, one adverse result

- **Full restore** (`backup-restore-full`, passed). Workers were scaled to 0
  (quiesce) and `pg_dump -Fc` taken of database `dapr` (34 KB). The scheduler was
  scaled to 0 and each member's data directory archived (413 KB). Scheduler PVCs were
  deleted and `dapr` dropped and recreated. Restore ran the reverse steps, then
  scaled up. Waiting instances completed once after approval, and a 100 s durable
  timer fired after the restore. Backup took 6.8 s and restore 21.3 s.
- **PostgreSQL-only restore** (`backup-restore-pg-only`). Waits restored and completed
  once. The durable-timer instance stayed **RUNNING indefinitely with no error**: its
  timer lived in the wiped scheduler. full1 recorded this as an expected loss. It is
  now treated as a restore failure. Engine state is split across PostgreSQL and
  scheduler etcd, and both must be backed up consistently (quiesced). Nothing in the
  instance status shows a stranded timer.
- Not covered: online (unquiesced) backup, point-in-time recovery, restore to a
  different cluster or namespace, and export of workflow history to another engine.

### Offline startup and administration: observed

`offline-restart-admin`, passed. The node container was stopped and started on the
internal network. Everything was ready again in 63.7 s with egress still blocked, once
the Service route was re-added. Waits survived. Administration through the SDK and the
local sidecar only (no Dapr CLI, dashboard or account) covered approve, pause (an
approval was held while suspended), resume, terminate, list, history and purge. Every
step had exactly one effect. Install, upgrades and rollback also ran offline from
staged charts, images and an in-node Helm.

## Resource observations

These are point samples from `crictl stats` (working set) and `podman stats` on the node
container, from `resources.json` in full1. They are not capacity measurements.

| Component | Working set |
|---|---|
| Whole kind node (Kubernetes + Dapr + PostgreSQL + 2 workers) | 1.3–2.0 GB across scenarios |
| kube-apiserver | 246–294 MiB |
| Dapr control plane (operator, sentry, injector, placement x1, scheduler x3) | about 130–220 MiB in total; scheduler members 35–67 MiB each |
| Worker pod: Python app / daprd | about 44–47 MiB / 27–34 MiB each |
| PostgreSQL | 42–52 MiB |

- Storage: each scheduler PVC used about 122 MiB at install (etcd preallocation), about
  366 MiB in total. The `dapr` database was about 8 MB, and the PostgreSQL volume about
  80 MB.
- CPU: `podman stats` reports only an average since start (50–70%), which is not a
  per-scenario figure. CPU cost per workflow was not measured.
- Recovery times observed: worker failover 12.6 s; node restart to ready 63.7 s;
  control-plane upgrade 12.8–28.9 s; sidecar rollout 7.7–32.5 s; root rotation outage
  about 30 s.

## Dependency freedom criteria

| Criterion (ADR 0024) | Status from this experiment |
|---|---|
| OSI license for runtime, SDK, chart and images used | Observed for upstream sources (Apache-2.0). The image transitive audit is open. |
| Essential functions self-hosted and disconnected after staging | Observed for install, upgrade, rollback, failover, backup/restore and administration on one node. The Service-route deviation is required. |
| No account, activation or external telemetry | No account or activation was used. Metrics were disabled. Egress was blocked by construction. No packet capture was taken here (PR #27 has one), so absence of attempts is not shown. |
| Upgrades and recovery | Observed with the limits above. Bring-your-own CA is failed/unknown. A PostgreSQL-only restore loses timers silently. |

## Not tested

Multi-node clusters and node loss; placement HA results without the corrected
procedure; named workflow versions; replay gates in CI; online backup and point-in-time
recovery; restore to another cluster; history export or migration; supplying our own
CA through Helm values or the CLI; large workloads, throughput and CPU cost; concurrent
duplicate activities across replicas; image CVE and license scans; the Dapr CLI and
dashboard; Temporal, Hatchet or DBOS.

## Reproduce

See `experiments/v002-operations/README.md`. `stage` is the only online step. `run`
creates, tests and tears down. It needs a host that can run a kind node with about
2.5 GB RAM.
