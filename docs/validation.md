# Technical validation program

V002 is **in progress**. The other seven experiments remain untested. Each experiment needs an approved protocol, environment/revision fingerprint, negative cases, raw evidence and a decision. Passing foundation tests does not validate these candidates.

Keep V001–V008 as the canonical stable IDs; earlier VAL/EXP suggestions are notation examples, not parallel experiment identities. Before running, record protocol owner/reviewer, scope, candidate release/license, tasks, input revisions, permitted side effects, resource/time/retry bounds, scoring rules and stop conditions. Use the same cases across candidates and preserve adverse/inconclusive outcomes. Define numerical thresholds from an approved baseline rather than inventing them here. A completed experiment records pursue/revise/defer/reject rationale and links raw evidence, limitations and the resulting ADR/issue.

## V001 — Browser intelligence

Candidates: Pydantic AI + Playwright, Playwright Agents, Browser Use, Stagehand.

Compare completion, locator recovery, false findings and cost on identical synthetic journeys.

Prerequisites: unrelated synthetic targets, controlled data reset and independent business assertions. Run manually implemented deterministic procedures, AI-per-action and hybrid learned procedures against equivalent journeys. Include changed labels/layouts, semantic and visual controls, multi-actor sessions, broken business outcomes and unavailable elements. Acceptance evidence must show repeatability on fresh data, preserved genuine regressions and counted human interventions. Record completion, generalization, calls/tokens, duration and evidence quality; choose a strategy only after comparable results. P03/P04; BC05/BC09.

State: **in progress**. [Browser controls](p03-browser.md), [Agent calibration](p03-agent.md), [Live checks](p03-inline.md). Six planned guarded runs in the initial trial did not start. The [subsequent holdout](p03-holdout.md) used the corrected booking fixture. Changed labels still caused rejections. Recovery across browser engines remains untested.

See the [shared V002/V003/V007 comparison protocol](adr/orchestration-comparison.md) for candidate selection and evidence gates.

## V002 — Durable orchestration

Evaluate Dapr Workflow first under [ADR 0024](adr/0024-dependency-freedom.md). Temporal, Hatchet and DBOS remain untested alternatives. Restate is excluded under the OSI requirement. Verify disconnected recovery with community components and independent target records before considering adoption.

Interrupt before and after a side effect; prove recovery and reconciliation without duplicate mutations.

Prerequisites: a mutation with observable identity/outcome, durable checkpoint and bounded retry policy. Interrupt before intention, after intention, after target commit but before acknowledgement, and during evidence upload. Resume with a new browser session, inject duplicate delivery and cancellation, and inspect persisted target state. Acceptance requires no unexplained repeated business effect, bounded retries and explicit blocked status for unreconcilable outcomes. Record checkpoint/attempt/operation IDs and target observations; compare operational burden as well as mechanics. P02; BC06/BC12.

State: **in progress**. [Dapr Workflow evidence](dapr-v002.md) supports recovery after a committed target write on one disconnected host. The [settlement experiment](dapr-settlement.md) recorded one completion per scoped mission and reconciled terminated work without resubmitting. A target without fencing can still accept a late write. Two [takeover runs](dapr-takeover.md) each passed 11 checks, including a repeated mission ID across three scopes and worker loss during a held submission. Both used synthetic targets on one host. [Build isolation](dapr-build.md) records a native smoke test with a separate patched artifact. The [Linux trial](dapr-linux.md) passed 21 baseline and image checks on one patched arm64 build. The [control-plane inventories and source review](dapr-licenses.md) cover both staged images and 26 module archives. The [patched candidate](dapr-candidate.md) passed 28 settlement and 13 takeover checks, including isolated IPv4 measurement controls.

[Single-node operations](dapr-operations.md) used the upstream sidecar. Helm-managed CA rotation required a worker restart. A quiesced restore of PostgreSQL and scheduler state recovered the timer. Restoring PostgreSQL alone stranded it. The custom build experiment is complete. Further trials use official releases under [ADR 0024](adr/0024-dependency-freedom.md). Redistribution, multi-node recovery, connected-network behavior and browser recovery remain open.

## V003 — Kubernetes execution

Candidates: Native Jobs, Kueue.

Measure cancellation, quotas, worker loss, cleanup and isolation on a disposable cluster.

Prerequisites: dedicated test cluster, minimal identities, bounded resources and approved manifests. Exercise Job duplicate starts, pending admission, resource exhaustion, termination, expiry and orphan cleanup. Attempt unauthorized cross-scope reads and execution with a stale worker lease. Acceptance requires denied out-of-scope access, recorded completion deduplication and confirmed cleanup or a visible actionable orphan. Separate application fairness from infrastructure admission; add Kueue only if its distinct value is demonstrated. P02; BC11/BC12/BC16.

