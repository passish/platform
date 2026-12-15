# #50 cluster acceptance: mission execution on native Jobs and V007

Refs [#50](https://github.com/passish/platform/issues/50) and [#10](https://github.com/passish/platform/issues/10). Results, verdicts and limits are in [mission acceptance](../../docs/mission-acceptance.md). This directory is an isolated experiment. It is not part of the default build, CI or deployment. The coordinator approved one trial and no repeats, and it ran once before #77. After #77, a separately approved single confirmation run used the committed harness at `28048e3` on `e60ec1a`, with an external `kind` guard outside this directory.

## What it runs

`acceptance.py` drives the merged product ports against one newly created disposable cluster:

- **Mission execution on Jobs (V003)**: `KubernetesJobEngine` and `KubectlApi` behind `WorkflowDelivery` and `RuntimeRelay`. Missions, approval and the booking policy go through the REST API of the merged default application on a private PostgreSQL server (`scripts/accept_missions.py`). An explicit shop mission commits its order and pauses before reporting; a policy booking runs while it holds its claim; the order pod is then deleted by UID and `RecoveryService` reconciles through a fencing lookup inside the target pod. A negative control pauses a non-fencing booking Job between lookup and submit until its lease expires.
- **NetworkPolicy**: one ingress peer that requires both the jobs namespace and the run label. The same endpoint is probed before and with the policy from three pods: run-labelled in the jobs namespace, the same labels in a control namespace, and unlabelled in the jobs namespace.
- **V007**: `EnvironmentService` with `KubectlInventory` and the #49 `Targets` harness provisioner, extended so one write pauses past its deadline. It checks a healthy release, the orphan and its cleanup hold while the writer is out, orphan visibility after the hold lapses, and release only after the writer returns and a fresh inventory is empty.

`incluster.py` holds the in-cluster synthetic target and Job worker (standard library only). The target keeps its own records on an emptyDir volume; the records it commits are computed beforehand from the independent reference model. The worker looks up the stable operation key, submits at most once and reports a v1 result. It cannot record the platform's submission intent because no worker transport exists. The planner and closer are the labelled harness roles from `scripts/mission_acceptance/compose.py`.

## Safety bounds

- Ownership and teardown come from `../v003-jobs/ownership.py`: one owned network and kind node with a random identity, IDs recorded at creation, teardown by verified ID without force, no pruning and no image removal. If creation stops after the node started, the node is found by this run's kind label and teardown verifies it the same way.
- The local official `docker.io/library/python:3.15.3-slim-trixie` image is loaded with `kind load image-archive` and referenced by node image ID with `imagePullPolicy: Never`. Nothing is pulled, and no controller is installed.
- Host free space is sampled every 2 seconds and the Podman machine's `/var` every 15 seconds. The run refuses to start below 17 GiB free and stops at 13 GiB free, 3 GiB of host or guest growth or 30 minutes. Cluster creation and staging calls stop when a bound trips; teardown calls are never interrupted. SIGTERM also tears down.
- Shared container, network and image ID sets are read before and after; only counts and digests enter evidence.

## Running

Only with explicit authorization and a coordinated slot, from the repository root:

```sh
uv run --frozen python experiments/v050-cluster/acceptance.py \
  --postgres-bin "$PASSISH_POSTGRES_BIN" --evidence /path/outside/repo.json
```

Curate the evidence before committing it: keep outcomes, versions, counts and digests, never paths, credentials or raw tool output.
