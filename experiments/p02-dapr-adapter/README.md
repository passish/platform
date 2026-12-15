# #45 Dapr Workflow adapter: isolated upstream run

This is experimental evidence only, not product or release evidence. It runs the optional
`passish_api.adapters.dapr_workflow` adapter and the product runtime use cases
(`WorkflowDelivery`, `RuntimeRelay`, `AttemptExecutor`) against official upstream
Dapr 1.19.3 binaries. The default build, ordinary tests and registration never import
this directory or the Dapr SDK: `tests/test_runtime_contract.py` checks that.

| Path | Purpose |
|---|---|
| `pyproject.toml`, `uv.lock` | Isolated, hash-locked environment: `dapr==1.19.1`, `psycopg[binary]==3.3.10` |
| `components/statestore.template.yaml` | Workflow state store (PostgreSQL v2). The run fills it outside the repository |
| `harness/run.py` | Orchestrator: preflight, run-scoped resources, scenarios, evidence, verified teardown |
| `harness/worker.py` | Worker process hosting the attempt workflow and activity |
| `harness/target.py` | Synthetic shop and booking target with independent `submissions` and `effects` records |
| `tests/` | Offline tests of scratch and resource ownership against a fake Podman |
| `evidence/` | Raw evidence from recorded runs, with secrets redacted |

## Artifacts

| Artifact | Version | Identity |
|---|---|---|
| `daprio/daprd` | 1.19.3 | image `329e84629911`, repo digest `sha256:c4a2ed5f…` (same as V002) |
| `daprio/placement` | 1.19.3 | image `814f11dc5c20`, repo digest `sha256:5fe1d241…` |
| `daprio/scheduler` | 1.19.3 | image `91edc79f3f57`, repo digest `sha256:4050d512…` |
| `dapr` Python SDK | 1.19.1 | wheel sha256 `2e788b63c05d7b06d5a3d74a66fcdba0ea28500160276900724d1325330d7fc4` |
| PostgreSQL | operator's private server | run-scoped roles and databases only |

The images are the ones V002 already verified and staged. The run uses `--pull=never`
and checks each image ID before it creates anything, so it never pulls or builds. The
SDK carries the same scoped `exclude-newer-package` exception as V002. The full image
IDs and every repo digest are in each evidence file.

## Commands

```sh
cd experiments/p02-dapr-adapter
P45_ADMIN_URL=postgresql://ADMIN:PASSWORD@127.0.0.1:PORT/postgres \
UV_PROJECT_ENVIRONMENT=<private>/venv \
  uv run --frozen python harness/run.py --scratch <private>/new-run-dir

# Offline harness tests (no Podman, no database), from the repository root:
uv run --frozen python -m pytest -p no:cacheprovider experiments/p02-dapr-adapter/tests
```

`--scratch` must name a path that does not exist yet. Its parent must already exist and
be private to you. The run refuses an existing path and exits with status 4 without
touching it. Otherwise it creates the directory with mode `0700` and writes every secret
(DSNs, the filled component file, fault markers) with mode `0600` and `O_EXCL` from
creation. It deletes only files it created. `worker.log` is kept for diagnostics, so
remove the directory yourself after reading it.

`P45_ADMIN_URL` must point to a private loopback PostgreSQL server that you own. The
harness creates three roles and three databases with a `p45` prefix and the run ID,
and migrates the Passish database through the repository's own frozen environment.

There is no pod. The placement container owns the network namespace and publishes the
ephemeral loopback ports. Scheduler and daprd join it with
`--network container:<placement-id>`, using the immutable ID. A dedicated holder would
need an image with a long-running no-op, and the distroless Dapr images have none, so
using one would mean a build. Every container carries the label
`p45dapr.run=<run-id>` and a `p45dapr-<run-id>-` name.

The preflight checks each name with `podman container exists`. It reads the exit status
and fails on anything other than "absent". A container ID is recorded only after the
`run` that returned it succeeds. A failed create leaves nothing to remove, and nothing is
ever removed by name.

Teardown handles one recorded ID at a time, joiners first (daprd, scheduler, then the
holder):

1. Inspect the ID. The name, label and network mode must match: a joiner must use
   `container:<holder-id>`, and the holder must not join anything.
2. Stop that container only, with `podman stop -t 5 <id>`.
3. Remove it without force, with `podman rm <id>`.

It never stops, kills or removes a pod, and never forces a removal. Podman refuses to
remove a container while another container still uses its namespace. So a foreign
container that joins the holder late leaves the holder in place, and cleanup fails
visibly.

The following are all reported as errors without stopping the remaining cleanup:

