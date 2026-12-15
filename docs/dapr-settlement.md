# V002 Dapr settlement prototype evidence

[Issue #10](https://github.com/passish/platform/issues/10) · [Baseline evidence](dapr-v002.md) · [RFC 0002](mission-orchestration.md) · [Validation V002](validation.md#v002-durable-orchestration)

Prototype evidence recorded 2026-12-15. It extends the isolated prototype in
`experiments/v002-dapr/` with two application-level mechanisms that the baseline
found missing. It does not accept or select Dapr, it does not change the V002
validation state and it does not claim production readiness. The baseline runs and
their evidence are unchanged. The settlement runs are new, use their own run IDs and
are stored under `experiments/v002-dapr/evidence/settlement/`.

The [takeover follow-up](dapr-takeover.md) exercised repeated mission IDs through Dapr and interrupted workers during a target-side hold. The limits below apply to the original settlement runs.

## Question and scope

The baseline showed two gaps that the engine does not close by itself:

1. **Repeated business completion.** Rescheduling a completed instance ID runs the
   workflow again. The re-run made no new target submission, but it recorded a second
   completion.
2. **Unsettled forced termination.** `terminate` stops the workflow and leaves the
   business operation unsettled (`intended`, no completion).

This page asks whether application code outside the engine can close both gaps without
new target mutations and without trusting the engine's instance ID. It covers:

- durable business completion deduplication: a stable scoped identity, atomic
  uniqueness, observable duplicate attempts, and concurrent and restarted delivery;
- forced termination settlement by an independent reconciler: before submit, after
  commit before acknowledgement, unknown outcome, late callback and repeat
  reconciliation;
- pre-submit stale takeover with a paused old worker, for a target that fences and one
  that does not;
- scoped cancellation, several workers under load, submission budgets and policy
  revocation.

Out of scope: Passish application code, shared guidance and registers, Kubernetes,
production or external targets and real credentials. The synthetic targets, data and
credentials are local only.

## Mechanisms

### Business completion identity

`business_completions` has the primary key `(org, product, mission_id)`. That key is
the stable scoped identity: the same mission ID in another organization or product is
a different business completion. `Ledger.complete` runs in one transaction:

1. append to the baseline `completions` call log (kept, so the baseline finding stays
   visible);
2. `INSERT … ON CONFLICT DO NOTHING RETURNING` into `business_completions`. The
   primary key makes the first delivery win atomically, with no read-then-write race;
3. append to `completion_attempts` with `accepted` true or false.

A duplicate delivery returns the outcome that was recorded first, so callers converge
on one answer. The engine instance ID is not part of the identity.

### Fencing tokens and authoritative absence

The ledger's lease generation is the only token source. Every claim that may contact
the target (submit, lookup or settlement) advances the generation, and the workflow
sends it as `X-Fence` on submits and lookups.

The synthetic target supports fencing per product (`target_config`). The shop target
fences and the booking target does not:

- **Fencing target (shop).** A lookup registers its token before reading. A later
  submit carrying a lower token is refused before commit (`409`, outcome `fenced`).
  Absence reported by a fenced lookup is therefore authoritative: no older holder can
  still commit.
- **Non-fencing target (booking).** Absence cannot be authoritative, because a paused
  or slow earlier holder might still submit. Such a lookup moves the operation to
  `blocked` with the reason `absence not authoritative: target did not fence;
  confirm-absent required`. Only an operator's `confirm-absent`, which is scoped to
  `(org, product)`, recorded, and used once, turns the next absence into a retry or a
  settlement.

An inconclusive lookup (unavailable, timeout or malformed) still blocks, as in the
baseline.

### Independent reconciler

`python -m v002dapr.reconciler --org ORG --product PRODUCT --dapr-host HOST` runs as
its own container, separate from every worker. For one `(org, product)` scope it
handles operations that have no business completion yet:

- If the engine status is `RUNNING`, `PENDING`, `SUSPENDED` or `CONTINUED_AS_NEW`, it
  skips the operation: the workflow still owns it.
- Otherwise (`TERMINATED`, `FAILED`, `COMPLETED` or not found) it takes the operation
  over in one transaction (`settle_claim`). The steps are:
  - If a lease is still active, it skips the operation; it never preempts a live
    holder.
  - If the state is `intended`, it marks the operation `cancelled` with the reason
    `engine stopped before submit` and records the outcome
    `not_submitted_engine_<status>`.
  - If the state is `submitting` or `blocked`, it takes a lease at a new generation
    and does a fenced, read-only lookup. Found: it records `committed_engine_<status>`.
    Authoritative absence: it settles as `cancelled`, without resubmitting.
    Non-authoritative or inconclusive: it stays `blocked` and records no completion.
  - If the state is `committed`, `cancelled` or `failed`, it records the matching
    completion.
- Every decision is written to `reconciliations`. The reconciler never submits.
  Advancing the generation means a late callback from the old worker is rejected by
  the ledger fence (`stale_rejections`). On a fencing target, the old worker's late
  submit is also refused by the target.

The reconciler queries engine status through a worker sidecar's gRPC port. The harness
starts `daprd` with `--dapr-listen-addresses 0.0.0.0` so the reconciler container can
reach that port; the network stays `--internal`.

### Budgets and revocation

The same `claim` transaction that prepares a submit also reads the `(org, product)`
policy and locks the `(org, product)` budget row (lock order: operation row, then
budget row). It reserves one submission before the target call. If the scope's
policy is revoked, new submissions are refused (`policy revoked before submit`).
Lookup and settlement stay allowed, because they never mutate.

## Results

Three settlement runs, all on one macOS host with Podman 6 (linux/arm64 VM), runtime
1.19.3 and the Python SDK 1.19.1. Every run used the scoped harness and ended with
`cleanup.ok: true` and no harness problems. Evidence for each run is under
`experiments/v002-dapr/evidence/settlement/<run-id>/`: per-scenario JSON, `summary.json`,
`timeline.json`, `capture.json`, `resources.json` and sanitized logs.

| Run | Scope | Result |
|---|---|---|
| `r121510193a26` | Smoke subset: `control-shop`, `dedupe-concurrent`, `settle-pre-submit`, `settle-after-commit` | 4/4 passed |
| `r121510212441` | Full suite, first version | **24/25. Failure kept.** `negative-control-blind-retry` still ran against shop. On this branch shop fences, so the target refused both tokenless blind submits (2 submissions, 0 effects, outcomes `fenced`), and the duplicate-effect check failed. The control was then moved to booking, and the refusal became its own control. |
| `r12151031bf95` | Full suite, final version | **26/26 passed** |

Final-run observations (`r12151031bf95`). The target counts submissions, effects and
lookups in its own database, independently of the ledger. Recovery time is measured
on the database clock, from the first chaos point to the business completion.

| Scenario | What it shows | Target: submissions / effects | Business completion | Recovery |
|---|---|---|---|---|
| `negative-control-blind-retry` (booking) | Two blind submits without a lookup create two effects, so the measurement can see duplicates | 2 / 2 | none | — |
| `control-tokenless-retry-fenced-shop` | The fencing target refuses submits without a token | 2 (both `fenced`) / 0 | none | — |
| `control-shop`, `control-booking` | Normal path | 1 / 1 each | `committed` | — |
| `dedupe-reschedule` | The completed instance ID is rescheduled. The second completion call is logged as a duplicate (`accepted` false), and there is still one business completion | 1 / 1 | `committed` ×1, 2 attempts | — |
| `dedupe-restart` | The worker is SIGKILLed after the completion was recorded but before the activity returned. The fresh worker's redelivery is a visible duplicate | 1 / 1 | `committed` ×1, 2 attempts | 0.0 s¹ |
| `dedupe-concurrent` | 32 threads, each with its own connection, deliver the same completion behind a barrier: 1 accepted, 31 duplicates, all report the same outcome | — | 1 row, 32 attempts logged | — |
| `dedupe-scoped-identity` | The same mission ID in `(org-a, shop)`, `(org-b, shop)` and `(org-a, booking)` gives three separate completions. A repeat in one scope is a duplicate | — | 3 rows | — |
| `crash-before-submit-fencing` (shop) | Holder killed before submit. The fenced lookup is authoritative absence, and the fresh worker submits once | 1 / 1 | `committed` | 11.2 s |
| `crash-before-submit-nonfencing` (booking) | Holder killed before submit. Absence is not authoritative, so the mission blocks. A confirmation from the wrong org is rejected. After verifying the old pod is gone, `confirm-absent` allows one submit | 1 / 1 | `committed` | 14.2 s |
| `stale-presubmit-pause-fencing` (shop) | Holder paused before submit. A fresh worker takes over and commits. The thawed holder's submit is refused by the target (`fenced`), and its result is refused by the ledger | 2 (`committed`, `fenced`) / 1 | `committed` | 11.2 s |
| `stale-presubmit-pause-nonfencing` (booking) | Holder paused before submit. The fresh worker **blocks** and submits nothing. The thawed holder commits, its ledger write is rejected as stale, and scoped recovery finds the effect by lookup | 1 / 1 | `committed` | 33.5 s |
| `settle-pre-submit` | Terminated while waiting before submit. One reconciler pass settles it with no target contact | 0 / 0 | `not_submitted_engine_terminated` | — |
| `settle-after-commit` | Terminated after commit and before acknowledgement, then the holder is killed. Pass 1 skips because the lease is active. Pass 2 does a lookup, finds the effect and settles | 1 / 1 | `committed_engine_terminated` | 11.6 s |
| `settle-unknown-lookup` | Same, but the first lookup is unavailable. The operation stays `blocked` with no completion, and a later pass settles it | 1 / 1 | `committed_engine_terminated` | 15.0 s |
| `settle-unknown-nonauthoritative` (booking) | Terminated before submit, holder killed. The non-fenced absence blocks. After an operator `confirm-absent` (the event raise is not needed for a terminated instance) the next pass settles it without resubmitting. The confirmation is used once | 0 / 0 | `not_submitted_engine_terminated` | 17.2 s |
| `settle-late-callback-commit` (shop) | Terminated while the holder is slow after commit. The reconciler settles it. The late callback is rejected as stale and the outcome does not change | 1 / 1 | `committed_engine_terminated` | 11.4 s |
| `settle-late-callback-presubmit-fencing` (shop) | Terminated while the holder is slow before submit. The reconciler's fenced lookup settles it as not submitted. The late submit is refused by the target | 1 (`fenced`) / 0 | `not_submitted_engine_terminated` | 12.1 s |
| `settle-late-callback-presubmit-nonfencing` (booking) | Same against booking. The reconciler **blocks** and records no completion. The late submit lands once, and the next pass settles it as committed | 1 / 1 | `committed_engine_terminated` | 45.0 s² |
| `budget-concurrent` | 6 gated missions, budget 3, released together: 3 commit and 3 fail with `submission budget exhausted`; `submit_used` = 3 | 3 / 3 | 3 `committed`, 3 `failed` | — |
| `budget-retries` | Budget 2, the target rejects before commit: stops after 2 submissions (attempts 2 of 3), because of the budget | 2 / 0 | `failed` | — |
| `revocation` | Shop revoked for one org: its gated shop missions are cancelled with no submission. Booking in the same org commits. An in-flight shop mission with an unknown outcome is reconciled by lookup and not resubmitted | 0 / 0; booking 1 / 1; in-flight 1 / 1 | `cancelled` ×2, `committed` ×2 | — |
| `cancel-scope` | Cancelling `(org-a, shop)` signals exactly its two missions. `(org-a, booking)` and `(org-b, shop)` commit | 0 / 0 for the cancelled; 1 / 1 for the others | as expected | — |
| `multi-worker` | 3 workers, 24 missions (shop and booking), one worker SIGKILLed 2 s after scheduling. All 24 complete; completions came from all 3 workers | 24 / 24 | 24 `committed` | — |
| `reconciler-never-submits` | Across the run, no target submission carries a `reconciler:*` worker identity. Reconciler lookups did happen. Every repeat pass decided nothing and changed nothing | — | — | — |

¹ The completion was recorded before the chaos point, so recovery time is not
meaningful here.
² Includes the deliberate 40-second hold of the late holder.

Each `settle-*` scenario also runs a repeat pass after settlement. It returned no
decision for the mission and left the target counts, the ledger row and the business
completion unchanged. Every pass recorded its target submission and effect deltas;
all were zero.

### Resources (final run)

Sampled every 5 s from `podman stats` (112 samples, no sampling errors). Peak values:

| Component | Peak CPU | Peak memory |
|---|---|---|
| PostgreSQL (engine state and ledger) | 6.7 % | 68.8 MB |
| PostgreSQL (target) | 4.9 % | 49.6 MB |
| `daprd` sidecar | 78.3 % | 51.3 MB |
| Worker app | 67.0 % | 97.1 MB |
| Placement / scheduler | 1.0 % / 1.6 % | 20.8 MB / 72.8 MB |
| Reconciler container (one pass, Python start-up dominates) | 96.1 % | 47.0 MB |

At the end of the run, the `dapr` database was 8.8 MB, with 979 rows in the state
table and about 0.7 MB on disk. The ledger database was 8.9 MB and the target 8.3 MB.
These figures come from short runs on one host. They are not capacity estimates.

### Disconnected operation (final run)

The run used the same `--internal` network and captures as the baseline. The IPv4 filter excludes packets with internal source addresses and cannot count outbound attempts. The only external name queried was
`example.com`, by the egress probe, and it failed as intended. This shows that egress
was blocked. It does not prove that no telemetry was attempted.

## SDK version and image identity

All three settlement runs used `localhost/v002dapr-app:dev` with image ID
`sha256:d3a5791fddda9485d4538c0bd13d700bcce12e9c497323dc43fca56d40faaff3`. It was built
at 10:19:40Z, before the first run started, and was not rebuilt afterwards. The tag is
mutable, so the image ID is the identity. From now on the harness writes it to
`summary.json` as `app_image_id`.

The settlement branch locks `dapr==1.19.1`, the current stable SDK that matches
runtime 1.19.3. This is an exception to the seven-day `exclude-newer` cooldown. The
exception is scoped to this one verified experimental release:

- `exclude-newer-package = { dapr = "2026-12-14T21:47:35Z" }` is one second after
  the upload of its only file (2026-12-14T21:47:34Z);
- together with the exact pin and the locked hash (`2e788b63…7fc4`, matching PyPI),
  no other dapr release can enter, and every other package keeps the cooldown.

The exception rests on three things:

- the upstream change is a single backport (workflow client interceptors and history
  propagation) that the prototype does not use;
- it passed the full baseline suite in probe run `r121509598c0f`;
- every settlement run above used it.

It should be removed once 1.19.1 is outside the cooldown (from 2026-12-21).

The baseline runs and the cleanup reruns recorded SDK 1.19.0, and that evidence is
unchanged. See the SDK table in the experiment README.

## What this does and does not show

Observed:

- Business completion is exactly once per `(org, product, mission)`. This held under
  rescheduling, restart and 32-way concurrent delivery, and every duplicate attempt
  was logged.
- Forced termination is settled by an independent process. That process respects
  leases, never submits, records its decisions and is idempotent across repeat passes.
- A stale holder cannot commit against a fencing target. Against a non-fencing target
  the system blocks instead of guessing. Settling such a case needs either evidence
  (a later lookup that finds the effect) or a scoped, single-use operator
  confirmation.
- Budgets are reserved atomically with the submit claim. Revocation stops new
  mutations but not reconciliation.

Limits and open items:

- `dedupe-scoped-identity` inserts synthetic operations with distinct keys directly
  into the ledger. It verifies the completion constraint only. Normal scheduling
  uses the mission ID as the Dapr instance ID and the default operation key uses
  product and mission. Before adoption, exercise the same mission ID in two
  organizations through scheduling, lookup, cancellation and reconciliation.
  Verify that each organization sees only its own effects and history.
- `multi-worker` killed a worker under load, but in both full runs no submission was
  in flight on the killed worker: no lookups were needed and nothing blocked. A kill
  inside a submit, with several live workers, is covered only by the single-holder
  scenarios above.
- `confirm-absent` relies on the operator. The harness checks that the old pod no
  longer exists before confirming. A production equivalent would need verified holder
  liveness, such as infrastructure-level fencing, and an access-controlled audit trail.
- A non-fencing target leaves a window in which a paused holder can still commit. The
  prototype detects this and settles it later, but it cannot prevent it.
- One host, three runs and short durations. There was no sustained load, no fairness
  measurement, no long timers, no `continue_as_new`, no PostgreSQL failover, no mTLS
  and no Kubernetes. The baseline's [Not tested](dapr-v002.md#not-tested) list still
  applies, except for the budget, revocation and multi-worker items, which are partly
  covered here.
- The reconciler reads engine status through a worker sidecar. If no sidecar is
  reachable the pass fails and records nothing. This was not exercised.

## Reproduce

```sh
cd experiments/v002-dapr
python3 harness/run.py stage                       # online, once
python3 harness/run.py run --suite settlement      # offline; evidence/settlement/<run-id>/
python3 harness/run.py run --suite settlement --only settle-after-commit
uv run --frozen pytest                             # 29 unit tests
```
