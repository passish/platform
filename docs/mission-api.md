# Mission API: REST and MCP (#47)

[Issue #47](https://github.com/passish/platform/issues/47) · [Issue #10](https://github.com/passish/platform/issues/10) · [RFC 0002](mission-orchestration.md#delivery-and-review) · [BC06](contexts/bc06.md#transports-47) · [Delivery](mission-delivery.md)

Scope: P02, BC06 with BC12, BC16 and BC18, O081 / REQ-0081, D038, D047, D050 and D069, V002. Implementation is in progress. Validation of O081 and V002 is unchanged, and integrated acceptance remains with [#50](https://github.com/passish/platform/issues/50). Nothing here is a production rollout.

REST routes and MCP tools call one `MissionTransport`. It validates the same flat arguments once and calls the shared `MissionApi` use cases (`application/mission_api.py`). For a given principal, input and request identity, both transports return the same body. REST adds the HTTP status, and MCP sets `isError` for the same failures. Registry routes and tools are unchanged. The mission tools are additive on the existing `/mcp` endpoint.

## Operations

All REST paths start with `/api/v1/organizations/{organization_id}/products/{product_id}`. MCP tools take the same names as arguments, including the path identifiers.

| MCP tool | REST | Role | Notes |
|---|---|---|---|
| `preview_mission` | `POST /mission-previews` | owner | Dry run in a read-only transaction. Nothing is admitted, reserved or dispatched, and no target is contacted |
| `create_mission` | `POST /missions` | owner | Explicit admission. Repeating the key and input replays the result; changed input conflicts |
| `get_mission` | `GET /missions/{mission_id}` | reader | Snapshot, plan task list, assignments, holds, mission budget and recovery rounds |
| `list_missions` | `GET /missions?state=…&limit=…&cursor=…` | reader | Creation order, keyset paging, optional state filter |
| `list_mission_queue` | `GET /mission-queue` | reader | Eligible, claimed and uncertain work of the product |
| `list_mission_history` | `GET /missions/{mission_id}/history?after_revision=…` | reader | Versioned mission events (the revisioned timeline) |
| `list_mission_activity` | `GET /missions/{mission_id}/activity?after=…` | reader | Admission, claim, delivery, recovery and stop log |
| `pause_mission` | `POST /missions/{mission_id}/pause` | owner | Running to paused |
| `resume_mission` | `POST /missions/{mission_id}/resume` | owner | Back through admission |
| `cancel_mission` | `POST /missions/{mission_id}/cancel` | owner | Recorded as `operator_request` with the caller's detail |
| `approve_mission` | `POST /missions/{mission_id}/approve` | owner | Bound to the caller, mission and plan revision |
| `deny_mission` | `POST /missions/{mission_id}/deny` | owner | Denial enters cancellation |
| `reconcile_mission` | `POST /missions/{mission_id}/reconcile` | owner | Recovery rounds from target evidence only |
| `list_policies`, `get_policy` | `GET /policies`, `GET /policies/{policy_id}` | reader | Policy terms, grant revision, control version and status |
| `put_policy` | `PUT /policies/{policy_id}` | owner | Creates a disabled policy or revises it |
| `set_policy_status` | `POST /policies/{policy_id}/status` | owner | `enabled`, `suspended` (pause) or `revoked` |
| `get_product_status` | `GET /operations` | reader | Organization and product budget, workers, environment readiness |

Membership is resolved before any mission, request, replay or view lookup. A caller with no membership gets `not_found` for every operation, and a reader gets `forbidden` for changes. A [product-restricted reader](#product-restricted-readers-69) gets `not_found` for every product outside its grants, including changes, and `forbidden` for changes on a granted product. The owner role stands in for BC18 approval authority, as in [#44](contexts/bc18.md#authority-stand-in-44). No separate approver role exists yet.

Worker and runtime operations have no transport here. These include claims, heartbeats, completion callbacks, plan submission, start, interruption, evaluation, cleanup records and inbox events. Public worker callbacks wait for an established worker identity.

## Identity, revisions and replay

Every change carries a `request_key` of 1 to 200 characters. Mission commands carry the `expected_revision` the caller last saw; policy changes carry the `expected_version` instead (below). A key is scoped to organization, product, principal and command. The same key with the same input returns the recorded body, including after later changes. A changed input returns `request_conflict`. The `X-Request-ID` header (`[A-Za-z0-9._-]{1,120}`, otherwise generated) is echoed on REST responses and in every error body on both transports.

A replay is checked only after current membership. Once a membership is removed, a recorded key returns `not_found`. A demotion to reader returns `forbidden`.

A policy has two counters. `revision` is the grant revision: it advances only when the terms change, and admitted work stays bound to the revision that admitted it. `version` is the control version: every owner write, of terms or of status, advances it by exactly one, while scheduling bookkeeping keeps it. `put_policy` and `set_policy_status` require `expected_version` (omitted only to create a policy) and compare-and-swap on it under the policy's lock, so a write prepared against an earlier version is `stale_revision` even after the policy has returned to the same status or terms. A delayed duplicate `enabled` after a later `suspended` therefore cannot resume stewardship, and a delayed `revoked` cannot override a later decision. A database trigger refuses any update that changes status, terms, revision or owner without advancing the version, or that skips a version.

Policy request keys are stored in `principal_requests` with the input fingerprint and the response, in the same transaction as the write; rejections store nothing. Order of checks: current ownership, then the request key (replay or `request_conflict`), then the version. A replay returns the recorded policy body and writes no event. Setting the status the policy already has, at the current version, is recorded as a no-op: no new version, log entry or fencing.

## Reconciliation

`reconcile_mission` takes only the scope, `mission_id`, `request_key` and `expected_revision`. A caller cannot assert `result`, `fenced_through`, `proof` or a decision; these are rejected as `unknown_field`. The use case runs as follows:

1. In one transaction, under the request key's lock, it authorizes the owner and replays a recorded outcome. A key reserved for a different input returns `request_conflict`.
2. A new key must match the mission revision and have uncertain work. Without a configured recovery target it returns `unavailable` with reason `recovery_target_unconfigured`. A rejection reserves, records and contacts nothing. The default composition configures no target.
3. The transaction then reserves the key with its input fingerprint in `principal_requests` and commits, before any round. From this point a different input under the same key conflicts before it can affect any mission.
4. With no open transaction or lock, it runs one [`RecoveryService`](contexts/bc12.md#reconciliation-46) round per assignment that is uncertain at the time of the call. Each round asks the target and settles from that evidence under the #46 rules.
5. A final transaction rechecks membership, replays an outcome another call recorded first, or records the mission as it now stands. Rounds are attributed to the reconciler, so the response's `event_id` is `null`.

A same-key duplicate that finds the key reserved but not yet recorded skips the revision check, since the first call may already have settled the mission. It runs rounds only for work that is still uncertain, then records or replays, so concurrent duplicates on either transport converge on the first recorded outcome. If a call is interrupted after settlement and before recording, a retry with the same key and input finds nothing uncertain, runs no round and records the settled mission. Each call is bounded to one round per uncertain assignment.

A mission with no uncertain assignment returns `rejected` (`illegal_transition`). If it still has an unknown effect, the reason is `unresolved_effect`: in-flight or untracked effects settle through their source. The #46 guards still refuse finishing a cancellation, replanning and a caller-asserted `reconcile` command while an effect is unsettled.

## Policy pause and mission cancellation

`set_policy_status` with `suspended` pauses a policy. New occurrences are not admitted, and existing missions keep their state and revision. Revocation is final, and it cancels missions that no remaining origin authorizes. Cancelling a mission is the separate `cancel_mission` command and leaves the policy unchanged.

## Product-restricted readers (#69)

[ADR 0028](adr/0028-product-access.md) adds the `product_reader` membership role for [#69](https://github.com/passish/platform/issues/69). Such a reader holds positive read grants for listed products of its organization, possibly none. It reads only those products on every registry and mission operation, and it never writes. Owners and organization readers keep their organization-wide scope.

| Caller | Granted product | Sibling product in the same organization |
|---|---|---|
| Organization `reader` | reads; changes `forbidden` | reads; changes `forbidden` |
| `product_reader` | reads; changes `forbidden` | `not_found` for reads, pages, cursors, replays and changes |
| `product_reader` with no grant | `not_found` | `not_found` |

- The check follows membership and comes before any product, mission, request key, cursor or view lookup. A cursor or request key from a granted product cannot reach a sibling.
- `get_product_status` withholds the organization budget, which aggregates sibling holds and usage: `budget.organization` is `null` and `unavailable` adds `organization_budget_restricted`. The application view intersects each worker's products with the grants. Worker product lists are not on the wire.
- The session grant reads `{"organization_id": …, "capabilities": ["registry:read"], "access": "products", "product_ids": [<granted ids>]}`. Owners and organization readers get `"access": "organization", "product_ids": null`.
- Revoking the last grant leaves the role, so the next request is `not_found` and the session shows `product_ids: []`. A principal demoted from owner gets `not_found` on a recorded key for a product outside its grants, and `forbidden` on a granted one.

Seed grants locally with the migration or owner role; no public endpoint changes them:

```sh
PASSISH_DATABASE_URL=<migration-role URL> uv run --frozen python -m passish_api.access restrict \
  --organization 00000000-0000-4000-8000-000000000001 --principal booking-reader
PASSISH_DATABASE_URL=<migration-role URL> uv run --frozen python -m passish_api.access grant \
  --organization 00000000-0000-4000-8000-000000000001 --principal booking-reader \
  --product 00000000-0000-4000-8000-000000000102
```

`revoke` and `show` take the same arguments, and `remove` deletes a product reader's grants and membership. Every command is idempotent and prints `{"organization_id", "principal_id", "role", "product_ids"}`. The tool refuses to convert an owner or organization reader, and to grant a product of another organization.

`tests/test_product_access_postgres.py` runs the real application on disposable loopback PostgreSQL with synthetic shop and booking products. It calls every registry and mission operation on both transports with one request identity. It covers zero grants, a booking grant, paging and a booking cursor sent to the shop, all changes, the withheld aggregates, revocation of the last grant, removal of the membership, a demoted owner's replay, unchanged owner and reader semantics, operator tool refusals, the schema constraints, the runtime role's lack of write access, and an upgrade from `0007` with existing memberships plus the downgrade guard. Six deliberate source mutations were each detected: always-true product reads, an unfiltered product listing, the mission or registry product check removed, the organization budget shown, and a product reader allowed to write.

## Errors

```json
{
  "error": {
    "code": "request_conflict",
    "message": "Request key reused with different input",
    "details": {"reason": "request_conflict", "detail": "request key reused"},
    "request_id": "rid-0001"
  }
}
```

| `code` | HTTP | `details` |
|---|---|---|
| `unauthenticated` | 401 | `{}`; REST adds `WWW-Authenticate: Bearer` |
| `forbidden` | 403 | `{}` |
| `not_found` | 404 | `{}`, also for resources outside the caller's scope |
| `invalid_input` | 422 | `fields`: `path` (JSON pointer into the arguments), `reason` (`required`, `invalid_format`, `out_of_range`, `unknown_field`) and optional `detail` |
| `stale_revision` | 409 | `reason` and `detail` |
| `request_conflict` | 409 | `reason` and `detail` |
| `rejected` | 409 | `reason` is a mission, admission or assignment rejection code, such as `illegal_transition`, `unresolved_effect`, `approval_expired`, `budget_unconfigured` or `policy_state` |
| `unavailable` | 503 | `retryable`, and `reason` when a capability is not configured |

```json
{"error": {"code": "invalid_input", "message": "Input validation failed",
  "details": {"fields": [{"path": "/work/objective", "reason": "invalid_format",
    "detail": "must be a string"}]}, "request_id": "rid-0002"}}
```

## Wire examples

All identifiers and values are synthetic. Work documents use the [#44 admission contract](contexts/bc16.md#admission-scheduling-and-budgets-44).

Preview (`POST …/mission-previews`, or the `preview_mission` tool with the path identifiers added):

```json
{"request_key": "checkout-r7", "fresh": false,
 "work": {"objective": "Checkout regression on synthetic release r7", "target_revision": "r7",
  "environment_id": "00000000-0000-4000-8000-0000000000e1", "execution_profile": "browser-default",
  "evidence": ["order_record"], "actions": ["submit_order"], "capabilities": ["browser"],
  "kind": "regression", "priority": "standard",
  "estimate": {"worker_slots": 1, "browser_slots": 1},
  "mission_budget": {"worker_slots": 3, "browser_slots": 3},
  "limits": {"max_plan_revisions": 3, "max_tasks_per_plan": 4, "max_total_tasks": 9,
   "max_depth": 3, "max_attempts_per_task": 3, "max_recoveries": 2,
   "max_approval_renewals": 1, "max_elapsed_us": 3600000000}}}
```

```json
{"schema_version": 1, "outcome": "created", "reason": null,
 "work_fingerprint": "1d64…a5ea", "coalesce_with": null,
 "estimate": {"browser_slots": 1, "worker_slots": 1}, "blocked": []}
```

`blocked` explains prerequisites a claim would need, such as `environment_not_ready`, `target_revision_mismatch`, `budget:<level>:<kinds>` or `no_capable_worker`. `create_mission` takes the same body and returns `201` with `{"schema_version": 1, "outcome", "reason", "work_fingerprint", "mission": <snapshot>, "event_id"}`. The snapshot is the [v1 mission document](contexts/bc06.md#persistence-and-v1-contracts-43).

Approve, cancel and reconcile:

```json
{"request_key": "approve-1", "expected_revision": 3, "plan_revision": 1,
 "permitted_actions": ["submit_order"], "expires_at": "2026-12-15T09:30:00Z"}
```

```json
{"request_key": "stop-1", "expected_revision": 5, "detail": "operator stop"}
```

```json
{"request_key": "settle-1", "expected_revision": 8}
```

Each returns `{"schema_version": 1, "mission": <snapshot>, "event_id": "<uuid or null>"}`.

Policy controls (`PUT /policies/release-check`, then `POST /policies/release-check/status`):

```json
{"request_key": "revise-2", "expected_version": 3, "terms": "<policy terms>"}
```

```json
{"request_key": "pause-1", "expected_version": 4, "status": "suspended"}
```

Each returns the policy, for example `{"schema_version": 1, "policy_id": "release-check", "owner_id": "owner-1", "revision": 2, "version": 5, "status": "suspended", "terms": {…}, "next_evaluation_at": null, "last_admitted_at": null}`. Omit `expected_version` only to create.

`get_mission` adds derived views to the snapshot:

```json
{"schema_version": 1, "mission": "<snapshot>",
 "admission": {"work": "<work>", "work_fingerprint": "1d64…a5ea", "policy_id": null,
  "policy_revision": null, "admitted_at": "2026-12-15T09:00:00Z"},
 "tasks": [
  {"task_id": "seed", "max_attempts": 1, "actions": [], "after": [],
   "assignment_id": "…", "status": "completed", "delivery": "none", "generation": 1, "attempts": 1},
  {"task_id": "order", "max_attempts": 2, "actions": ["submit_order"], "after": ["seed"],
   "assignment_id": "…", "status": "completed", "delivery": "none", "generation": 1, "attempts": 1}],
 "assignments": ["<v1 assignment documents>"],
 "holds": [],
 "budget": {"capacity": {"browser_slots": 3, "worker_slots": 3}, "cleanup_reserve": {},
  "reserved": {}, "consumed": {}, "overrun": {}},
 "recovery": {"unknown_effect": false, "rounds": [
  {"round_id": "…", "assignment_id": "…", "generation": 1, "operation_key": "…:1:order",
   "reconciler": "reconciler", "started_at": "2026-12-15T09:00:00Z",
   "finished_at": "2026-12-15T09:00:00Z", "result": "present", "fenced_through": 1,
   "proof": "target_fenced", "decision": "completed", "detail": "lookup"}]}}
```

`get_product_status`:

```json
{"schema_version": 1,
 "budget": {"organization": {"capacity": {"worker_slots": 6}, "cleanup_reserve": {"worker_slots": 1},
   "reserved": {}, "consumed": {}, "overrun": {}}, "product": null},
 "workers": [{"worker_id": "w-shop", "capabilities": ["browser"], "enabled": true, "liveness": null}],
 "environments": [{"environment_id": "…", "target_revision": "r7", "fingerprint": "fp-1",
   "ready": true, "valid_until": "2026-12-16T09:00:00Z"}],
 "unavailable": ["worker_liveness_untracked"]}
```

A `null` budget level is unconfigured, and admission refuses work against it, unless `unavailable` contains `organization_budget_restricted`: then the organization level is withheld from a product-restricted reader. Pages return `next_cursor`, `next_after_revision` or `next_after`. These are `null` once a page is shorter than its limit. Cursors are opaque.

## Data for the unified UI (#48)

| UI need | Source | Availability |
|---|---|---|
| Preview and blocked prerequisites | `preview_mission` | Available |
| Plan graph with a list equivalent | `get_mission` `tasks` (with `after` edges) and snapshot `plans` | Available; conditional edges are refused at dispatch |
| Queue | `list_mission_queue`, `list_missions` | Available |
| Policy status | `list_policies`, `get_policy` | Available. Controls send the read `version` as `expected_version` and a fresh `request_key`; a `stale_revision` means reload and ask again |
| Approvals | Snapshot `approval`, the `awaiting_approval` state and history | Available; no separate approver role |
| Budget | `get_mission` `budget`, `holds`; `get_product_status` | Available |
| Worker and environment health | `get_product_status` | Readiness is recorded. Worker liveness is not tracked: `liveness: null` and `worker_liveness_untracked` |
| Timeline | `list_mission_history` and `list_mission_activity` | Available. Activity `detail` is a log document, not a versioned contract |
| Evidence | Snapshot `evidence` and `cleanup` status | Status only; no evidence artifacts are stored yet |
| Retained holds, rounds, proofs and decisions | `get_mission` `holds` and `recovery.rounds`; admission `outcome` and `reason` | Available |

Clients must clear scoped state when the principal or product changes, and they must not infer authority from hidden controls. The [mission UI](mission-ui.md) records how #48 uses these sources.

## Evidence and limits

`tests/test_mission_transports_postgres.py` runs the real application against disposable PostgreSQL with both transports on every call. It covers:

- Shop and booking parity for preview without writes, creation and replay, conflicting keys, approval and stale approval, inspection, queue, listing and paging, cancellation and history.
- Reader, owner, outsider and other-organization roles. Revocation before replay for creation and reconciliation. Equal keys in two products. Sibling-product and cross-organization reads.
- Field paths and reasons for invalid input. A negative control shows that changing the request identity makes the bodies differ.
- Pause and resume on both products, with queue isolation between products.
- Reconciliation from the fencing shop and the lookup-only booking target. Caller assertions rejected, fail-closed without a target, a stale revision and a reader refused. Exactly one round and one effect, a replay without a second lookup, and a refusal when nothing is uncertain.
- Concurrent reconciliation with one key on both transports, and cancellation during uncertainty that keeps the #46 guard.
- Deterministic barriers around the real recovery round. An identical retry between settlement and recording converges on one outcome with one round, in both transport orders. An interruption after settlement is recovered by the same key without a new round, and the reservation rejects changed input. A different input under a reserved key conflicts before any round and leaves the other mission untouched.
- Policy creation, a conflicting version, enable, suspend without touching missions, and revoke with fencing. ABA: a delayed enable or revoke against an earlier version is stale after a later pause. Replay without a new event, request conflict, an equal-terms revision, a no-op repeat, scoped keys, the database version trigger, and revocation before replay.
- Product status scoped to the product's workers, and worker or runtime operations absent from both transports.

`tests/test_mission_wire.py` covers the vocabulary, error mapping and strict inputs without a database, plus fail-closed behavior when no database is configured. It also checks that the key is reserved before any round. `tests/test_mission_postgres.py` checks that migration `0006` backfills `version: 1` into existing policies and that the runtime role can only insert into `principal_requests`. Eleven deliberate source mutations were each detected by these tests. Seven more mutations were added for the control version and the reconcile reservation; each was detected. They covered: the revision check applied to a reserved duplicate, which reproduces the reported `stale_revision`; a compare-and-swap on the grant revision; the fingerprint check removed; the reservation or its conflict check removed; a write on a same-status repeat; and a replay without the authority check.

Limits:

- Local identities only, as for the registry. No production authentication, rate limiting, row-level security or rollout.
- Product grants change only through the operator tool, and no `AccessPolicyChanged` event records them yet. A product reader sees its organization's name, and admission or activity reasons can name the organization budget level. Product-level owners do not exist.
- Reconciliation runs synchronously within the request, and each target lookup is bounded only by the target adapter. Listing missions by creation time is not indexed for large products.
- `list_mission_activity` exposes worker identifiers recorded in the log to readers of the product.
- A reconcile that fails part-way, for example on unavailable storage, leaves finished rounds and the key's reservation recorded. A retry with the same key and input completes it; a new key needs the current revision.
- A reserved reconcile key is never released. A caller that abandons it after a non-race failure still gets that key's eventual outcome on retry.
- The [#48 web client](mission-ui.md) covers the principal operations it presents. The TypeScript and Python client packages do not include mission operations yet.
- Cluster execution (#49), the UI (#48) and independent acceptance (#50) are separate. Dapr stays optional and upstream-only; these tests use the in-process engine.
