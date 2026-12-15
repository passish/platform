# V002 Dapr Workflow prototype evidence

[Issue #10](https://github.com/passish/platform/issues/10) · [RFC 0002](mission-orchestration.md) · [Validation V002](validation.md#v002-durable-orchestration) · [Comparison protocol](adr/orchestration-comparison.md)

Prototype evidence recorded 2026-12-15. This page records what one isolated prototype
showed on one host. It does not accept or select Dapr. V002 is **in progress**. The production adoption gate remains closed. Adoption still needs
maintainer review, an engine decision record and the gaps under
[Not tested](#not-tested). Each criterion below is marked as observed, partly observed
or open.

The [settlement follow-up](dapr-settlement.md) tests application safeguards for repeated completion and forced termination. The results below describe the original baseline.

## Independent evidence review

[PR #27](https://github.com/passish/platform/pull/27) · [Dependency policy](adr/0024-dependency-freedom.md) · [Recorded inputs and results](https://github.com/passish/platform/tree/886ae80c5dd2843ae47591c6c0734e0cbc66b2ab/experiments/v002-dapr/evidence)

The review checked the five input hashes, reran the eight original policy unit tests
and inspected the saved checks and target records for all three full runs. This was
an independent review of recorded observations, without a separate rerun of the
full container matrix. The two effects in the blind-retry control demonstrate that
the target would expose a duplicate mutation.

**Disposition: revise before adoption.** The 54 passing scenario checks include
characterizations of unsafe outcomes. Reusing the completed instance produced
two ledger completion calls in each run, despite only one target effect. Enforce one
business completion per scoped logical operation and test redelivery after commit.
Operator termination left the intent unsettled. Require explicit reconciliation,
settlement and cleanup. Test a worker paused before submit with a second live
worker. If the target cannot fence a delayed write or prove absence, block replay.
These gates apply even if the workflow engine reports success.

## Question and scope

Does a self-hosted community Dapr Workflow runtime resume durable checkpoints after
abrupt worker loss without repeating a business effect? The test uses independent
synthetic shop and booking records, applies V002 interruption points and runs with no
network egress.

In scope: the code in `experiments/v002-dapr/`,
synthetic targets, local Podman containers and this page. Out of scope: Passish
application code, shared guidance, registers, workflows, Kubernetes, browsers, live
models, real credentials, production or external targets.

## Artifacts, versions and licenses

All versions were checked against their official registries on 2026-12-15, and
prereleases were excluded. The Python dependencies use a seven-day
`exclude-newer` cooldown. As a result the SDK is the 1.19.0 release, not 1.19.1, which
was published the day before.

| Artifact | Exact version and identity (linux/arm64) | License |
|---|---|---|
| Dapr runtime `daprd` | `daprio/daprd:1.19.3`, repo digest `sha256:c4a2ed5f4f81d7c7d62199a18dd8a74cb895b2e22e9e7bd84374da09d90bb5e2`, `daprd --version` = 1.19.3 | Apache-2.0 ([dapr/dapr](https://github.com/dapr/dapr/blob/v1.19.3/LICENSE)) |
| Dapr placement | `daprio/placement:1.19.3`, `sha256:5fe1d241cb555b35bac948937d800f63f4fded858a4b8cb4e72ed0909e619aa8` | Apache-2.0 |
| Dapr scheduler (embedded etcd) | `daprio/scheduler:1.19.3`, `sha256:4050d51209e58005624130834390193cc96d2712c752bd413e2b2fafb554aa7a` | Apache-2.0 (etcd: Apache-2.0) |
| Workflow engine in `daprd` | `github.com/dapr/durabletask-go v0.15.1`, `components-contrib v1.19.3` per the v1.19.3 `go.mod` | Apache-2.0 |
| Dapr Python SDK, including `dapr.ext.workflow` | `dapr==1.19.0` (in 1.19 the workflow extension is bundled with the package) | Apache-2.0 |
| PostgreSQL state store, ledger and target | `postgres:19.0-alpine3.25`, `sha256:5ff02674c0b20dbb699e58729e56619dec69c9f3f691f303b629c0326f552c89` | PostgreSQL License |
| Python base | `python:3.15.3-slim-trixie`, `sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d` | PSF-2.0 plus Debian package licenses |
| Capture helper | `alpine:3.25.0`, `sha256:69447917796609cfd4bc55d0e4989e311549510ca3c5ee4eb768e25dce5f78bc` + `tcpdump 4.99.7` | MIT (Alpine base), BSD-3-Clause (tcpdump) |
| Prototype adapter only | `psycopg[binary]==3.3.9` | LGPL-3.0-only (bundles libpq) |

For the original Linux CPython lock, grpcio, grpcio-status, googleapis-common-protos,
aiosignal, frozenlist, multidict, propcache and yarl report Apache terms. aiohttp
reports Apache-2.0 AND MIT. attrs and six report MIT. aiohappyeyeballs and
typing-extensions report PSF terms. idna and protobuf report BSD terms.
python-dateutil lists Apache and BSD alternatives. The psycopg packages report
LGPL-3.0-only. tzdata is conditional on Windows. The review used the original
lock and locally installed package metadata. Verify the distributed wheels and
bundled libraries separately before redistribution.

Locally built images are `localhost/v002dapr-app:dev` (image ID `f88b9effd949…`) and
`localhost/v002dapr-capture:dev` (`4bea7e7acbf0…`). Input hashes (SHA-256):

| File | SHA-256 |
|---|---|
| `uv.lock` | `107eecda733ca41e4df2cc630de6fa3e7971c574e3cb7991daf2c906cb80f625` |
| `images/requirements.lock` (hash-pinned install) | `d57806c08b82c0d56522de69255f5c475d2f2611acbf7424655ec7da22bcc668` |
| `components/statestore.yaml` | `4c356123b54be37acc0c67cffbc338985586758e900d9cae8e3aa9183c3c4955` |
| `sql/ledger.sql` | `ae7cc86aa5a66d919bd0ec48c4bb3a16d91a8c4cecbdad1fc0ccab7e2517246c` |
| `sql/target.sql` | `f5eb2b26be09c350fbd820411b1c2fc52ed2ab2330781d21ac3927d43560ea0c` |

Governance: the Dapr README at v1.19.3 describes Dapr as a graduated CNCF project.
Its [community repository](https://github.com/dapr/community) publishes the
steering and technical committee charter, maintainers and the release process. This
page does not independently assess maintainer diversity or commercial influence.

## Topology

```mermaid
flowchart LR
  subgraph net["Podman --internal network (no gateway)"]
    subgraph pod["worker pod wN (replaced on loss)"]
      app["Python worker\nWorkflowRuntime"] --- daprd["daprd 1.19.3\napp-id v002worker"]
    end
    daprd --> placement & scheduler
    daprd --> statedb[("PostgreSQL\nstate db 'dapr' (engine)\n+ db 'passish' (ledger)")]
    app --> statedb
    app --> target["target service"] --> targetdb[("PostgreSQL\nshop + booking records")]
  end
```

- Engine checkpoints use the Dapr `state.postgresql` v2 component with
  `actorStateStore: true` in database `dapr`. Business intent, attempts, leases,
  evidence and completions are in a separate `passish` ledger database, following
  RFC 0002's rule to keep business state outside engine checkpoints.
- The target runs as a separate service with a separate PostgreSQL server. It logs
  every submission in its own committed transaction before it applies any effect, so
  submissions are counted independently of effects. It has **no** uniqueness on the
  operation key, so a blind resubmission would leave a second visible effect. Target
  deduplication therefore cannot hide one.
- The workflow is `mission`. Its steps are `record_intent`, then
  `submit_or_reconcile` (looped), then `capture_evidence`, then `complete`. Mutating
  activities have no Dapr retry policy. The application owns business retries, so only
  one retry path exists.
- Recovery policy (`experiments/v002-dapr/src/v002dapr/decision.py`):
  - An unknown outcome (`submitting` or `blocked`) always requires a lookup before any
    resubmission.
  - A live lease means waiting. Each lease or lookup advances a fencing generation,
    and a stale generation's transition is rejected and recorded.
  - An inconclusive lookup blocks with a visible reason. Only an explicit target
    rejection before commit, or an authoritative empty lookup, permits a retry, and
    only within the original attempt budget.
- Cancellation records a scoped `cancel_requested` flag in the ledger, then raises a
  workflow event. A cancellation that arrives after commit completes as
  `committed_cancel_late`. The external effect is not undone.
- Scoped recovery raises `reconcile` only for blocked missions in the requested
  product. A cross-product mission ID resolves to nothing.

## Fault injection and observation

Interruptions are planned in a harness-owned `chaos` table. A worker that reaches a
planned point records it and holds. The host then runs `podman pod kill --signal KILL`
on the whole worker pod (application **and** `daprd` sidecar), removes it and starts a
fresh pod with a new name. The old worker never returns. The only exception is the
paused-worker case. Observations come from the target database (submissions, effects,
lookups) and the ledger (operation, attempts, evidence, completions, stale
rejections), and also from Dapr status. Neither engine status alone nor target status
alone decides a check.

## Results

Three full, independent runs on 2026-12-15 used the same harness. Each started from
fresh containers, databases and an empty scheduler volume (evidence
`r12150926edfd`, `r12150930da38`, `r121509330643` under
`experiments/v002-dapr/evidence/`). **All 18 scenarios passed all checks in all 3
runs (54/54).** The submissions/effects/completions column gives target submission
requests received, target effect rows and ledger completion calls for the operation,
and it was identical in every run. Each submission is counted by the target before
any effect is applied.

| Scenario (V002 point) | What it exercises | Submissions/effects/completions | Duration range |
|---|---|---|---|
| `control-shop`, `control-booking` | Healthy control, no lookup needed | 1/1/1 | 1.8–4.2 s |
| `crash-before-intent` | Pod SIGKILL before intent persisted; fresh worker | 1/1/1 | 5.3–12.9 s |
| `crash-after-intent` | Pod SIGKILL after intent, before submit; fresh worker | 1/1/1 | 4.8–12.5 s |
| `crash-before-submit` | Pod SIGKILL after attempt lease, before target call. The fresh worker waits for the lease, looks up (`found:0`), then submits once as attempt 2. | 1/1/1 | 13.0–16.6 s |
| `crash-after-commit-shop` / `-booking` | **Pod SIGKILL after target commit, before acknowledgement.** The fresh worker waits for the lease, looks up (`found:1`) and attaches the existing effect without resubmitting. | 1/1/1 | 12.5–17.5 s |
| `crash-during-evidence` | Pod SIGKILL between the evidence write start and the evidence record. Evidence resumes (2 write attempts, 1 record) without resubmitting. | 1/1/1 | 5.8–9.8 s |
| `duplicate-delivery` | The same instance ID is scheduled again while running and rejected (`ALREADY_EXISTS`). `go` is raised twice, plus a spurious `reconcile`. After completion the same ID is rescheduled and runs again, completing from the ledger. | 1/1/**2** (second completion is the re-run) | 8.7–12.1 s |
| `uncertain-scoped-recovery` | Both products: SIGKILL after commit plus an unavailable target lookup. Both missions block visibly. A shop recovery naming the booking mission signals nothing. Shop recovery signals only shop. Booking stays blocked; one more inconclusive recovery keeps it blocked with no submit; a final recovery completes it. | shop 1/1/1, booking 1/1/1 | 20.3–25.7 s |
| `retry-bounded-recovers` | The target rejects before commit twice; budget 3 | 3/1/1 | 3.9–6.0 s |
| `retry-bounded-exhausted` | The target rejects 5 times; budget 3. Outcome `failed` with reason `attempt budget exhausted`. | 3/0/1 | 5.9–7.2 s |
| `cancel-before-submit` | A cancel from the wrong product scope is rejected. Scoped cancel at the gate gives outcome `cancelled`. | 0/0/1 | 2.8–3.4 s |
| `cancel-after-commit` | Cancel while the worker holds after commit, then SIGKILL. Outcome `committed_cancel_late`; the effect is not undone. | 1/1/1 | 12.5–13.7 s |
| `engine-terminate` | `terminate_workflow` during the gate. Engine `TERMINATED`; ledger left `intended` with no completion (see notes). | 0/0/0 | 5.5–5.8 s |
| `runtime-restart` | During a durable event wait: worker pod killed, then scheduler, placement and the state PostgreSQL restarted. The wait survived and the mission completed. | 1/1/1 | 27.3–28.7 s |
| `stale-worker-pause` | Pod paused (SIGSTOP via `pod pause`) after commit. A fresh worker took over and completed while the old one was frozen. When thawed, the old activity's ledger transition was rejected by the fencing generation (1 stale rejection in each run). | 1/1/1 | 34.7–35.3 s |
| `egress-probe` | DNS and TCP egress from a worker | n/a | 0.2 s |

Durations include fixed polling and the 10-second lease. They are not
time-to-recovery measurements.

Controls recorded after the three runs (same images, harness with two additions):

- `negative-control-blind-retry` (run `r121509370055`): two naive submissions with
  the same operation key, made without lookup, produce 2 submissions and **2 effects**.
  This shows that the target and the measurement expose blind resubmission instead of
  hiding it.
- Interrupted cleanup (`evidence/cleanup-after-interrupt.log`, run `r121509397192`):
  SIGTERM was sent to the harness while 12 labelled containers were running, during a
  crash scenario. The harness exited with status 130. Afterwards 0 labelled pods,
  containers, volumes and networks remained. An earlier SIGINT attempt from a
  non-interactive shell was ignored by the process (inherited `SIG_IGN`). That led to
  explicit signal handlers being added, and the attempt's evidence was discarded.
- Unit tests for the recovery policy: 8 passed (`uv run --frozen pytest`).


## Cleanup regression and SDK comparison

The original teardown could delete resources from another run. In the revised
[experiment](https://github.com/passish/platform/tree/7a98db7249decbf8e3ee6c7641d3ba79393ecf81/experiments/v002-dapr)
both the label and name must match the run ID. Preflight refuses collisions.
Use `python3 harness/run.py inventory --run-id RUN_ID` before explicit recovery
with `python3 harness/run.py down --run-id RUN_ID`. Substitute the recorded ID.
A listing or teardown failure must be investigated even when scenario checks pass.

The first isolation run exposed a cleanup ordering failure. Its records remain
in the evidence directory. The corrected self-test preserved six unrelated fixtures
through normal exit and SIGTERM with no owned resources left. All 21 unit tests
passed on review, including 13 resource tests.

| Revised run | SDK | Recorded result |
|---|---|---|
| r121509559e2c | Locked 1.19.0 | 19 of 19 checks passed, cleanup confirmed |
| r121509598c0f | Separate hash-pinned 1.19.1 probe | 19 of 19 checks passed, cleanup confirmed |

Both include the blind-retry control. Both still record two completion calls after
instance reuse and an unsettled intent on termination. A passing characterization
test confirms the observation, not the desired business invariant. Keep these
runs separate from the original three and any subsequent settlement experiments.

## Disconnected operation

Staging is the only online step: `harness/run.py stage` pulls the pinned images and
builds the two local images. Every runtime container is created with `--pull=never` on
a network created with `podman network create --internal`. No step needs an account,
licence key, activation, payment, cloud service or remote call.

Two different things were measured, and they should not be confused:

1. **Egress was blocked.** In every run the internal network had `internal: true`.
   From a worker, `example.com` failed DNS resolution (`gaierror`), and TCP to
   `1.1.1.1:443` and `8.8.8.8:443` failed (`OSError`).
2. **No outbound attempts were observed.** `tcpdump -i any` ran in each worker pod's
   network namespace from pod creation and in the placement, scheduler and target
   namespaces. Across the 3 runs it recorded about 35,000 packets per run in 14
   namespaces per run, with no IPv4 packet to an address outside the internal subnet.
   IPv6 packets were counted but only sampled (5 per capture). Every sampled packet was
   link-local neighbour discovery, router solicitation or multicast listener report.
   IPv6 destinations were not checked exhaustively.
   The only external DNS name queried was `example.com`, and that query came from the
   egress probe itself. All other queries were for internal container names, including
   gRPC's `_grpc_config.<name>` lookups. This
   covers the capture windows only. It does not cover the PostgreSQL containers or
   the seconds before the control-plane captures started. Because egress was blocked
   by construction, a connection attempt that never got past name resolution would
   still appear as a DNS query, and none appeared. This is observation, not proof that
   no build can ever attempt telemetry. Dapr's own metrics endpoint was disabled with
   `--enable-metrics=false`.

## Dependency freedom criteria (issue #10 decision)

| Criterion | Status |
|---|---|
| OSI-approved license allowing commercial use, modification, redistribution and forks | Observed for the runtime, SDK, workflow engine and state component (Apache-2.0). Transitive image audit open. |
| Full essential workflow function without paid features | Observed for the exercised features: durable activities, timers, external events, terminate, purge and restart recovery. No paid or Conductor-style service was used. |
| Independent self-hosting and disconnected operation | Observed on one host with Podman and an internal network. Kubernetes and multi-node are untested. |
| No mandatory accounts, activation, remote telemetry or cloud services | No account or activation was needed. No outbound attempt was observed in the capture windows. Absence of telemetry in every configuration is not proven. |
| Foundation governance and transparent decision-making | Documented by the CNCF graduated status and the published charter. Not independently assessed. |

## Independent dependency review

**Disposition: hold adoption under [ADR 0024](adr/0024-dependency-freedom.md).**
This inventory covers the six upstream Linux arm64 inputs from the original run.
It excludes the two locally built images, their added packages, subsequent builds
and the host. A source project license does not classify every file in an image.

[Download the inventory](evidence/v002-image-inventory.json). It records input
digests, resolved manifests, component names, versions and license labels.
For each digest above, run [Syft 1.57.2](https://github.com/anchore/syft/releases/tag/v1.57.2)
with `syft scan registry:<repository>@<digest> --platform linux/arm64 -o syft-json`.
Count artifact records per image before deduplicating modules. Empty label lists
mean unknown. Do not treat raw scanner labels as verified SPDX expressions.

| Input | Records | No license label in image metadata |
|---|---:|---:|
| daprd | 451 | 444 |
| placement | 120 | 113 |
| scheduler | 145 | 138 |
| PostgreSQL | 58 | 5 |
| Python | 96 | 7 |
| Alpine | 16 | 0 |

Across 886 records, 698 missing labels were Go module occurrences. Deduplicating
by module path and version gave 466 lookups. [deps.dev GetVersion](https://docs.deps.dev/api/v3/)
returned license metadata for 459 on 2026-12-15. The inventory preserves the
other five empty responses and two unavailable results as empty arrays and null
respectively. These lookups supplement the inventory, without approving licenses.

| Remaining Go module | Follow-up evidence |
|---|---|
| aavaz-ai/pii-scrubber | **Unresolved.** The [referenced source revision](https://github.com/aavaz-ai/pii-scrubber/tree/3fa450ab6973) has no apparent license file or grant in the inspected README or Go headers. The [runtime module list](https://github.com/dapr/dapr/blob/v1.19.3/go.mod) and scanned daprd binary reference it. Require verifiable permission or a replacement build that demonstrably excludes it. |
| alibabacloud-go/endpoint-util and tea-xml | The [endpoint README](https://github.com/alibabacloud-go/endpoint-util/blob/v1.1.0/README.md) and [tea-xml README](https://github.com/alibabacloud-go/tea-xml/blob/v1.1.2/README.md) name Apache-2.0. Check packaged notices. |
| awslabs/kinesis-aggregation/go/v2 | [Repository license](https://github.com/awslabs/kinesis-aggregation/blob/953b66f67407/LICENSE.txt) identifies Apache-2.0. Confirm scope for the nested module. |
| dubbogo/triple | Apache headers appear in the v1.1.8 Go archive. Confirm full file coverage and notices. |
| twmb/pulsar-client-go | The [Go proxy archive](https://proxy.golang.org/github.com/twmb/pulsar-client-go/@v/v0.20.1-0.20260624144353-90eefc81f70a.zip) contains Apache-2.0 and NOTICE. Retain the fork identity. |
| tianon/gosu | [Upstream 1.20](https://github.com/tianon/gosu/blob/1.20/LICENSE) identifies Apache-2.0. Confirm correspondence to the PostgreSQL image binary reported as v1.20.0. |

[Upstream issue 4](https://github.com/aavaz-ai/pii-scrubber/issues/4) remains open
at review. The [Dapr 1.19.3 build configuration](https://github.com/dapr/dapr/blob/v1.19.3/Makefile)
offers allcomponents and stablecomponents. An offline source inspection of commit
`e2d5bfdff0ae1fc04be0ec72a96a195b6564dc70` using Go 1.27.5 for linux/arm64
found the same local import path with both tags. From the release source, run
`GOPROXY=off GOWORK=off GOOS=linux GOARCH=arm64 CGO_ENABLED=0 go list -e -mod=readonly -tags stablecomponents -deps -f '{{.ImportPath}} {{join .Imports " "}}' ./cmd/daprd`
and repeat with allcomponents. Follow cmd/daprd → cmd/daprd/app → pkg/runtime →
[pkg/api/universal](https://github.com/dapr/dapr/blob/v1.19.3/pkg/api/universal/conversation.go)
→ the unresolved module. This inspects local imports even when external packages
are unavailable. It is not a successful build. Switching component tags or avoiding
the conversation API alone cannot establish exclusion. Check the actual binary and
repeat workflow validation for any alternative build.

Nine other records lacked labels, including binary detections and a PostgreSQL
runtime dependency package. Resolve those, mixed package notices, derivative
images and exact distribution obligations before shipping. Repeat for any new digest.

The [charter](https://github.com/dapr/community/blob/7896633e869810320f231fd7fa6643cec481393c/steering-and-technical-committee-charter.md)
limits one company to two committee seats and describes elections and public minutes.
The [project-wide roster](https://github.com/dapr/community/blob/7896633e869810320f231fd7fa6643cec481393c/MAINTAINERS.md)
lists 23 non-emeritus entries, including 11 affiliated with Diagrid and six with
Microsoft. That is evidence of multiple affiliations and concentration. It does
not measure who controls releases of individual components.

## Experimental follow-up

[Build isolation](dapr-build.md) investigates removing the unresolved module. Keep that native smoke test distinct from the original Podman runs and require fresh evidence for any replacement binary.

## Not tested

These remain open and must not be read as passed:

- mTLS and Sentry: `daprd` ran with mTLS disabled (standalone, no Sentry). Running
  with mTLS on, plus certificate rotation, is untested.
- Placement and scheduler high availability. Permanent loss of the scheduler data
  volume. etcd backup and restore. Scheduler storage growth.
- Workflow versioning (`register_versioned_workflow`, `is_patched`), rolling upgrades
  with in-flight instances, and approval waits that span a version change.
- Kubernetes operator and sidecar injection (V003), multi-replica workers, and two
  live workers that both hold the same app ID under load.
- Policy revocation, budgets and concurrent reservations, fairness across products
  under sustained load, timers measured in days, long histories and `continue_as_new`.
- PostgreSQL state store failover and restore. A PostgreSQL restart **was** tested
  (runtime restart case).
- A target that cannot report authoritative absence. This prototype's target supports
  lookup by operation key, which is what makes reconciliation possible.
- A stale worker paused **before** submit and thawed after takeover. Fencing is
  enforced only in the ledger, and the synthetic target does not check the fencing
  generation. In that window a thawed worker could still submit a second effect. The
  tested paused case froze the worker **after** commit.
- Concurrent duplicate execution of the same activity by two live workers. It is
  guarded by the lease (unit-tested policy) but was not provoked end to end.
- Resource cost (CPU, memory, storage growth, database write volume) and
  time-to-recovery distributions. Per-scenario durations are recorded but have not
  been analysed.
- Browser sessions and evidence upload to an object store. Evidence capture here is
  a ledger write split by a crash.
- Operational burden compared with the other candidates. No runs were made with
  Temporal, Hatchet or DBOS.
- Container image vulnerability scanning. `pip-audit` found no known vulnerabilities
  in the locked Python requirements. The images themselves were not scanned.
- Other hosts and architectures: everything ran on one arm64 Podman 6.0 machine. The
  harness itself ran on the host's Python 3.13.

## Observed engine behaviour worth noting

- `schedule_new_workflow` with the ID of an **active** instance fails with
  `ALREADY_EXISTS`. With the ID of a **completed** instance it starts a new run. The
  engine instance ID is therefore not a business deduplication key. In the test the
  re-run completed from the ledger without a new target submission. It still
  recorded a second completion call, which the application must deduplicate by
  mission identity.
- `terminate_workflow` stops the instance immediately. Business state stays
  `intended` with no completion and no settlement. Cancellation should therefore use
  the business path (ledger flag + event) and keep engine termination for operators.
- After a pod is SIGKILLed, a fresh `daprd` with the same app ID resumed pending
  activities, typically within a few seconds. When the paused worker's sidecar
  thawed, it logged that it had cancelled its wait for the stale activity. The thawed
  activity's ledger write was then rejected by the fence.

## Reproduce

```sh
cd experiments/v002-dapr
python3 harness/run.py stage     # online once: pull pinned images, build local images
python3 harness/run.py run       # offline; writes evidence/<run-id>/
uv run --frozen pytest           # recovery-policy unit tests
```

Staging note: on the recording host, Alpine's musl resolver failed to resolve the
package CDN during `podman build`. The capture image was built with
`--add-host cdn.alpinelinux.org:<resolved address>`. This affected staging only.

## Cleanup

For manual recovery, follow the run-specific instructions in the [experiment README](https://github.com/passish/platform/blob/main/experiments/v002-dapr/README.md). Never clean up an unrelated run.

In the original baseline runs, every container, pod, volume and network carried the `v002dapr.run` label. The original harness
called `down` in a `finally` block on success, failure and interruption, and the
output reports any labelled resources that remain. The pulled and built images are
not labelled. They were removed manually after recording; see
[cleanup evidence](#cleanup-evidence). No global Podman, registry or host setting was
changed.

### Cleanup evidence

- Every original baseline run ended with `cleanup_remaining` empty for pods, containers,
  volumes and networks. That includes the interrupted run.
- Images: no container referenced them, and then the eight pulled or built images
  and one superseded local build were removed with `podman rmi` (26 untag/delete
  lines). A later `podman image exists` check found none of them. Rerunning requires
  `stage` again.
- The experiment virtual environment and `__pycache__` directories were removed.
  The temporary Bun 1.4.5 used for `make check` lived only in the session scratch
  directory. The host had Bun 1.3.5, and the global install was not changed.