- a refusal
- a replaced or changed container
- a malformed or failed inspection
- an exception in any phase

The remaining cleanup drops the run's databases and roles, deletes the run's own files
and lists every container and pod labelled for the run, read-only. If that listing
fails, cleanup is reported as unverified and the run exits with status 3. The run also
stops if host free space falls by more than 512 MiB.

Exit status: 0 all scenarios passed; 1 harness error; 2 a scenario failed; 3 cleanup
failed or could not be verified; 4 the scratch path was refused.

## Scenarios and results (historical, harness revision 1)

Both recorded runs below were produced by harness revision 1, at commit `9da1b29`.
Evidence files without `harness_revision` come from that revision. Revision 1 reused a
caller-supplied scratch directory, unlinked fixed file names during teardown and tracked
the pod by name. Each run's teardown reported success, and podman and PostgreSQL were
checked by hand afterwards.

Neither later revision has been run against live Podman, and both are covered only by
the offline tests:

- Revision 2 (`harness_revision: 2`) added the private scratch directory and ID-based
  teardown, but still used a pod and `pod rm -f`.
- Revision 3 (`harness_revision: 3`) is the current design described above.

The scenario code is unchanged except for container ID handling. These historical
results do not show that revision 3 works.

Run `r121515328955` (2026-12-15) passed all seven scenarios, and its cleanup was
verified. Host free space changed from 18.238 to 18.234 GiB and VM free space did not
change.

| Scenario | What happened |
|---|---|
| `no_worker_fails_closed` | No worker was connected, so upstream returned `NOT_FOUND` and the start failed. The mapping stayed `intended`, no receipt was given and nothing was submitted |
| `dispatch_correlation_settlement` | Outbox → enqueue → claim → workflow start → activity → callback. Both tasks were `accepted` with one submission and one effect each |
| `redelivery_and_upstream_id_reuse` | Redelivery through the adapter returned the receipt and left upstream untouched. The negative control, scheduling the finished ID directly, did make upstream **rerun** the instance; the rerun found the effect and reported `attached`. Still one submission and one effect |
| `worker_crash_after_commit_and_restart` | The worker exited (137) after committing the order effect and before reporting. A replacement worker replayed and attached: one submission, one effect |
| `sidecar_restart_and_worker_crash_with_activity_in_flight` | An activity was held in flight, then daprd was restarted and the worker killed (-9). The new worker completed the instance; each task had one submission and one effect |
| `cancellation_before_submission` | Cancellation committed while the activity was in flight before its intent. The stop event was sent once, the activity reported `stop_requested`, the callback was `accepted`, and nothing was submitted |
| `fallback_only_for_new_missions` | With daprd stopped, a new mission ran on the in-process default. The pinned mission waited, stayed on Dapr and finished after daprd restarted. Each task had one effect |

Run `r121515282a23` is kept as a failed harness control. Its scenario 4 was vacuous: no
worker was connected, so no instance had started before the restart. Its cancellation
scenario failed because the instance never started (`stop_sent` false, mission still
`cancelling`). These results showed that upstream needs a connected worker before it
accepts a start, and that led to the in-flight hold and to `no_worker_fails_closed`.
That run also recorded `upstream_reran_finished_id: false` from a flawed history-count
check; its output detail did change to `attached`.

## Limits (untested here)

- One sidecar, one worker process and one host. No cluster, no multiple replicas, no
  network partitions (#49).
- Recovery from a crash between the intent and the submission stays `effect_unknown`
  and is handed to #46 reconciliation. This run does not exercise it upstream; the
  PostgreSQL tests do.
- Upstream reruns a finished instance ID when it is scheduled directly. The adapter never
  does this; repeated effects are prevented by the lookup and the durable intent, not by
  the engine. A target with neither a lookup nor fencing is protected only by the intent.
- In `cancellation_before_submission` the mission was still `cancelling` when the
  scenario finished. Mission settlement runs on later relay ticks; the PostgreSQL tests
  cover it.
- Measurements are from one run on a developer host. They are not performance claims.
- Harness revision 3 has been checked only against a fake Podman. The inspect template
  (`.HostConfig.NetworkMode`, labels) and Podman's refusal to remove a namespace holder
  in use follow Podman's documented behavior, but have not been observed live with
  this revision.
- If a foreign container joins the holder's namespace after the joiners are removed,
  the holder is stopped by its ID before the removal is refused. The foreign container
  is never stopped, killed or removed by the harness. It keeps running, but it loses the
  namespace's network when the holder stops. Whether Podman refuses to stop a holder
  that still has running dependents is untested. A stopped foreign member likewise
  keeps the stopped holder in place, so cleanup fails visibly and needs manual review.
