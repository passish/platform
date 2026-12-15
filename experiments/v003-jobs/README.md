# #49 cluster trial: V003 Jobs, Kueue admission and V007 provisioning

Refs [#49](https://github.com/passish/platform/issues/49) and [#10](https://github.com/passish/platform/issues/10). Results and their limits are in [environment and Jobs evidence](../../docs/environment-jobs.md). This directory is an isolated experiment. It is not part of the default build, CI or deployment.

## What it runs

`trial.py` exercises the product adapters against one newly created disposable cluster:

- **V003 native Jobs**: `KubernetesJobEngine` and `KubectlApi` for a healthy Job, duplicate starts, quota exhaustion followed by cancellation of a pending Job, pod loss, deadline expiry, TTL removal, isolation by namespace and run, and fresh adapter objects.
- **Kueue**: the official pinned release manifest, checked against the published asset digest, and a ClusterQueue with capacity for two of three Jobs. Admission only: product priority stays in BC06.
- **V007**: `EnvironmentService` with the real admission service on a fresh database of an explicitly configured loopback PostgreSQL server. Two unrelated synthetic targets are provisioned twice each, then reset, cancelled, failed and left stuck on purpose.

The `source` ConfigMap each target runs is an isolated, fingerprinted source input. It does **not** demonstrate a source build: nothing is compiled or packaged.

## Safety bounds

- One owned Podman network and kind cluster per run, with a unique random identity. The network and node container IDs are recorded at creation. Teardown verifies those IDs, the kind label and that no other container uses the network, then removes the cluster and network by ID without force. Nothing is removed by name alone, nothing is pruned and no image is removed.
- A private mode-0700 directory holds the mode-0600 kubeconfig and staging files and is removed at the end. The ambient kubeconfig, Kubernetes environment variables and Podman defaults are not used or written.
- The workload is the local `docker.io/library/alpine:3.25.0` image, copied into the node with `kind load image-archive` and referenced by its node-local image ID with `imagePullPolicy: Never`. Native runs pull nothing. Kueue is the only fetch: its manifest and the controller image it names.
- `bounds.py` samples host free space every 2 seconds. The run does not start below 17 GiB free and stops staging at 13 GiB free, 3.5 GiB of growth or 30 minutes, then tears down. A tripped bound wakes every wait at once and kills a running cluster tool call; teardown calls are never interrupted. Host free space is a whole-host measurement, not the trial's own disk use. `tests/test_v003_trial_bounds.py` covers this offline.
- Tool output stays out of evidence. `PASSISH_TRIAL_DEBUG=1` prints the last line of a failing tool's error to the console only.

## Running

Only with explicit authorization, from the repository root, against a loopback PostgreSQL server you created for this purpose:

```sh
PASSISH_TEST_ADMIN_URL=postgresql://ADMIN:PASSWORD@127.0.0.1:PORT/postgres \
  uv run --frozen python experiments/v003-jobs/trial.py --evidence /path/outside/repo.json
```

`--skip-kueue` leaves Kueue untested. [ADR 0027](../../docs/adr/0027-native-jobs.md) defers the Kueue comparison; no further live runs are planned for #49. Curate the evidence before committing it: keep scenario outcomes, versions and digests, never paths, credentials or raw tool output.
