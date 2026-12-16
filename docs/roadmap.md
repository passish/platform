# Roadmap

Eleven phases preserve the discovery sequence. These are scope descriptions, not deadlines or completed delivery claims. The first local multi-product registration workflow passed independent acceptance. Broader product opportunities still require validation. UI delivery begins in the foundation and follows each subsequent capability.

## Cross-cutting API requirements

Adopt [typed UUIDs and HTTP Problem Details](adr/index.md#typed-uuids-and-http-problem-details) across product APIs and SDKs. Send IDs with type prefixes through the API, use distinct UUID wrappers in application and domain code, and store raw UUIDs in the database. Use [explicit, type-safe mappers](adr/index.md#explicit-type-safe-mappers) wherever data changes representation between layers. Verify conversions with static type checks and boundary tests. Plan a compatible migration for clients that use bare UUIDs or the current error envelope.

## P00 — Phase 0: Engineering foundation

Reproducible contributor setup, licensing boundaries, workspaces, CI, docs and infrastructure skeleton.

Dependencies: none. Deliver the contribution path, curated design records, reproducible locks, shell, local API and infrastructure definitions. Acceptance: a clean contributor setup runs the documented checks and can locate requirements, decisions and pending work. Evidence: commit SHA, frozen-install/check logs, rendered docs and local API/shell observations. Existing scaffold evidence does not complete reference applications, evaluation corpus, live cluster or release licensing work.

[#33](https://github.com/passish/platform/issues/33) and [PR #35](https://github.com/passish/platform/pull/35) make Bun the only installed frontend runtime under the accepted [ADR 0025](adr/0025-bun-runtime.md). Contributors and CI no longer install Node.js. [#37](https://github.com/passish/platform/issues/37) re-evaluated `bun test` and kept Vitest, because Bun does not apply plugin source maps to Svelte code. Under [#39](https://github.com/passish/platform/issues/39), the web test setup waits for pending timers, so a timer that throws after the last test of a file fails the run instead of passing. [#55](https://github.com/passish/platform/issues/55) extends this to `setImmediate` and to timers imported from the timers module. Timers from modules that the runtime loads directly are still untracked. [#59](https://github.com/passish/platform/issues/59) records them with regression probes and stays open. The owner accepted this as a backlog limitation and removed the [#60](https://github.com/passish/platform/issues/60) draining-forks experiment, with no substitute workaround. Bun stays the default runtime with Vitest and ESLint, and Bun-native replacements are no longer a goal.

## P01 — Phase 1: Platform kernel

Milestone 1 delivery: [#14](https://github.com/passish/platform/issues/14). [RFC 0001](milestone-registration.md) specifies the review gate, dependency graph and independent acceptance plan. [#5](https://github.com/passish/platform/issues/5) provides contracts; #15/#16/#17 provide backend, UI and integrated evidence. The owner accepted RFC 0001 after #20 review. Backend #15 implements the [scoped registry slice](registry-development.md); [independent local acceptance](registration-acceptance.md) closed #17 and #14 in [PR #24](https://github.com/passish/platform/pull/24).

Register two unrelated products through API and MCP with persisted ownership, contracts and history.

Dependencies: P00 and reviewed BC01/BC03/BC13/BC17 contracts. Deliver organization/product/system registration, persistence, scoped history, evidence metadata and interface DTOs. Acceptance: both unrelated products register without code changes; duplicate, unauthorized and stale-revision requests have defined outcomes. Evidence: independent API/MCP contract tests, isolation negative cases and persisted event/provenance samples. An in-memory contract example alone cannot satisfy persistence acceptance.

## P02 — Phase 2: Execution infrastructure

[Milestone 2](https://github.com/passish/platform/milestone/3) starts with [#10](https://github.com/passish/platform/issues/10). [ADR 0023](adr/0023-mission-policy.md) accepts explicit missions and continuous product policies. Apply [ADR 0024](adr/0024-dependency-freedom.md) to every foundational dependency. Follow the [delivery sequence](mission-delivery.md) and [RFC 0002](mission-orchestration.md). [ADR 0026](adr/0026-orchestration-runtime.md) selects official Dapr Workflow for isolated development after the [technology comparison](adr/orchestration-comparison.md). Deliver deterministic execution, scoped UI controls, REST/MCP parity and independent two-product acceptance before live agent evaluation.

[First V002 evidence](dapr-v002.md) supports further evaluation. The [settlement follow-up](dapr-settlement.md) tested duplicate completion, termination and pre-submit takeover. The [takeover trial](dapr-takeover.md) exercised overlapping mission IDs and worker loss during submission with two other workers live.

[Single-node operations](dapr-operations.md) verified timer recovery with a coordinated PostgreSQL and scheduler restore. A PostgreSQL-only restore failed. Continue with official upstream releases only. Test sustained load, node loss and restoration to a fresh cluster. Kubernetes execution and provisioning remain separate validation exercises.

[Build isolation](dapr-build.md) addresses one dependency question. The [Linux trial](dapr-linux.md) covers a single patched arm64 build. The [control-plane review](dapr-licenses.md) identified 18 notice files across the three components. The [patched candidate trials](dapr-candidate.md) covered settlement, takeover and isolated IPv4 measurement on one host. Resolve attribution, source availability, artifact provenance and deployment recovery before mandatory adoption.

Concurrent isolated executions, recovery, cleanup and budgets without duplicated mutations.

[ADR 0027](adr/0027-native-jobs.md) selects native Kubernetes Jobs for [#49](https://github.com/passish/platform/issues/49). Defer an additional admission controller until measured contention justifies one.

Dependencies: P01, V002/V003/V007 protocols and reviewed execution/profile permissions. Deliver Jobs, worker registration, environment leases, fingerprints, recovery and budget reservations. Acceptance: concurrent products keep datasets and credentials separate; interruption after submit reconciles actual outcome; failure/cancellation cleanup is confirmed. Evidence: disposable-cluster records, intention/outcome history, duplicate-delivery cases, orphan reconciliation and quota tests. Helm rendering is preparatory evidence only.

## P03 — Phase 3: Agent and evaluation foundation

Compare agent configurations using independent benchmark expectations and recorded results.

Dependencies: P01; isolated execution from P02 for live evaluations; V001/V004/V005. Deliver permitted tools, structured observations, corpus/negative cases, scorers and agent/instruction versions. Acceptance: two agent configurations run comparable cases while neither can modify expected results; report false findings, misses, reproduction, intervention and cost. Evidence: raw runs, scorer revision, model/tool/seed fingerprints and reproducible comparison. No performance threshold is invented before baseline measurement.

The [P03 comparison](https://github.com/passish/platform/issues/80) is complete for the synthetic fixtures. [Independent acceptance](p03-acceptance.md) compared two local prompts with a scripted reference. The [four-configuration evaluation](p03-holdout.md) preserved the interrupted hosted run and reported the separate follow-up. Hosted repeatability spans two sessions. The experiment leaves [ADR 0029](adr/0029-agent-evaluation.md) proposed and V001, V004 and V005 in progress.

For P04, distinguish a model report from a verified state change. Test changed labels on unfamiliar workflows and retain the original failure before trying a repair. Keep missing evidence and unresolved requirements explicit.

## P04 — Phase 4: Autonomous learning

Learn and reproduce workflows on unfamiliar synthetic reference applications.

Dependencies: P03, governed claims and V006. Deliver canonical screens, typed Product Model, questions, competing hypotheses, procedure promotion and maturity projections. Acceptance: learned workflows repeat on fresh data; observations remain distinct from requirements; a changed locator retains original failures and unchanged assertions. Evidence: demonstration/replay histories, contradictory-source cases, model revisions and controlled repair results.

The [operator edit experiment](p04-operator-edit.md) binds the full plan before replay. Use `SnapshotReplay` and `SnapshotGate` together to reject changed defaults and keep assisted runs out of autonomous repair evidence. Earlier entry points remain available for reproducing prior results.

[Milestone 4](https://github.com/passish/platform/milestone/5) is in progress. Start with the [governed learning contract](adr/0030-governed-learning.md) in [#9](https://github.com/passish/platform/issues/9). Track [storage validation and evidence](p04-storage.md), [product discovery and its scoring limits](p04-discovery.md), [procedure replay and its failed label check](p04-replay.md#results) and [independent acceptance](https://github.com/passish/platform/issues/112) separately.

**Acceptance remains open.** The [first trial](p04-acceptance.md) exposed an evaluator setup defect. The [corrected trial](p04-acceptance-trial-2.md) passed 54 of 71 cases. All nine fresh replays passed, but four invalid repair promotions went through. [#119](https://github.com/passish/platform/issues/119) adds [checks for reproduction roles and reviewer grants](p04-promotion.md). [#120](https://github.com/passish/platform/issues/120) records [public clarification checks](p04-clarification.md). Both synthetic applications paused dependent work before any target call.

The [decision expiry experiment](p04-decision-expiry.md) paused dependent work at the expiry tick and kept unrelated work available. The [combined replay experiment](p04-governed-replay.md) held dependent work during disputes and after expiry on both synthetic targets. The original timeline check failed. A separate follow-up verified two timelines after that failure was known. Independent acceptance remains open.

[#121](https://github.com/passish/platform/issues/121) records [interruptions, interventions, fresh starting data and regressions hidden by changed labels](p04-resilient-replay.md). The [combined replay and promotion checks](p04-integration.md) exclude assisted runs from autonomous evidence. The [first public rehearsal](p04-integration.md#first-public-rehearsal) stopped before scoring. The [bounded numeric search](p04-numeric-discovery.md) reached the missing reservation relationships on the public case. Validate its limits and the corrected evaluator under a new protocol before testing fresh cases.

## P05 — Phase 5: Quality intelligence

Reproduce known functional defects and preserve real regressions and independent expectations.

Dependencies: P02–P04 and V008. Deliver finding lifecycle, assertion execution, coverage catalogs, comparisons, intermittent-failure classification and release-policy evaluation. Acceptance: seeded failures and negative cases are classified with reproduction evidence; a passing retry cannot erase a failure; missing evidence remains review/inconclusive as configured. Evidence: held-out case results, denominators, finding transitions and human review of expected outcomes.

## P06 — Phase 6: Web experience and collaboration

Complete unified workspaces, live monitoring, graphs and accessible collaboration; UI starts in Phase 0.

Dependencies: each workspace follows its corresponding application use cases, with BC17 enforcement before privileged controls. Deliver all nine workspaces, scoped dashboards, evidence/graph views, chat, approval and takeover flows. Acceptance: keyboard and assistive-technology journeys cover loading/empty/error states; search/sharing/export enforce access; takeover has one active controller; disconnected monitoring resumes from persisted state. Evidence: component/browser checks, manual keyboard/contrast/screen-reader records and scoped interface contracts. Browser percentages require known totals.

## P07 — Phase 7: Repository and integration intelligence

Incremental indexing, source mapping, provenance, impact and telemetry integrations.

Dependencies: P01, P04/P05 projections, approved source permissions and V005. Deliver repository/documentation providers, existing-test inventory, deployment mapping and affected-test plans. Acceptance: a changed revision refreshes affected symbols and mappings; static analysis never claims measured coverage; repository reading cannot execute builds. Evidence: immutable source references, incremental/full comparison, deployed-versus-indexed mismatch cases and redacted telemetry correlation.

## P08 — Phase 8: Advanced verification

Model-based, combinatorial, differential and mutation testing, synthetic data and contracts.

Dependencies: approved assertions and isolated execution from P02/P05; compatible providers selected per method. Deliver reviewed transition models, interaction-strength definitions, clock controls, migration scenarios, lineage/document/mobile/AI tests and simulations. Acceptance: invalid combinations are excluded explicitly; generated cases reset before shrinking; baseline differences use independent oracles; native device and real provider claims require their own evidence. Evidence: seeds, generators, minimal failures, mutation classification, contract results and method-specific limitations.

## P09 — Phase 9: Organizational intelligence

Evidence-backed documentation, support, training, simulation and portfolio intelligence.

Dependencies: governed Product Model, quality/evidence history and explicit sharing permissions from P04–P07. Deliver reviewed guides, synthetic demonstrations, support/research workflows, briefings, portable knowledge and counterfactual analysis. Acceptance: each output states applicable revision, assumptions and unresolved gaps; outdated guides are marked; simulations cannot approve product changes. Evidence: source-linked outputs, freshness/permission negative cases and stakeholder review; value hypotheses remain unvalidated without actual feedback.

## P10 — Phase 10: Scale and ecosystem

Distributed clusters, measured autoscaling, extensions and optional operator.

Dependencies: measured workloads and operational limits from prior phases, provider trust policy and recovery evidence. Deliver justified admission/scaling, remote worker authorization, reviewed extension distribution and multi-organization administration. Acceptance: a remote cluster gets only scoped capabilities; scale-down preserves reconciliation; restores verify database and evidence together. Evidence: load/admission/cancellation records, cross-organization negative cases and restore drills. The operator stays deferred until standard-resource management demonstrates a concrete shortcoming; no scale claim follows from a diagram.

## Independent registration acceptance

[Scoped local evidence](registration-acceptance.md) records the merged two-product workflow for #17/#14. Broader opportunity validation and V003 remain unchanged; the scoped acceptance issues closed with #24.
