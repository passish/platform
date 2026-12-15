# Environment leases and Kubernetes Jobs (#49)

[Issue #49](https://github.com/passish/platform/issues/49) · [Issue #10](https://github.com/passish/platform/issues/10) · [BC11 leases](contexts/bc11.md#environment-leases-49) · [BC12 Jobs](contexts/bc12.md#kubernetes-jobs-49) · [Validation](validation.md) · [ADR 0027](adr/0027-native-jobs.md) · [Comparison protocol](adr/orchestration-comparison.md) · [Dependency policy](adr/0024-dependency-freedom.md)

Scope: P02, BC11 with BC12 and BC16, O092 and O093, V003 and V007. Implementation is in progress. This page records experimental evidence from one owned disposable cluster on one host. It is not product or release evidence, and nothing here is a production rollout. Integrated acceptance remains with [#50](https://github.com/passish/platform/issues/50); its cluster verdicts are in [mission acceptance](mission-acceptance.md).

## Decision

The owner approved native Kubernetes Jobs as the default execution mechanism. Application priorities, fairness, budgets and leases stay in Passish. The default installation has no Kueue dependency. [ADR 0027](adr/0027-native-jobs.md) records the decision. The Kueue admission comparison is deferred and does not block #49.

## What is implemented

- `EnvironmentService` acquires a fenced lease per environment, reserves a cleanup hold through #44 admission before the lease exists, publishes readiness only after an observed probe and withdraws it when the lease changes underneath. Renewal is bounded by the maximum lease, and an expired lease is never renewed.
- Provisioning and reset are recorded on the lease as a writer before the provisioner is called. A release or expiry that overtakes a writer keeps the lease an orphan, with its hold, until the writer returns and cleanup runs again, or until a writer fence gives positive evidence that the target rejects the writer and a fresh inventory is empty. Deadlines only schedule that check. No product fence exists yet, so a lost or ambiguous writer stays an actionable orphan.
- Cleanup is confirmed only by an independent inventory. Anything left over, an inventory failure included, becomes an orphan with an owner, a retry deadline and an attempt count. The sweep retries due orphans and expires overdue leases.
- `KubernetesJobEngine` implements the #45 `WorkflowEngine` port with one Job per instance and attempt, no retries (`backoffLimit: 0`), an active deadline from the attempt deadline and a restricted pod. A repeated start adopts only a Job carrying the same instance and run labels. A stop deletes only a Job whose container has not started, by UID precondition; a started Job is left to its deadline and reconciliation.
- `KubectlInventory` lists objects carrying the run and lease labels and fails closed on any other lease-labelled object, reported only as an opaque `unmanaged:<count>`.

Offline evidence: `tests/test_environment_domain.py`, `tests/test_environment_postgres.py` (real PostgreSQL, including two-service interleavings of release, expiry and provisioning, ambiguous and definite writer failures, and process loss with and without fence evidence) and `tests/test_kubernetes_jobs.py`, which drives the #45 relay and #46 recovery through a fake cluster for duplicate delivery, a lost create response, quota exhaustion with pending cancellation, pod loss after commit with restart, stale pods fenced to a retry and two-organization isolation.

## Live trials

Harness: `experiments/v003-jobs/` (`trial.py`, `ownership.py`, README). Recorded results: `experiments/v003-jobs/evidence/run-11132307.json` and `run-81e2ccc9.json`. Date 2026-12-15.

| Item | Version or identity |
|---|---|
| kind | v0.33.0 with the Podman provider |
| Node image | kindest/node:v1.37.0, API server v1.37.0 |
| kubectl | 1.37.4 |
| Podman | 6.1.4, one machine with 4 CPU and 9.3 GiB memory |
| Workload | docker.io/library/alpine:3.25.0, local store digest `sha256:ca854714…c306`, node image ID `sha256:1c3ba173e3fb1617630b113a9388a568220cb505b52e5b356d637105925ea999` |
| Kueue | v0.21.1 release manifest, sha256 `e09217311e42e5c1f4383ceb9216992fc670d7f15e14f0ac80755c35c5d6e51e`, matching the published asset digest |

Each run created its own labelled Podman network and kind cluster with a private kubeconfig, recorded the network and node IDs and, on teardown, verified the labels and the absence of other network users before deleting by name and ID. Both runs report cluster, network and private directory removed. No images were removed. Bounds: 17 GiB host free to start, stop at 13 GiB free or 3.5 GiB growth, 30 minutes.

The image is referenced by node-local image ID with pull policy `Never`. An archive loaded into the node gets a different manifest digest from the registry, so the registry digest could not be resolved by the container runtime (four failed runs, `ErrImageNeverPull`). The adapter accepts a digest reference or a content-addressed image ID for this reason.

### V003 native Jobs (run 11132307)

| Scenario | Observation |
|---|---|
| Healthy Job | Completed in 4.3 s, result read from the termination message |
| Duplicate start | 3 starts, 1 Job, 1 pod |
| Quota exhaustion and pending cancellation | With `requests.cpu` quota 150m the second Job stayed pending with 0 pods and 5 `exceeded quota` events; it was deleted by UID. The advisory stop left the running Job running |
| Pod loss | `BackoffLimitExceeded`, 0 replacement pods |
| Deadline | `DeadlineExceeded`, reported as failed |
| TTL | Finished Job removed after 5 s. Finding: the relay must observe the result before `ttlSecondsAfterFinished`; afterwards the engine reports no instance and reconciliation decides |
| Isolation | By namespace and run label. NetworkPolicy not exercised: default kind networking does not enforce it |
| Fresh adapter | Recreated adapter objects observe the same state. API server and node restart not exercised |

Pending wait under quota contention was not bounded by Kubernetes: the Job stays pending until quota frees or Passish cancels it. Admission and fairness therefore stay with #44.

### V007 provisioning (run 11132307)

Two unrelated synthetic targets, shop and booking, were each provisioned twice in a namespace per lease from immutable image, source and seed inputs. Each reached readiness in about 3.5 s, both provisions of a target produced identical fingerprints, and every lease ended released. Configuration, profile and simulation revisions are recorded as unknown, not guessed.

| Scenario | Observation |
|---|---|
| Reset | Tampered rows were restored to the seed; a reset with the seed removed ended `RESET_FAILED` and released |
| Readiness timeout | Released |
| Migration failure | Released |
| Cancellation during provisioning | Released |

The source input is a ConfigMap with a content digest. That shows isolated, immutable source inputs; it does not demonstrate a source build. Failed builds and the source-build mode remain untested.

### Kueue (deferred)

Negative evidence only. In run 11132307 the comparison used `kueue.x-k8s.io/v1beta1` while v0.21.1 serves only `v1beta2` for ResourceFlavor, ClusterQueue, LocalQueue and Workload, so creation failed. The harness was corrected to `v1beta2`. In run 81e2ccc9 the controller deployment did not become Available within the 300 s readiness timeout. The cause is undiagnosed. The guard then stopped the run. No workload admission was observed. Under the owner decision no further controller trials are run for #49.

## Resource bounds and the overshoot

The bounds were 17 GiB host free space to start, a stop at 13 GiB free or 3.5 GiB growth, and 30 minutes. Run 11132307 stopped at 3.51 GiB growth. Run 81e2ccc9 overshot to 4.94 GiB before it stopped: the guard sampled every 5 s, but its stop was only checked between steps, and the blocking 300 s controller wait and the fixed sleeps ran to completion first.

Host free space is a whole-host measurement. It includes any other disk activity during the run and the Podman machine's sparse disk, which does not return guest frees to the host. The growth figures are therefore a stopping bound, not the disk use of the trial. Inside the machine, `/var` use went from 39.75 GiB to 38.63 GiB across run 81e2ccc9, and host free space fell from about 94 GiB before the first run to about 85.5 GiB after the last. The shared machine disk was not trimmed and no further live staging is planned for #49.

The harness now stops promptly. `experiments/v003-jobs/bounds.py` sets an event when a bound trips; every wait and pause wakes on it, cluster tool calls are killed within about a second, and the controller wait polls instead of blocking. Teardown calls are never interrupted. `tests/test_v003_trial_bounds.py` covers this offline. The corrected harness has not been run live.

## Duplicate after lease expiry (#73)

The #50 cluster control `jobs_no_intent_duplicate_control` paused a booking Job before it submitted. After the lease expired, reconciliation accepted `no_intent` and retried, and the resumed Job made a second booking. The engine section above assumed that `AttemptExecutor` rechecks a started Job, which a Job image does not do. [#73](contexts/bc12.md#submission-paths-73) records the submission path of each dispatch, and the Jobs engine is external. Absence without a covering target fence now keeps such work blocked with its hold. That result was first offline evidence over the fake cluster. One [#50 confirmation run](mission-acceptance.md#73-confirmation-run-on-native-jobs) on `e60ec1a` then confirmed it live. The first reconciliation reported `blocked` with proof `none`. No new generation, Job, submission or effect appeared, and the work reservation stayed active until the writer resumed. The writer then reconciled as `present`, with one submission and one effect from generation 1 and that reservation released. The earlier failed control stays recorded.

## Limits and untested paths

- The live orphan scenario and the final cleanup-hold check are unverified live: the guard stopped run 11132307 first and run 81e2ccc9 stopped before reaching them. Both are covered offline only.
- API server and node restart, NetworkPolicy enforcement, multi-node clusters, source builds, external delivery and production are untested.
- Cleanup is confirmed per lease by label inventory. Objects that lose their labels are invisible to it; copied labels block release and are reported as unmanaged.
- Repeated live trials on one machine need disk accounting that separates the sparse machine disk from guest use.
