# Local telemetry correlation trial (#84)

[Issue #84](https://github.com/passish/platform/issues/84) · [Plan in #80](https://github.com/passish/platform/issues/80#issuecomment-7761408995) · [Validation](validation.md#v005-ai-observability) · [ADR 0013](adr/0013-reconciled.md) · [Dependency policy](adr/0024-dependency-freedom.md) · [Architecture](architecture.md#contracts-and-observability)

Scope: P03, BC13 and BC14, V005. This page records experimental evidence from one offline run on one host. It is not product or release evidence. No telemetry is implemented in the product, and no Langfuse instance was deployed. The validation state of V005 is not changed by this page.

## Question

Can a local OpenTelemetry sink reconstruct the mission, attempt, tool and evidence chain across retries, timeouts and lost spans without disclosing credentials, prompts or tenant payloads? What would a self-hosted Langfuse viewer require under [ADR 0024](adr/0024-dependency-freedom.md)?

## Method

Harness: `experiments/p03-observability/` (README, `correlation.py`, `otel_sink.py`, `run.py`). Recorded result: `experiments/p03-observability/evidence/r20261216.json`, recorded 2026-12-16 at revision `80ef02176f29`. Later commits add the runner-layer conversion and fixed-reason rejections. The evidence was not re-recorded. Instead, an experiment test checks that the current code still reproduces every recorded comparison, separation, marker count and rejection count.

- **Reference.** A write-ahead log records every step envelope (`schema_version`, `run_id`, `case_id`, `product`, `attempt`, `step`, `kind`) when the step starts and again when it ends. It is the deterministic correlation reference. A sink is scored on how much of it can be rebuilt from exported spans alone. Gaps are reported and never filled in.
- **Sink.** The OpenTelemetry SDK writes spans and one counter to in-memory exporters. The platform and the synthetic target each have their own provider. Target spans start a new trace and share only an opaque `operation_id` with the platform's submit step.
- **Allowlist.** Each span attribute key has a validator: a closed enum, an opaque ID pattern or a bounded integer. Unknown keys and invalid values are dropped and counted by fixed reason. Rejected keys and values are never retained, and rejection errors carry only a fixed reason, so a marker in an attribute key or label cannot reach a log through an error message. Errors record only a closed `error_type`, with `record_exception` and `set_status_on_exception` off and no status description. Metric labels are limited to product, kind and outcome, at most 40 series.
- **Naive control.** The same streams with raw payload attributes, recorded exceptions, error descriptions, run and step metric labels, and target spans parented under the platform span. It shows that the marker scan can fail.
- **Cases.** Success, retry (transient failure before any side effect, then attempt 2), provider timeout (mission blocked, no automatic rerun) and lost span (the target commits, then the worker is lost before acknowledging and attempt 2 reconciles). Each runs for both the shop and booking products.
- **Disclosure.** Synthetic markers for a credential, a prompt, a tenant payload and a target payload are placed in every step payload and in error messages. A fifth marker is placed in `OTEL_RESOURCE_ATTRIBUTES`. All exported spans, metric data and SDK diagnostic logs are scanned.
- **Export off.** No exporter package is installed. During the run, `OTEL_TRACES_EXPORTER`, `OTEL_METRICS_EXPORTER` and `OTEL_LOGS_EXPORTER` are set to `otlp`, the endpoint is a reserved documentation address and the sampler is `always_off`. Socket connects and name lookups are refused and counted.

Environment: CPython 3.15.3 on macOS arm64 (Apple M3). `opentelemetry-api` and `opentelemetry-sdk` 1.46.1 and `opentelemetry-semantic-conventions` 0.67b1, hash-locked in the trial's own `uv.lock`.

## Results

| Case (both products) | Steps matched | Attempts rebuilt | Gaps reported | Markers, allowlisted | Markers, naive |
|---|---|---|---|---|---|
| success | 6 of 6 | 1 of 1 | none | 0 | 14 |
| retry | 9 of 9 | 2 of 2 | none | 0 | 24 |
| timeout | 4 of 4 | 1 of 1 | none | 0 | 12 |
| lost_span | 6 of 8 | 1 of 2 | missing `a1:attempt`, `a1:tool/submit`; orphaned `a1:tool/browse`, `a1:tool/infer` | 0 | 14 |

- **Correlation.** No step was invented and no span lacked correlation IDs. Retry spans of both attempts share one trace and one `run_id`. In the lost-span case the SDK exported nothing for the two unended spans. The surviving children remain attributable through their allowlisted `run_id`, `attempt` and `step`, but the attempt chain cannot be rebuilt from telemetry. That gap stays a gap.
- **Platform and target.** With the allowlist, no target span joined a platform trace. The target recorded its committed effect in every submit case. In the lost-span case that effect has no platform acknowledgement, which is the signal for reconciliation rather than a resubmission.
- **Disclosure.** All eight allowlisted runs exported no marker. Every naive run did. With SDK defaults, `start_as_current_span` recorded an escaping exception's message twice: once in the `exception` event and once in the status description.
- **Environment variables.** The explicit sampler and `Resource(...)` held. As controls, a default `TracerProvider()` exported nothing under `OTEL_TRACES_SAMPLER=always_off`, and `Resource.create()` picked up the environment marker.
- **Export.** Zero egress attempts. No exporter, distro or instrumentation package was installed.
- **Cardinality.** After 400 synthetic missions, the allowlisted counter had 8 series, against a bound of 40. The naive counter reached 2,001. The SDK's default cardinality limit of 2,000 capped it, so the overflow series hides further growth rather than preventing it.

## Overhead

400 missions of mixed cases (2,700 steps), 7 timed rounds. Median CPU time for instrumentation only, with synchronous in-memory processing. There is no model, browser, network or exporter time.

| Workload | µs per step (median) | Spread across rounds | µs per mission |
|---|---|---|---|
| No telemetry | 0.00 | 0.00 | 0.02 |
| Reference log (JSON records) | 3.70 | 0.19 | 24.95 |
| OpenTelemetry, allowlisted | 24.43 | 17.31 | 164.9 |
| OpenTelemetry, naive | 19.41 | 2.98 | 131.02 |

The allowlist adds about 5 µs per step over the naive control. The allowlisted spread comes from one slow round on a shared host. The in-memory exporters kept every span: peak traced allocation was 7,998 KiB allowlisted and 8,912 KiB naive. These figures describe retention in a test sink, not an exporter's memory use. They are single-host measurements, not thresholds.

## Self-hosted Langfuse prerequisites

These are primary sources read on 2026-12-16. The latest stable release was [v4.99.0](https://github.com/langfuse/langfuse/releases/tag/v4.99.0), published 2026-12-15. Nothing was downloaded, deployed or executed. Each row is a documented prerequisite, not an observation.

| ADR 0024 requirement | Finding | State |
|---|---|---|
| OSI license | [Core is MIT](https://github.com/langfuse/langfuse/blob/v4.99.0/LICENSE). Code under `ee/` and the `ee/` source folders of the web, worker and shared packages falls under the [Enterprise license](https://github.com/langfuse/langfuse/blob/v4.99.0/ee/LICENSE), which is not OSI-approved. The official images were not inspected for how this code is packaged. | core pass; images unknown |
| Essential functions without a key | According to the [license key page](https://langfuse.com/self-hosting/license-key), core features work without a key. Project-level roles, data retention, server-side data masking and audit logs need an Enterprise or Government key. | redaction and retention controls fail without a key |
| Disconnected, no external telemetry | The [telemetry page](https://langfuse.com/self-hosting/security/telemetry) says Langfuse does not need internet access. Deployment telemetry to `eu.posthog.com` is on by default (`TELEMETRY_ENABLED` defaults to `true` in [`docker-compose.yml`](https://github.com/langfuse/langfuse/blob/v4.99.0/docker-compose.yml)) and can be turned off for OSS. Enterprise telemetry cannot be turned off. The web container's update check to `langfuse.com` cannot be configured. Browsers load `img.shields.io` and `static.langfuse.com`. | unknown until observed with egress blocked |
| Operational dependencies | PostgreSQL, ClickHouse, S3-compatible storage, and a cache that the [cache page](https://langfuse.com/self-hosting/deployment/infrastructure/cache) specifies as Redis 7 or later or Valkey 8 or later, with `noeviction` ([overview](https://langfuse.com/self-hosting)). The default compose file references the floating tag `redis:7`, which resolves to whatever 7.x release is current when pulled. That can be 7.4, which is under RSALv2 or SSPLv1 only, neither OSI-approved. Per the [Redis license table](https://redis.io/legal/licenses/), 7.2 and earlier are BSD-3-Clause, and Redis 8 and later add AGPLv3, which is OSI-approved but copyleft and needs its own obligations review. [Valkey](https://github.com/valkey-io/valkey) is BSD-3-Clause. A license verdict applies to an exact artifact, version and digest, not to a floating tag. None was pinned or inspected here. ClickHouse is Apache-2.0. The MinIO image license was not reviewed. | floating tag unresolved; an exact Valkey 8+, Redis 7.2 or Redis 8+ (AGPLv3) artifact may pass, unverified |
| Pinned artifacts | Application images use the floating tag `4` through `docker.langfuse.com`, a Docker Hub redirect. The default compose file adds an AI Gateway service, which is in beta. | digests needed; beta service excluded |
| Resources | The [compose guide](https://langfuse.com/self-hosting/deployment/docker-compose) lists 7 services, about 980 MB of compressed images, and at least 4 cores, 16 GiB of memory and 100 GiB of disk. It has no high availability or backups. | exceeds this task's host budget |
| OTLP intake | [OTLP over HTTP/JSON or protobuf](https://langfuse.com/integrations/native/opentelemetry) at `/api/public/otel` with Basic auth from project keys. gRPC is not supported. Without the `x-langfuse-ingestion-version: 4` header, display can lag by up to 10 minutes. Unmapped attributes land under `metadata.attributes`, and filtering needs trace-level attributes on every span. | compatible in principle; untested |
| Governance and upgrades | Copyright is held by one company (ClickHouse, Inc.). Eight stable releases were published between 2026-12-02 and 2026-12-15. | trade-off: review load |

## Assessment

- **OpenTelemetry local sink: pursue as a candidate.** Experimental evidence only. With an allowlist adapter and explicit SDK configuration it reconstructed every completed chain, reported lost spans as gaps, kept target observations separate and exported no markers. The gaps below are untested.
- **Write-ahead reference: required alongside telemetry.** OpenTelemetry exports spans only when they end. Started-but-lost work exists only in a durable start record. Telemetry cannot replace the BC06 envelope log or the target's own records for reconciliation.
- **SDK defaults are unsafe for this policy.** Exception recording, status descriptions, `Resource.create()` and an environment-chosen sampler each defeat a control in this trial. An adapter must set them explicitly. Length limits are not redaction: the markers survived 128-character truncation.
- **Langfuse: defer.** It could only be an optional viewer behind an exporter that is off by default. Before any trial: an exact, digest-pinned cache artifact under an OSI license (Valkey 8 or later, Redis 7.2, or Redis 8 or later under AGPLv3 after an obligations review), pinned image digests for every service, no AI Gateway, `TELEMETRY_ENABLED=false`, an egress-blocked observation of the update check, and client-side redaction, because server-side masking needs a key. Its resource needs exceed the budget for this task.

These are suggestions for the coordinator and maintainer. No ADR, validation state or roadmap entry is changed here.

## Runner layer conversion (#81)

The #81 wire contract `p03.runner.v2` and this telemetry layer are separate formats, and `convert_runner` in `correlation.py` maps the first to the second. The runner's vocabulary is copied as closed sets and must be kept in step with #81.

The converter still accepts the historical draft `p03.runner.v1`, so earlier streams can be converted. Each span records which schema its stream used in `passish.runner.schema`. v2 renamed the outcome status `completed` to `proposer_finished`, which means only that the proposer stopped. It is not evidence that the target reached the goal.

A stream must use one schema throughout. Mixing v1 and v2 envelopes, or using an unknown schema, is refused with reason `schema`. An outcome status from the other schema's vocabulary, such as `completed` in a v2 stream or `proposer_finished` in a v1 stream, is refused with reason `payload`.

| | Runner layer (`p03.runner.v2`, or historical v1) | Telemetry layer |
|---|---|---|
| Unit | One envelope: task, observation, action, decision or outcome | One span-attribute set per envelope |
| Identity | Hyphenated IDs unique within a scope: `run-0001`, `shop-lost-ack-committed`, `op-1-0003` | Opaque `run_`, `case_` and `op_` digests of (scope, ID); `op_` also includes the run |
| Order | Attempt 1 to 10, task at step 0, then an action, its decision and its observation sharing one step | Key (run, attempt, step, kind), so records sharing a step stay distinct |
| Payload | Goal, target, allowed actions, args, facts, operation IDs, budgets, status | Closed values (goal, status, action, effect, verdict, reason, stop), bounded counts and budgets, opaque operation IDs, and `dropped_fields` |

Rules:

- Every envelope becomes exactly one span. A repeated (step, kind) in a batch is refused, so paired records are never merged and nothing is deduplicated silently.
- Not exported: target names, args, fact keys and values, and the lists of allowed actions and committed operations. Allowed actions, facts and committed operations export as counts. `dropped_fields` counts payload fields that are not exported in any form.
- An unknown proposed action exports as `unlisted`. The runner reports such actions and denies them, and its name is not exported.
- Every converted attribute must pass the same allowlist as the trial. Any other mismatch with the contract stops the conversion with a fixed reason and the envelope index, never with input text.

Evidence for v2 comes from a regression in `tests/test_p03_telemetry_runner.py`. It converts every committed valid #81 case, using the case input plus the actual JSON lines the Python runner produces from it. The 15 cases give 171 envelopes, 171 spans and 171 distinct keys, across case scopes that all use `run-0001`. No string from any header or payload appears in the export, except values from the closed vocabularies. Every span is labeled `p03.runner.v2`, and no outcome reports `completed`.

Before this change, all 15 cases failed with reason `schema` at envelope 0, because the converter accepted only v1.

Evidence for v1 comes from the historical hand-built fixture of the draft's `shop-lost-ack-committed` case:

- 17 envelopes become 17 spans, and steps 1 to 5 each keep three records.
- Equal IDs in two scopes give disjoint keys.
- Payload markers stay out of the output.
- 17 invalid inputs are refused.
- 5 inputs that mix schemas or vocabularies are refused.

An experiment test exports v1 spans through the allowlisted OpenTelemetry sink. The earlier untracked cross-check over 16 draft v1 cases (185 envelopes) is superseded by the committed v2 regression.

Limits: the digests are unkeyed SHA-256, which pseudonymizes the IDs without making them secret. A guessable ID such as `run-0001` can be confirmed by anyone who knows the scope; a keyed digest would need a managed key, which is outside this trial. The committed-operation list exports only as a count, so joining a committed operation to the target uses the action's operation ID. Model integration remains with #85.

## Impact on the later runner

- Carry the plan's envelope fields as the only span attributes: opaque IDs, monotonic steps and closed kinds. Keep payloads, prompts and tool arguments out of telemetry entirely, not merely truncated.
- Record each step start durably before acting. Telemetry is best-effort and loses unended work.
- Emit target observations through a separate path joined only by an operation ID. Never propagate platform trace context into a target.
- Keep one allowlist owner. The [conversion](#runner-layer-conversion-81) lets a separate runner emit `p03.runner.v2` envelopes for the Python control plane to convert, rather than run a second SDK with its own policy. Conversion is tested offline only. Live emission and cross-process `traceparent` propagation are untested.
- Budget roughly 25 µs of CPU per step for synchronous in-process instrumentation on this host. Measure again with a batching processor and a real local exporter before setting any threshold.

## Limitations and untested

- One run on one host. Overhead figures are not portable and are not thresholds.
- Only `SimpleSpanProcessor` with in-memory exporters was tested. `BatchSpanProcessor` buffering and drops on crash or shutdown, OTLP exporters, a Collector, and log signals were not exercised.
- Synthetic scripted missions, not real model, browser or Job execution. Worker loss is simulated by dropping an unended span in process.
- The egress guard covers Python sockets in this process. It does not observe subprocesses or the network stack.
- Langfuse was not deployed. Every Langfuse row is a documented claim, not observed behavior. Image contents, MinIO licensing, upgrade and rollback, export and backup are unreviewed.
- Allowlisted values were not checked against a large synthetic corpus, and the marker scan finds exact markers only. Transformed or partial disclosure is not detected.