State: **in progress**. [#49 evidence](environment-jobs.md) from one owned kind cluster on one host: native Jobs passed duplicate start, quota exhaustion with pending cancellation, pod loss, deadline, TTL, namespace isolation and adapter restart scenarios, and the product engine and lease service pass offline recovery and isolation tests on real PostgreSQL. The live orphan case, API server and node restart, NetworkPolicy and multi-node behavior are untested. The #50 cluster control `jobs_no_intent_duplicate_control` recorded two bookings when a paused Job outlived its lease; [#73](contexts/bc12.md#submission-paths-73) fixes that path. Its evidence was offline tests over the fake cluster, and one [#50 confirmation run](mission-acceptance.md#73-confirmation-run-on-native-jobs) on a disposable kind cluster then confirmed it live: the first reconciliation reported `blocked`, and the resumed writer completed with one submission and one effect from generation 1. The Kueue comparison has negative evidence only and is deferred by [ADR 0027](adr/0027-native-jobs.md), which makes native Jobs the default. In the [#50 cluster trial](mission-acceptance.md#v003-kubernetes-jobs-one-cluster-trial), run before #73 on one cluster, enforced NetworkPolicy and mission recovery after pod loss passed, and the no-intent control failed with that duplicate booking, which stays recorded. The state is unchanged: these are single runs on one node.

## V004 — Agent evaluation

Candidates: Pydantic Evals, Promptfoo, Deterministic evaluators.

Score held-out known defects and negative cases with evaluator independence and reproducible revisions.

Prerequisites: independently reviewed expected outcomes, corpus/scorer access separation and two recorded agent configurations. Include correct behavior, seeded defects, ambiguous requirements and incomplete evidence; exercise nondeterministic repeats under recorded settings. Acceptance requires traceable scoring, correctly counted false findings/misses and rejection of agent attempts to edit criteria. Preserve task-category regressions even when aggregate metrics improve. A small fixture establishes mechanics only. P03; BC09.

State: **in progress**. [Scoring](p03-scoring.md), [Agent calibration](p03-agent.md), [Retrospective checks](p03-hybrid.md), [Live checks](p03-inline.md), [35B preflight](p03-model-comparison.md), [Hosted pilot](p03-codex.md). [Independent acceptance](p03-acceptance.md) established the baseline for [#86](https://github.com/passish/platform/issues/86). The [holdout and follow-up](p03-holdout.md) covered two distinct defects and two ambiguities over three attempts. The original hosted execution remains incomplete. Broader coverage on unfamiliar applications is open.

## V005 — AI observability

Candidates: OpenTelemetry, Langfuse.

Correlate a mission across retries without leaking credentials, prompts or tenant payloads.

Prerequisites: synthetic sensitive markers, explicit redaction policy and separate platform/target telemetry. Capture request/use-case/attempt/evidence correlation through failures and provider timeout. Acceptance requires useful reconstruction with no marker exposure and bounded-cardinality metrics. Record capture overhead, missing spans and operator-controlled export behavior; inability to correlate stays a gap rather than an invented trace. P03/P07; BC13/BC14.

State: **in progress**. [Local telemetry](p03-observability.md), [Runner comparison](p03-runner.md), [Agent calibration](p03-agent.md). In-memory export only. Cross-process propagation and collector delivery remain untested.

## V006 — Knowledge storage

Candidates: PostgreSQL relationships, pgvector.

Exercise versioned claims, contradictions, temporal reconstruction and scoped retrieval.

Prerequisites: conflicting approved/observed/inferred claims, immutable revisions and explicit scope. Query structured counts, graph dependencies, semantic candidates and effective/recorded-time history, including late corrections and expired evidence. Acceptance requires retained contradictions, no silent approval promotion, correct historical reconstruction and no cross-tenant retrieval. Compare relational traversal and vector retrieval as complementary mechanisms; record workloads before considering dedicated stores. P01/P04; BC02/BC03/BC13.

State: **untested** for storage. [#109](https://github.com/passish/platform/issues/109) will replay the [late correction](adr/0030-governed-learning.md#example-of-a-late-correction) with overlapping keys in two tenants and two products. Compare exact expected sets at both cutoffs, dependency counts, expired evidence and scope exclusions. Record corpus size, index versions, query plans, latency and candidate recall. Keep relational answers as the reference for scope and authority. The in-memory contract cannot validate database isolation or retrieval performance.

## V007 — Application provisioning

Candidates: Existing environments, Artifacts, Source builds.

Provision two unrelated targets, record fingerprints, seed synthetic data and prove cleanup on failure.

Prerequisites: reviewed execution profiles, exact artifacts/source references and isolated credentials. Compare existing, artifact and source modes; exercise failed build, readiness timeout, reset failure, migration and cancellation. Acceptance requires observable readiness, reproducible starting conditions and cleanup evidence on every exit. Missing historical dependencies or different binaries limit reproduction claims explicitly. Simulate external delivery and keep real production mutations excluded. P02; BC11.

State: **in progress**. [#49 evidence](environment-jobs.md): two unrelated synthetic targets were each provisioned twice from immutable image, source and seed inputs with identical fingerprints, reset restored seed data, and failed reset, readiness timeout, migration failure and cancellation all ended released. Only the artifact mode with a source input was exercised; existing environments, source builds and failed builds are untested. The [#50 cluster trial](mission-acceptance.md#v007-environment-provisioning) also exercised a writer paused past its deadline: the lease stayed orphaned with its cleanup hold, the orphan stayed visible after the hold lapsed, and release waited for the writer to return and a fresh inventory to be empty. No product WriterFence adapter exists, so a positive fence is untested. The state is unchanged.

## V008 — Technical reporting

Candidates: Allure, ReportPortal.

Preserve evidence provenance and distinguish simulated, inferred, verified and unknown results.

Prerequisites: canonical result/evidence records and a report access policy. Generate reports from passing, failing, skipped, intermittent, manual, simulated and inconclusive cases; include expired attachments and contradictory requirements. Acceptance requires preserved source IDs, classifications, revisions and authorization through exports/downloads. Compare report usability and integration/storage overhead without transferring canonical finding ownership to the report engine. P05; BC08/BC13/BC15.

State: untested. Evidence: none.

The first end-to-end milestone must register two unrelated synthetic applications via API/MCP, isolate their knowledge, provision and destroy environments, reproduce a learned procedure, detect seeded functional discrepancies, recover from worker loss without duplicate mutation, preserve screenshots/traces and compare two agent revisions. That milestone is not part of Phase 0. A small contract fixture tests evaluation mechanics only; it is not an agent benchmark.
