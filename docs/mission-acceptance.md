# Independent two-product mission acceptance

[Issue #50](https://github.com/passish/platform/issues/50) · [Issue #10](https://github.com/passish/platform/issues/10) · [Delivery](mission-delivery.md) · [RFC 0002](mission-orchestration.md) · [ADR 0024](adr/0024-dependency-freedom.md) · [ADR 0026](adr/0026-orchestration-runtime.md) · [ADR 0027](adr/0027-native-jobs.md) · [Mission API](mission-api.md) · [Mission UI](mission-ui.md) · [Local runtime](local-runtime.md) · [Environment leases and Jobs](environment-jobs.md) · [Validation](validation.md)

Scope: P02, BC06, BC11, BC12, BC16 and BC17, O081 / REQ-0081, O090 / REQ-0090, O092 and O093, D038, D047, D050 and D069, and V002, V003 and V007. This page records independent acceptance evidence for #50. Acceptance, validation and implementation are separate states. Nothing here changes a V-experiment decision, closes an issue or implies a deployment, release or publication. Maintainer acceptance remains separate, and the [#51](https://github.com/passish/platform/issues/51) production gates are not assessed here.

## Verdicts

Environment date: 2026-12-15. The four verdicts are reported separately, as #50 asks.

| Area | Verdict | Basis |
|---|---|---|
| Native execution | **Passed** on the combined merged revision, with UI focus gaps reported separately | 16 of 16 criteria on `1d1e228` with the shipped local runtime. Browser checks passed except keyboard focus after access loss ([#74](https://github.com/passish/platform/issues/74)). That gap passed in a recheck of #75, which merged as `2ed8fcf`. The Refresh session button dropped focus ([#78](https://github.com/passish/platform/issues/78)). The fix in #79 passed a browser recheck at `dffa216` and merged as `e60ec1a` with an identical web tree. The two failures from the earlier baseline are retained below. |
| V002 durable orchestration | **Untested** | No Dapr or other durable engine was used. All native runs use the in-process engine and journal, which is not V002 evidence. |
| V003 Kubernetes Jobs | **Passed for the exercised paths in one confirmation run; the earlier failure is retained** | The first trial, on `a8388e9`, passed 16 criteria, but its no-intent negative control reproduced a duplicate booking ([#73](https://github.com/passish/platform/issues/73)). That failure stays recorded. After the fix in [#77](https://github.com/passish/platform/pull/77), one approved [confirmation run](#73-confirmation-run-on-native-jobs) on `e60ec1a` passed all 17 criteria with no verdict problems. Its first reconciliation explicitly reported `blocked`. These are single runs on one node, so V003 validation is unchanged. Kueue is deferred, and no controllers were compared. |
| V007 environment provisioning | **Passed for the exercised paths** | Provisioning, readiness, release, the paused-writer orphan, orphan visibility after the hold lapsed and release after the writer returned were all exercised on the real cluster inventory. The provisioner is the #49 harness. No product WriterFence adapter exists, so a positive fence was not exercised. |

## Tested revisions

Four runs were made: two native, one cluster trial and one cluster confirmation. Their evidence is kept in separate files and is never merged.

| Run | Evidence | Tested source | Product tree |
|---|---|---|---|
| Native baseline | [mission-native-baseline.json](evidence/mission-native-baseline.json) | `1e8c4191650ec7484a6be5d476b21c246a10f027` | `apps/` equal to `a8388e9` (`8f41eb5`) |
| Cluster trial (one run) | [mission-cluster.json](evidence/mission-cluster.json) | `9dc0be7810efd99348b9a8d42918ac62c778dc6f` with the harness files listed by SHA-256 in `harness_sha256_at_trial` uncommitted | `apps/` equal to `a8388e9` (`8f41eb5`) |
| #73 confirmation run (one run) | [mission-cluster-73.json](evidence/mission-cluster-73.json) | committed harness `28048e3338b803e8c0ae2c5339672f7a92a412a2` on main `e60ec1a80b4938802915521801ad28ca7433fd9b` (backend `92cd79c` with #77) | `ac82cdd` |
| Combined local run | [mission-local-combined.json](evidence/mission-local-combined.json) | merged `1d1e2280a190854283b0f0c8dd2d976dce7f8052` (#71 and #72), branch head `16577b6` adding only the harness | `98b855e` |

The baseline and the cluster trial predate [#71](https://github.com/passish/platform/pull/71) (product-restricted readers) and [#72](https://github.com/passish/platform/pull/72) (the local runtime). Tool versions: Python 3.15.3, uv 0.13.15, Bun 1.4.5 and PostgreSQL 17.12 for the native runs; for the cluster, Podman 6.1.4, kind 0.33.0, `kindest/node:v1.37.0` and kubectl 1.37.4, with the official `docker.io/library/python:3.15.3-slim-trixie` image loaded by archive and referenced by image ID.

## How the evidence is judged

- **Independent targets.** Shop and booking targets keep their own records: submissions, effects, fences and environments. A separate read-only evaluator role reads them. Committed business records are computed in advance from the independent reference fixtures (`evaluation.reference`), never from platform state.
- **Status is not the verdict.** Workflow, engine and assignment states are recorded beside each observation, but every verdict on effects, duplicates and completions comes from target records and the evaluator.
- **Product ports.** Test composition uses the merged product ports and adapters: `PostgresRuntimeStore`, `WorkflowDelivery`, `RuntimeRelay`, `RecoveryService`, `KubernetesJobEngine` with `KubectlApi`, `EnvironmentService` with `KubectlInventory`, and the shipped `passish_api.local_runtime` and `passish_api.access` modules. An in-process engine is never used as cluster or Dapr evidence.
- **Labelled harness roles.** Some product roles have no transport yet, so the harness fills them and names each one: planner, closer, event source, operator memberships and, before #72, targets. They are listed in each evidence file.
- **Synthetic data only.** Identities are generated tokens kept in memory and in mode-0600 files inside a private run directory. No real target, credential, model provider or paid service was used.

## Native execution

### Combined merged run (`1d1e228`)

`scripts/accept_local_runtime.py` runs the shipped `seed`, `api` and `worker` processes against a private loopback PostgreSQL server. It uses separate migration, runtime, target, platform-reader and target-evaluator roles, and SCRAM authentication over loopback TCP. All 16 criteria passed, both in the first run and in the held run used for browser checks:

- **Explicit shop regression.** The preview admitted nothing and reported `environment_not_ready`. The explicit request waited for owner approval with no hold and no submission, and a replayed request returned the same mission. After approval the order committed at the target and the worker exited with code 75 before acknowledging it.
- **Policy booking while busy.** An enabled policy booking completed while the shop order was interrupted. After the 20 s claim lease, a restarted worker fenced the uncertain order, found it in the target records (proof `target_fenced`) and completed the mission.
- **Lost response.** A lost response left a second order uncertain. It was reconciled from target records without a restart.
- **Effects and completion.** Each task has exactly one committed effect under its full `mission_id:plan_revision:task_id` key, with no resubmission. Both armed faults were consumed exactly once. Each mission has one completion, released cleanup, no active hold and no environment left behind. The timeline records approval, interruption, reconciliation, completion and cleanup in order.
- **REST and MCP parity.** Both transports return identical mission and list bodies for the same state.
- **Scoped access ([#71](https://github.com/passish/platform/pull/71)).** A separate booking reader was set up with `passish_api.access restrict` and then `grant --product`.
  - With no grant, the session listed no products and every read returned not found.
  - With the booking grant, booking reads returned 200, booking changes 403, and shop reads 404 on REST and `not_found` on MCP. The organization budget was withheld.
  - After `revoke`, the next request saw no products.
  - The organization reader and the outsider behaved as before.

### Baseline (`1e8c419`, before #71 and #72)

`scripts/accept_missions.py` drives the merged default application over REST and MCP, with harness targets behind the product's `EffectTarget` and `RecoveryTarget` ports. Of its 30 criteria, 29 passed: preview, idempotent creation, refused approvals, commit before acknowledgement, a policy booking while busy, capacity held at the product budget, uncertainty after lease expiry, the fail-closed default (503 `recovery_target_unconfigured`), MCP reconciliation, duplicate delivery, budget release, evaluator negative controls, REST/MCP parity and cross-organization isolation. The retained failure is `product_restricted_operator`: a booking-only operator could see shop work because no product-restricted grant existed. #71 resolved it, and the combined run shows the fix.

### Browser checks against the real API

The checks were run in the Orca embedded browser, through the Svelte/Vite development proxy, against each run's real API. The SHA-256 hashes of the captures are in the evidence files; the images themselves are not committed.

| Check | Baseline `1e8c419` | Combined `1d1e228` |
|---|---|---|
| Creation followed by another action (preview, create, approve) | passed | passed |
| Late A-B-A list response discarded | passed | passed |
| Policy suspension and confirmed revocation | passed | passed |
| Owner membership loss with a detail open | **failed**: the detail stayed visible behind an outdated banner | passed: the manual refresh cleared the detail within 0.4 s, the product list was rechecked, the session refreshed and "Your access changed" was announced |
| Booking grant revoked with a detail open | not possible before #71 | passed: cleared on the next request, zero products offered |
| Keyboard operation and focus | passed | **failed**: Enter and Space work, but focus falls to `BODY` after both access-loss erasures ([#74](https://github.com/passish/platform/issues/74)) |

The combined access checks passed, but the UI only notices revocation on its next request. An open detail stays visible until a poll or a manual refresh.

### Focus recheck of #75 (`025ffe4`)

[PR #75](https://github.com/passish/platform/pull/75) changes only the web application. Its exact head `025ffe4d9b45330f19e33c8e5765af66388c111c` was served from a detached worktree, through the Vite proxy, against the merged `1d1e228` local runtime API started by the combined harness. The harness passed 16 of 16 criteria again. Evidence: [mission-ui-focus-75.json](evidence/mission-ui-focus-75.json). The baseline and combined results above are unchanged. #75 merged as `2ed8fcf`, and its tree is identical to the tested head.

| Check | Result on `025ffe4` |
|---|---|
| Ordinary mission close | passed: focus on the Missions heading, and the next Tab reaches the state filter |
| Owner membership removed, then manual mission refresh | passed: detail erased within 0.4 s, focus on the Organization selector described by the access notice, which is also announced. Shift+Tab reaches Refresh session. Tab leaves the page, because the selector is the last enabled control |
| Booking grant revoked, then manual mission refresh | passed: the same erasure, focus, description and announcement, with zero products offered |
| Mission refresh with no access change | passed: focus stays on the refresh button, and the next Tab reaches Close mission |
| Refresh session with no access change (see #79 below) | **failed**: focus falls to `BODY`, the selection is cleared, and the next Tab lands on the development session summary |
| Refresh session after a booking grant revocation | **failed**: stale data is erased, but focus falls to `BODY` and no access change is announced |

With the #75 fix, the #74 paths pass in a real browser. The Refresh session failures are outside #74 and are tracked as [#78](https://github.com/passish/platform/issues/78). Screen reader speech was not checked.

### Session refresh recheck of #79 (`dffa216`)

[PR #79](https://github.com/passish/platform/pull/79) fixes #78 in the web application only. Its head `dffa2165464634b85443e435bb501b0eb0de63fd` was served the same way, against the local runtime API on main `92cd79c` (with #77). The harness passed 16 of 16 criteria there first, with cleanup verified. An earlier head, `df3d1f4`, was replaced before any observation. #79 merged as `e60ec1a` on top of `92cd79c`, with a web tree identical to the tested head. Evidence: [mission-ui-session-79.json](evidence/mission-ui-session-79.json).

| Check | Result on `dffa216` |
|---|---|
| Refresh session, unchanged owner | passed: focus stays on the button, status "Session refreshed. No access was removed.", and the next Tab reaches the Organization selector described by that status |
| Refresh session after a booking grant revocation | passed: the same focus and next Tab, status "Removed: product access in 1 organization", and stale booking content erased |
| Refresh session after membership removal | passed: the same focus, status "Removed: membership of 1 organization", and no organization offered |
| Status without identifiers | passed: no UUID or principal identifier in any status text |
| #75 mission refresh after revocation | passed: unchanged from `025ffe4` |
| Refresh repeated three times while the session read is held | passed for both the revoked and the unchanged case. The hold was a page-side `fetch` delay of 2.5 s |

These results are observable live-region text and focus. Screen reader speech was not checked.

## V003: Kubernetes Jobs (one cluster trial)

The first trial of `experiments/v050-cluster/` ran once with the coordinator's approval, before #77, on one newly created and owned kind cluster. Native Jobs are the default ([ADR 0027](adr/0027-native-jobs.md)). No controller, Kueue or Dapr was installed. Results:

- **NetworkPolicy.** Before the policy, all three probes reached the target. With the policy applied, only the run-labelled pod in the jobs namespace was allowed. The same labels in another namespace and the jobs namespace without the label were denied. Kind's default CNI enforced the policy.
- **Commit before acknowledgement.** The explicit shop order Job committed at the in-cluster target while no result was recorded. Redelivery and a repeated engine start adopted the one Job.
- **Booking while busy.** The enabled booking policy completed on Jobs while the shop pod held its claim.
- **Pod loss.** Deleting the committed order's pod by UID failed its Job with no retry pod. The relay recorded an unknown effect and the hold stayed. Reconciliation fenced the operation inside the target pod, found the order and completed it once. The platform intent was not recorded (`no_intent` proof path), because no worker transport exists.
- **Effects and verdict.** Each business action appears exactly once and each mission completed once. The evaluator found the seeded r7 `incorrect-total` checkout defect from target records alone.
- **Failed: `jobs_no_intent_duplicate_control`.** A live booking Job was paused between lookup and submit until its 40 s lease expired. Recovery settled it as absent with proof `no_intent` and retried. When the Job resumed, the non-fencing target recorded a second booking at generations 1 and 2. This is a duplicate business effect. Without a recorded intent or a target fence, the product cannot tell an absent operation from one still in flight. Reported as [#73](https://github.com/passish/platform/issues/73), and fixed offline by #77 (`92cd79c`). This trial ran before that fix.

Bounds held throughout: 386 s, 0.13 GiB host growth and 1.56 GiB growth in the Podman machine's storage, against the agreed 17 GiB start floor, 13 GiB stop floor, 3 GiB growth cap and 30 minute limit. Teardown removed only the owned cluster, network and directory, each checked by recorded ID. Shared container, network and image counts and digests were equal before and after, and all images were kept.

## #73 confirmation run on native Jobs

With approval, one run of the committed harness at `28048e3` ran on main `e60ec1a`, with no repeats. It used the same isolation and bounds as the first trial: one owned Podman network and kind node, the local official image referenced by ID with no pulls, no controllers and a private PostgreSQL server. An external guard outside the harness, a `kind` shim first on `PATH`, recorded the network and node IDs at creation. It allowed the name-based `kind delete` only after confirming that the cluster label selected exactly that node, attached only to the recorded network ID. The guard verified and allowed the delete. Evidence: [mission-cluster-73.json](evidence/mission-cluster-73.json).

- **Verdict.** All 17 required criteria passed, with no error, verified cluster and platform cleanup, no tripped bound, no driver errors and unchanged shared inventories: 4 containers, 14 networks, 146 images and 0 kind clusters before and after. The run took 396 s, with 0.25 GiB host growth and 1.53 GiB guest growth.
- **No-intent control.** The booking writer paused before submit, with its pod running. Generation 1 had been claimed with a recorded lease end, and it was fenced as `lease_expired_after_send` before reconciliation. The writer's stored submission path was `external`.
  - The first reconciliation reported decision `blocked`, result `absent` and proof `none`. The run was approved on the condition that any other decision counts as a failure, and this was checked separately from the harness verdict.
  - For 20 s the mission stayed `blocked`, with generation `[1]`, one Job, no submission and no effect at the target. The assignment's own work reservation stayed active.
  - After the writer resumed, reconciliation reported `present` and `completed`. The target recorded one submission and one effect, from generation 1, and the same reservation was released.
- **Shop recovery.** After the committed order's pod was deleted by UID, recovery reported proof `target_fenced` on the external path and completed the order once.
- **NetworkPolicy and V007.** Both passed as in the first trial.

Limits: this is one run on one node, with synthetic targets and the #49 harness provisioner. API server and node restarts, multi-node behavior, a positive WriterFence and repeated runs remain untested.

## V007: environment provisioning

The trial used `EnvironmentService` with `KubectlInventory` and the #49 harness provisioner, extended so that one write pauses past its deadline.

- **Healthy path.** Both targets were provisioned to observed readiness. They were released only after a fresh inventory showed nothing left.
- **Writer paused past its deadline.** The lease stayed `orphaned` with an active cleanup hold. Neither release nor sweep released it.
- **After the funding hold lapsed.** The orphan stayed visible with owner `environment-operations`, its remaining resources and a retry time.
- **Release.** The lease was released only after the writer returned and a fresh inventory was empty. No active cleanup hold remained at the end.

A positive writer fence could not be exercised, because no product WriterFence adapter exists.

## Operator requirements found

- **A fencing target, or a lookup that eventually finds the effect, for any Jobs writer.** Since #77, external work without a covering fence stays blocked with its hold until a lookup finds the effect ([#73](https://github.com/passish/platform/issues/73)). No operator override exists, so a writer that never returns keeps the work blocked.
- **A WriterFence adapter for production provisioners.** Until one exists, an orphan is released only after the writer returns and a fresh inventory confirms nothing is left. Operators must watch orphans after funding holds lapse.
- **A recovery target configured explicitly.** The default application fails closed with 503 `recovery_target_unconfigured`. Reconciliation needs a target that supports lookup and fencing.
- **Membership changes made with `passish_api.access`** and the migration-role URL. Product-restricted readers are separate principals, never the policy owner. The organization-wide roles stay unchanged.
- **NetworkPolicy combining namespace and run label in one peer.** Separate peers would admit either one alone. The cluster CNI must enforce NetworkPolicy.
- **A running worker process within the claim lease.** The lease is fixed at claim and there is no heartbeat, so a writer that outlives its lease becomes uncertain.
- **Local images by digest with `imagePullPolicy: Never`** in disconnected clusters.

## Not tested or limited

- V002 and any Dapr path: no durable engine was used.
- A positive WriterFence and its release path: no adapter exists.
- Duplicate release-event delivery in the combined run. The product's own tests cover it, and the baseline covered duplicate activity, callback and dispatch delivery.
- The business verdict in the combined run. The shipped local targets record effects without a business payload, so the seeded r7 defect is not observable there. It was observed in the baseline and the cluster trial.
- Screen readers, layout and mobile rendering. Only keyboard operation and live-region text were checked.
- Proactive revocation in the UI: an open detail clears only on the next request.
- Focus and the access announcement on Refresh session ([#78](https://github.com/passish/platform/issues/78)): passed on #79 `dffa216` against the `92cd79c` API. The fix merged as `e60ec1a` with an identical web tree.
- Repeated cluster runs and any production, release or #51 gate.

## Harness verdicts and provenance

After the runs above, the harnesses were hardened offline. The committed evidence files are unchanged.

- **Fail-closed exit.** Each harness now exits nonzero on any of these: a failed criterion, a missing required criterion, an error, unverified cleanup, a tripped bound, cluster inventory drift or driver errors. The decision is in `scripts/mission_acceptance/verdict.py`, which is covered by offline tests. The native baseline harness still exits 1 by design, because its `product_restricted_operator` control uses an organization-wide operator. On `e60ec1a` it passed 29 of 30 criteria with that control failing. The local harness passed 16 of 16 on `92cd79c` with no problems.
- **Jobs no-intent control.** It now judges without waiting for completion. A retry of a live external writer fails. A safe result must stay blocked with no new generation, Job, submission or effect, and must keep the assignment's own work reservation active, before the writer resumes. After the writer returns, it must reconcile as `present`, release that reservation and leave one submission and one effect from generation 1. The control counts only with direct lease evidence (generation 1 claimed with a recorded lease end, reconciled after it, fenced as `lease_expired_after_send`) and an explicitly stored `external` submission path. The shop recovery check now requires proof `target_fenced`. These checks then ran in the single [#73 confirmation run](#73-confirmation-run-on-native-jobs).
- **Teardown.** Every cleanup phase runs even when an earlier one fails, and repeated signals during teardown are recorded instead of raised. A node found after an interrupted creation is adopted only on the network ID recorded at creation.
- **Provenance field.** In the three committed run files, `source.product_changes: true` meant that the product tree had **no** uncommitted changes; the name was inverted. New runs record `uncommitted_product_changes` with the plain meaning.
- **Database bootstrap.** The acceptance PostgreSQL admin role now gets a SCRAM verifier computed in process, instead of a password file.

## Reproduction

All runs need a PostgreSQL 17 server binary directory and write evidence outside the repository. Curate the evidence before committing it: keep outcomes, versions, counts and digests, and never paths, tokens or raw tool output.

```sh
# Combined local run on the merged runtime (add --hold --web for browser checks)
uv run --frozen python -m scripts.accept_local_runtime \
  --postgres-bin "$PASSISH_POSTGRES_BIN" --evidence /outside/repo/local.json

# Native baseline harness
uv run --frozen python -m scripts.accept_missions \
  --postgres-bin "$PASSISH_POSTGRES_BIN" --evidence /outside/repo/native.json
```

The cluster trial needs explicit authorization and a coordinated slot. Its command and safety bounds are in [`experiments/v050-cluster/README.md`](https://github.com/passish/platform/blob/main/experiments/v050-cluster/README.md).
