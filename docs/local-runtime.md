# Local two-product mission runtime (#70)

[Issue #70](https://github.com/passish/platform/issues/70) · [Issue #50](https://github.com/passish/platform/issues/50) · [Issue #10](https://github.com/passish/platform/issues/10) · [RFC 0002](mission-orchestration.md) · [Delivery](mission-delivery.md) · [ADR 0023](adr/0023-mission-policy.md) · [ADR 0026](adr/0026-orchestration-runtime.md) · [ADR 0027](adr/0027-native-jobs.md) · [Mission API](mission-api.md) · [Mission UI](mission-ui.md)

Scope: P02, BC06, BC11, BC12 and BC16, O081 / REQ-0081, D038, D047, D050 and D069, V002. Implementation is in progress. This page describes an opt-in composition that runs only on one developer machine. It is a runnable path for the [first observable result](mission-delivery.md#first-observable-result). It is not acceptance evidence. Independent acceptance, its harness and its evidence belong to [#50](https://github.com/passish/platform/issues/50). Nothing here is a cluster or production verdict, and nothing here is a rollout.

## What it runs

`python -m passish_api.local_runtime` is a second composition root beside `main.py`. The default application never imports it. Starting the default application without configuration still serves liveness only and fails closed.

The composition wires the existing use cases: admission and policy occurrences, the fair scheduler, budgets and holds, BC11 leases with readiness and cleanup, the runtime relay with the in-process engine, the attempt executor, and recovery from target records. It adds no schema, no migration and no new dependency. It also adds no public worker endpoint. The API process serves the same REST, MCP and UI contract as the default application. The one difference is that a synthetic recovery target is configured, so `reconcile_mission` can run a round.

It supplies four deterministic actors that the product does not have yet. Each acts only through existing use cases and records its own name as the event source:

| Actor | Source name | Behavior |
|---|---|---|
| Release-event source | `local-release-events` offset | Each synthetic release event becomes one occurrence, with ID `release-<position>`, for every enabled policy that listens for release events. Redelivery replays the recorded decision. |
| Planner | `local-planner` | Plans each admitted mission once. The plan is a `seed` task, then one task per admitted action (`submit_order` becomes `order`, `reserve_slot` becomes `booking`), each depending on `seed`. An explicit request waits for an owner's approval. A preauthorized policy queues. |
| Environment steward | `local-environment` | Leases the environment when a mission is queued, provisions it and observes readiness, and records cleanup as pending. When the mission ends it releases the lease. It records `released` only after the independent inventory is empty, and otherwise records the orphan's owner and retry time. |
| Evaluator | `local-evaluator` | Completes a mission only when every task of the current plan revision has exactly one committed effect under its operation key in the target records. Otherwise it fails the mission with the counts. Engine, workflow and assignment status are not evidence. |

The actors consume the mission outbox under their own consumer names and read current state for each entry, so a duplicate or reordered entry cannot act twice. Inbox event identities make each command they send idempotent across restarts.

## Synthetic targets

The targets keep their records in a dedicated PostgreSQL database that the operator owns, separate from the Passish database. Every record is scoped by organization and product. It is keyed by the attempt's `operation_key`, `{mission_id}:{plan_revision}:{task_id}`, used verbatim. Retries and reassignments share a key. A repeated task ID in a new plan revision has a distinct key.

| Table | Meaning |
|---|---|
| `submissions` | Every submission that reached a target, including refused ones, so a blind resubmission is visible |
| `effects` | Committed effects. The shop fences: one effect per key, and it refuses generations it fenced during reconciliation. Booking is lookup-only and accepts what arrives |
| `fences` | Highest generation the shop refuses per key |
| `release_events`, `event_offsets` | Trusted local event source and its consumer offset |
| `faults` | Armed controlled faults and the operation key that consumed each one |
| `environments` | Synthetic resources per lease, read by the cleanup inventory |
| `targets` | Product name, fencing mode and deployed revision |

## Commands

Every command needs `PASSISH_ENVIRONMENT=local` and `PASSISH_LOCAL_TARGET_URL`. `seed`, `api` and `worker` also need the runtime-role `PASSISH_DATABASE_URL`, which must differ from the target URL. `seed` and `api` also need `PASSISH_LOCAL_IDENTITIES`, as in [registry development](registry-development.md#explicit-local-configuration). Keep tokens and passwords in private owner-only files, never in tracked files, URLs or shell history.

1. Start a private disposable PostgreSQL server bound to loopback on an unused port. Create separate migration, runtime and target roles, a Passish database owned by the migration role, and a target database owned by the target role. Do not use a shared server.
2. Migrate with the migration-role URL, as the registry guide describes: `uv run --frozen python -m passish_api.migrate --runtime-role <runtime role>`.
3. Seed once into a fresh database: `uv run --frozen python -m passish_api.local_runtime seed --state <state file> --owner <principal_id>`. The owner must be a configured principal that can create organizations. Seeding registers one organization with a shop and a booking product, a staging environment for each, budgets with cleanup reserves, one worker per product and an enabled preauthorized `booking-availability` policy for release events. All of it goes through the application services. The state file is created with mode 0600, and it holds identifiers and an example work document only. Seed refuses an existing state file.
4. Serve the API on a free loopback port: `... local_runtime api --state <state file> --port <port>`.
5. Run one worker: `... local_runtime worker --state <state file> --journal <journal file>`. A lock in the target database refuses a second worker. The worker has no listener. SIGTERM stops it after the current pass.
6. Serve the UI with `PASSISH_API_PROXY=http://127.0.0.1:<port>` and the pinned Bun. Use the same command as `make web`, but on a distinct port.

Operator inputs:

| Command | Effect |
|---|---|
| `emit --state <file> --product booking` | Records a synthetic release event of the product's deployed revision |
| `fault --state <file> --product shop --task order --mode lose-response` | The next order commit reports a lost response. The work becomes uncertain and is reconciled without a restart |
| `fault --state <file> --product shop --task order --mode exit-after-commit` | The worker exits with status 75 right after the order commits, before any acknowledgement |
| `ledger --state <file>` | Prints submissions, effects and faults per product as JSON, read only from target records |

A fault is consumed once, in the same target transaction as the effect it follows.

## Walkthrough

The state file's `examples.shop_regression` is the body for an explicit shop request. Preview it in the UI or with `POST …/mission-previews`. Until the steward has leased an environment, the preview lists `environment_not_ready`. Create the mission. The planner moves it to awaiting approval, and nothing is leased, reserved or dispatched until an owner approves it in the UI, REST or MCP.

Arm `exit-after-commit` on the shop order and approve. The worker exits after the order commits, and the mission stays running while the shop is busy. Then emit a booking release, wait more than the 20 second claim lease, and restart the worker. On its first pass the expired claim is fenced as uncertain and the mission enters recovering. The recovery round fences the shop key and finds the order present. The mission then completes from the target records. The policy-triggered booking mission is admitted, planned, preauthorized, run and evaluated, and both leases are released with confirmation. The ledger shows one submission and one effect per operation key. The timeline shows `interrupt`, `reconcile`, `complete` and `record_cleanup`, with the recovery round and decision.

A worker restarted within the claim lease resumes the persisted engine instance instead. The replayed activity finds the committed order by lookup and attaches to it without a recovery round. Either way, the submission intent and the lookup keep a restart or a redelivered input from resubmitting blindly.

## Bounds and limits

- Values are local placeholders, not measured values: a 20 second claim lease, a 1 second pass, a 10 second recovery revisit and a 10 minute environment lease. The steward does not renew the environment lease. A mission that outlives it loses readiness and stops being claimed.
- One worker process at a time. The engine journal is one private JSON file, written atomically after every engine start and every pass. If the journal is lost while an instance is started, the relay keeps logging the missing instance until the claim expires and recovery settles it.
- Readiness is recorded per environment. A second queued mission of the same product can be claimed while another mission holds the lease, and its own lease waits until that lease is released. Run one shop mission at a time when lease ownership matters.
- Booking is lookup-only. An uncertain booking submission that is absent is not proven absent. It stays blocked for review, as the recovery contract requires.
- The planner, evaluator and event source are deterministic stand-ins. They are not agents, schedulers or production integrations. No model, network target, browser or container is involved.
- The provisional [#69](https://github.com/passish/platform/issues/69) product-scoped access is not part of this composition. After #69 merges, restrict and grant a separate booking-reader principal, not the policy owner, to the seeded booking product with the `passish_api.access` command and the migration-owner URL. The organization and product IDs are in the state file.

Separate cluster requirements, not exercised here: execution on [native Jobs](environment-jobs.md) with per-run namespaces, least-privilege identities, quotas and NetworkPolicy; a provisioner and inventory that observe real resources; a durable workflow runtime in place of the in-process journal; and separate V003 and V007 evidence. Passing local runs say nothing about those.

## Tests

`tests/test_local_runtime_postgres.py` provisions random Passish and target databases on the server named by `PASSISH_TEST_ADMIN_URL` and drops them on exit. Without it, the tests skip. They cover the explicit approval gate, a policy booking while the shop is busy, lost-response reconciliation, exit-after-commit restarts before and after the claim lease, duplicate explicit and release-event inputs, the full operation key across plan revisions, the single-worker lock, the private state file, fail-closed configuration and the REST timeline. A further test checks that the default application never loads the local runtime. They are development tests, not #50 acceptance.
