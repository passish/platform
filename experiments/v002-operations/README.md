# V002 Dapr Workflow operations experiment

Isolated, disposable experiment. Nothing in `apps/` or `packages/` imports it, and it
is not part of any default build or deployment. Results and limits are recorded in
[docs/dapr-operations.md](../../docs/dapr-operations.md). This complements the
failure-point prototype in `experiments/v002-dapr/` (PR #27) and does not replace it.

## What it exercises

A Python approval workflow (`src/v002ops/workflows.py`) on the community Dapr runtime
in a single-node kind cluster. The workflow runs prepare, then waits for an external
`approve` event, then commits. Every activity records an attempt row and an effect row
in a synthetic PostgreSQL target that has no uniqueness constraint. A repeated
execution therefore stays visible. Engine state uses the Dapr `state.postgresql` v2
component in a separate database on the same disposable server.

Scenarios (`harness/ops.py`):

| Name | Operation |
|---|---|
| `install-offline` | Internal network, staged images, Helm from a staged chart, egress probe |
| `runtime-upgrade` | Dapr 1.18.12 → 1.19.3 with approval waits and a durable timer in flight |
| `runtime-rollback` | 1.19.3 → 1.18.12 with waits started on 1.19.3, then forward again |
| `app-patch-upgrade` | Rolling code change guarded by `ctx.is_patched` |
| `incompatible-unpatched` | The same change without a patch, then recovery by redeploying |
| `rollback-and-drain` | Code rollback without and with draining in-flight instances |
| `worker-failover` | Force-delete a worker pod while commit activities run |
| `mtls-rotation` | mTLS check, short workload certificate TTL, Secret-only root and issuer replacement (kept as a negative control: Sentry regenerates its CA) |
| `mtls-custom-ca` | needs `--initial-ca`: custom root and issuer through Helm values from first install, rotation through `helm upgrade`, with bundle, pod-spec anchor and issued-chain checks |
| `ha-control-plane` | Placement HA, replica loss, scheduler quorum loss and recovery |
| `backup-restore-full` | pg_dump plus scheduler volume backup, wipe, restore |
| `backup-restore-pg-only` | pg_dump only, wipe, restore with an empty scheduler |
| `offline-restart-admin` | Node restart offline; pause, resume, terminate, list, history, purge |

## Isolation

- Everything is named `v002ops`: kind cluster `v002ops`, Podman network `v002ops-net`
  (`--internal`), namespace `v002ops` and image `localhost/v002ops-app:dev`.
- `kubectl` and a staged Linux `helm` run inside the kind node through `podman exec`.
  The host never contacts the API server. The kubeconfig that kind writes goes to
  `.stage/kubeconfig` (gitignored) and is deleted on teardown. No shared kubeconfig is
  read or written.
- The only change outside the containers is a route for the Service CIDR inside the
  kind node's own network namespace (see the doc for why).
- Synthetic local-only credentials only. Rotated test CA keys stay in `.stage/`.

## Commands

```sh
python3 harness/ops.py stage           # online: charts, helm, images, app build, archives
python3 harness/ops.py run             # offline: create, run all scenarios, tear down
python3 harness/ops.py run --only worker-failover --keep
python3 harness/ops.py run --initial-ca --only mtls-custom-ca
python3 harness/ops.py down            # remove cluster, network, kubeconfig; verify
python3 harness/ops.py unstage         # remove images added by stage and the stage dir
uv run --frozen pytest                 # unit tests for the code variants
```

`run` tears down in a `finally` block with SIGINT and SIGTERM handlers, and writes the
cleanup verification into `evidence/<run>/summary.json`. `unstage` keeps any image
that was present before staging, because the image store is shared.

The host needs Podman (rootful machine), kind 0.33, curl, openssl and Python 3.
`helm` on the host is used only to pull charts during staging. Keep within a 4 CPU /
9 GiB machine and do not run this concurrently with other heavy container work.
