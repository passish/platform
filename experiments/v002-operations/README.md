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

- Each run has unique names: kind cluster `v002ops-<run>`, node
  `v002ops-<run>-control-plane` and Podman network `v002ops-<run>-net` (`--internal`).
  The namespace is `v002ops` and the image `localhost/v002ops-app:dev`. Runs recorded
  before this change used the fixed names `v002ops` and `v002ops-net`.
- Ownership is fail-closed (`harness/ownership.py`). Before creating anything, `run`
  refuses if any of its names, its kind label or its run directory already exist, or if
  a listing fails. It records each resource's exact ID in
  `<stage>/runs/<run>/ledger.json` once, at creation. Setup fails if the node cannot be
  captured after `kind create`.
- Teardown removes only ledger-recorded IDs that still match their name and labels:
  the node container (stop, then remove without force), its recorded volumes (only when
  labelled for the run and unused) and the network (only by recorded ID, with no
  dependents, never forced). Unrecorded or replaced resources, dependents and failed
  listings stop deletion. They are reported as unclean with a manual diagnostic,
  including leftovers found by name or label that the ledger does not hold. `kind
  delete` is not used.
- `kubectl` and a staged Linux `helm` run inside the kind node through `podman exec`.
  The host never contacts the API server. The kubeconfig that kind writes goes to
  `<stage>/runs/<run>/kubeconfig` (gitignored) and is deleted on teardown. No shared kubeconfig is
  read or written.
- The only change outside the containers is a route for the Service CIDR inside the
  kind node's own network namespace (see the doc for why).
- Synthetic local-only credentials only. Test CA keys are written to
  `<stage>/runs/<run>/ca/<name>/`. That directory is recorded in the ledger, never
  reused, and its known files are deleted on teardown. With `--keep`, they stay until
  `down`.

## Commands

```sh
python3 harness/ops.py stage           # online, into an empty stage dir only
python3 harness/ops.py run             # offline: verify stage, create, run, tear down
python3 harness/ops.py run --only worker-failover --keep
python3 harness/ops.py run --initial-ca --only mtls-custom-ca
python3 harness/ops.py down --run-id <run>   # ledger-based teardown of one run; verify
python3 harness/ops.py inventory       # read-only: staged files and image presence
uv run --frozen pytest                 # offline unit tests, including refusal paths
```

`stage` refuses a non-empty stage directory and an existing app image tag. It reuses
images that are already present instead of re-pulling them, and hashes every staged
file into `manifest.json`. `run` refuses a stage whose files are missing, extra or
changed. The harness never removes images: the image store is shared, so image removal
is a manual, individually verified decision. `stage` writes the prior image list to
`preexisting-images.txt` to support that decision.

`run` tears down in a `finally` block with SIGINT and SIGTERM handlers, and writes the
cleanup report into `evidence/<run>/summary.json`. Exit status: 0 all passed and
clean; 2 a scenario failed; 130 interrupted; 3 refused before creating anything; 4
cleanup unclean or unverified (this overrides the others); 5 resources kept on purpose
with `--keep`. Teardown and the refusal paths are covered offline with a fake engine
(`tests/test_ownership.py`). They have not been exercised against a live cluster since
this change. The evidence directories from earlier runs were produced by the previous,
name-based teardown.

The host needs Podman (rootful machine), kind 0.33, curl, openssl and Python 3.
`helm` on the host is used only to pull charts during staging. Keep within a 4 CPU /
9 GiB machine and do not run this concurrently with other heavy container work.
