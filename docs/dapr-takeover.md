# V002 Dapr scoped identity and takeover evidence

[Issue #10](https://github.com/passish/platform/issues/10) · [Baseline evidence](dapr-v002.md) · [Settlement evidence](dapr-settlement.md) · [Validation V002](validation.md#v002-durable-orchestration)

Prototype evidence recorded 2026-12-15. It extends the isolated prototype in
`experiments/v002-dapr/` and closes two gaps left open by the settlement work:

- the same logical mission ID used in more than one scope; and
- a worker that is lost while its target submission is in flight, with other workers
  still running.

It does not accept or select Dapr, it does not change the V002 validation state and it
does not claim production readiness. Baseline and settlement evidence are unchanged.
The new runs use new run IDs, a new image tag, and are stored under
`experiments/v002-dapr/evidence/takeover/`.

## Questions

1. Can one logical mission ID exist in `(org-alpha, shop)`, `(org-beta, shop)` and
   `(org-alpha, booking)` at once, with real scheduling, cancellation, lookup and
   termination reconciliation, and no cross-scope interference? Can every
   mission-only reference that is ambiguous fail closed?
2. When a worker is killed, or paused, *inside* a target submission that the target is
   holding, do the workers that are already running take over without a duplicate
   effect? Does this hold for both the fencing target (shop) and the non-fencing
   target (booking), and are late callbacks rejected?

## Identity model

| Identity | Value | Uniqueness |
|---|---|---|
| Logical mission ID | `<run>-<name>` (the business reference) | Not unique on its own |
| Business key | `(org, product, mission_id)` | `UNIQUE` in `operations`; primary key of `business_completions` |
| Engine instance ID | `<org>__<product>__<mission_id>` | `UNIQUE` in `operations`; the Dapr workflow instance ID |
| Operation key | `<product>:<org>:<mission_id>` | Primary key in `operations`; the key the target sees |

The baseline and settlement suites keep their original identities: the instance ID
equals the mission ID, and the operation key is `<product>:<mission_id>`. Chaos points
are now keyed by engine instance ID.

Commands that start from a mission ID resolve it through the ledger:

- `cancel` and `confirm-absent` require the full `(org, product)` scope. They signal
  the engine instance ID that the ledger returns.
- `recover` signals only blocked instances in its scope.
- `resolve` returns an instance only for exactly one match. Otherwise it is rejected
  with `ambiguous` or `not found` and the match count.

The reconciler queries engine status by the operation's instance ID.

## Deterministic held submission

The synthetic target supports a harness-controlled hold (the `holds` table) and
handles a held submission in this order:

1. It logs the submission.
2. It records the holder's worker identity and the time.
3. It waits until the harness releases the hold, before any fencing check or effect.

The harness waits for the hold, kills or pauses exactly that worker's pod while other
workers keep running, and waits for the takeover. Only then does it release the hold.
No new worker is started during the scenario. A submit whose outcome is unknown is now
logged under its generation; a superseded caller is recorded in `stale_rejections`.
This makes late callbacks visible even when they carry no outcome.

## Results

Three takeover runs on one macOS host (Podman 6, linux/arm64 VM), runtime 1.19.3 and
SDK 1.19.1. All three used the new image `localhost/v002dapr-app:takeover-be2089e-1106`
= `sha256:d4a6e9ed34748dc2f48dc6f01e0b4e9fef30e3132ec6320710741398fbebdd73`, also
recorded as `app_image_id` in each `summary.json`. Every run ended with
`cleanup.ok: true`, nothing remaining and no harness problems.

| Run | Scope | Result |
|---|---|---|
| `r12151106460b` | Smoke subset: `control-shop`, `repeated-mission-identity`, `held-submit-kill-shop`, `held-submit-pause-booking` | **3/4. Failure kept.** In `held-submit-pause-booking` the takeover while the holder was frozen was correct: w5 claimed generation 2, found nothing and blocked. But the thawed holder w4 later took a fresh lease (generation 3), found the effect and recorded the completion, and the check required the completion to come from another worker. Its stale generation-1 result was rejected as expected. The check was corrected to require that the first claim after the held generation comes from another live worker; completion by another worker is now required only when the holder was killed. Only the host harness changed, not the image. |
| `r121511106426` | Full takeover suite | **11/11 passed** |
| `r12151113c22e` | Full takeover suite, repeat | **11/11 passed** |

### Repeated logical mission ID (`r12151113c22e`)

One mission ID, three scopes, each with its own engine instance and operation key:

| Scope | Path | Target: submissions / effects / lookups | Business completion |
|---|---|---|---|
| `(org-alpha, shop)` | Worker SIGKILLed after target commit, before acknowledgement. A live worker looks the operation up and completes it (10.6 s on the database clock) | 1 / 1 / `found:1` | `committed` (workflow) |
| `(org-beta, shop)` | Gated. Cancelling with `org-gamma` is rejected; scoped cancel signals only `org-beta__shop__…` | 0 / 0 / — | `cancelled` (workflow) |
| `(org-alpha, booking)` | Worker SIGKILLed after commit, instance terminated. One reconciler pass for `(org-alpha, booking)` settles it by lookup (13.4 s) | 1 / 1 / `found:1` | `committed_engine_terminated` (reconciler) |

- `status` of the bare mission ID returns `NOT_FOUND`: the mission ID is not an engine
  instance.
- `resolve` by mission ID alone is rejected as ambiguous (3 matches), and so are
  mission + product (2) and mission + org (2). The full scope resolves to exactly one
  instance.
- Reconciler passes for `(org-alpha, shop)` and `(org-beta, shop)` made no decisions.
  The `(org-alpha, booking)` pass decided only its own operation. Every pass changed
  target submissions and effects by zero, and a repeat pass was a no-op.

### Worker lost inside a held submission

Three workers were running in each scenario. Only the holder's pod was killed or
paused, and no worker was started. Final run `r12151113c22e`:

| Scenario | Holder | Takeover claim (next generation) | Target submissions (worker, outcome) | Effects | Late callback | Completion |
|---|---|---|---|---|---|---|
| `held-submit-kill-shop` | w4 (SIGKILL) | w5: fenced lookup, nothing found, so a resubmit is authorized | held w4 → `fenced`; new w2 → `committed` | 1 | none (holder dead) | `committed`, by w5 |
| `held-submit-kill-booking` | w2 (SIGKILL) | w6: lookup finds nothing, not authoritative → **blocked**, no resubmit | held w2 → `committed` after release | 1 | none (holder dead) | `committed` after scoped `recover` lookup (`found:1`), by w6 |
| `held-submit-pause-shop` | w7 (paused) | w5: fenced lookup, nothing found → resubmit | held w7 → `fenced`; new w6 → `committed` | 1 | w7 `submit->intended` rejected by the ledger fence | `committed`, by w5 |
| `held-submit-pause-booking` | w6 (paused) | w8: lookup finds nothing, not authoritative → **blocked** | held w6 → `committed` after release | 1 | w6 `submit->committed` rejected by the ledger fence | `committed` after `recover`. The thawed w6 completed it under a fresh lease (generation 3) |

Run `r121511106426` showed the same outcomes with different worker assignments. In
each held scenario the submission waited 14 to 18 s in the target, which includes the
takeover time. Every scenario ended with one effect and one business completion in
its own org scope. The booking takeovers never resubmitted while the held submission
could still commit.

### Disconnected operation

The run used the same `--internal` network as before, and the egress probe's external
DNS and TCP attempts failed. The capture summaries list no IPv4 packets for the
filter `not net <internal subnet> and not net 127.0.0.0/8 and ip`. **This filter
cannot show outbound attempts.** `not net X` drops every packet with either endpoint
in the internal subnet, so a packet from a container to an external address is
excluded too. The empty result therefore does not prove that no outbound attempts
were made. The DNS name lists are a separate observation: they include
`example.com`, queried by the egress probe and failing as intended. The raw captures
were read while the containers ran and are not kept; the summaries in `capture.json`
are kept unchanged. The baseline and settlement captures used the same filter and
carry the same limitation.

## Limits

- One host, three short runs, synthetic targets. No sustained load.
- The hold sits in the target, between logging the submission and the fencing check.
  A loss at other points of the HTTP exchange (request partly sent, response lost
  after commit) is covered only by the earlier chaos points (`after_commit_before_ack`)
  and not by a network-level fault.
- Pausing a pod freezes both the app and its sidecar. A worker whose app is frozen
  while its sidecar stays healthy was not tested.
- Booking (non-fencing) can only be settled after the held submission resolves, or by
  an operator `confirm-absent`. A real non-fencing target needs a comparable way to
  reach a final answer.
- The identity format `<org>__<product>__<mission>` assumes that org and product IDs
  contain no `__`. A production design would derive engine IDs from opaque surrogate
  keys.
- The baseline [Not tested](dapr-v002.md#not-tested) list and the settlement limits
  still apply.
- Compatibility: the ledger schema now requires `operations.instance_id`, and the chaos
  tables are keyed by `instance_id`. App images built from earlier commits do not match
  this schema. `experiments/v002-build-linux/run_linux.py` loads the live harness and
  `sql/` and accepts a caller-supplied app image. The [Linux trial](dapr-linux.md)
  used `localhost/v002build-app:cc93d94`. Reproduce it from `c6d2f0cd44d268ea1cb15f3fbcce6818f99bfa1f`
  with the matching harness. A rebuild with the current schema is a new trial.

## Reproduce

```sh
cd experiments/v002-dapr
TAG="localhost/v002dapr-app:takeover-$(python3 -c 'import uuid; print(uuid.uuid4().hex)')"
podman build --pull=never -f images/app.Containerfile -t "$TAG" .
python3 harness/run.py run --suite takeover --app-image "$TAG"
uv run --frozen pytest  # PostgreSQL checks need local server binaries
```
