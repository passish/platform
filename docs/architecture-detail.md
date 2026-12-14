# Knowledge, execution and verification contracts

These are design specifications, untested and unimplemented unless the [architecture](architecture.md) explicitly identifies a foundation artifact. Context specifications define ownership; wire schemas require compatibility review before implementation.

## Product representation

Keep organization, product, system, repository, environment, release, mission and execution identities distinct. A product can span several systems and repositories; a release identifies a collection of system revisions. Registering another product ordinarily changes data, not platform code.

The Product Model has structural, semantic, behavioral, procedural, normative, historical and evidential dimensions. Domain, navigation, state, procedure, dependency, traceability and evidence graphs are views over stable concept identities. Typed concepts and typed relationships retain scope, provenance, authority, revision and supporting evidence. Vector similarity finds candidates; it cannot establish a relationship or its authority. PostgreSQL relationships and recursive queries are the initial storage candidates, with graph projections evaluated only against actual traversal needs.

Distinguish entity definitions from temporary instances created by a mission. Canonical screen identities use route templates and semantic structure while preserving role, data, loading, empty and error states. Independent state dimensions prevent an enumeration of every possible combined state. Action contracts describe inputs, roles, preconditions, outputs, effects and reversibility; procedures describe how to execute an action through browser, API or another approved interface.

## Learning and knowledge governance

Onboarding supports autonomous, documentation-first and guided discovery. Register context and permitted identities, ingest available sources, discover structure and terminology, identify entities and workflows, reconcile claims and establish a useful initial baseline. Full understanding is not an onboarding prerequisite. Integrations are independently selectable capabilities, superseding the earlier mandatory integration ladder.

Preserve expected, observed and procedural knowledge separately. Successfully submitting a form does not establish business correctness. A requirement can be approved while its implementation is unverified. Authority is configured by subject: a contractual clause can coexist with a documented unsupported product limitation. There is no universal precedence rule that resolves every contradiction automatically.

Questions retain current interpretation, evidence, competing answers, impact, priority and optional knowledge owner. Authorized clarification creates a versioned decision, invalidates dependent expectations where appropriate and schedules verification. Unrelated work may continue while an ambiguity blocks authoritative assertions. Learning hypotheses remain hypotheses after a successful experiment; record supported scope, counterexamples and inconclusive outcomes.

Procedures support parameters, branches, repetition, role changes, asynchronous conditions, dependencies, postconditions, cleanup and recovery. Promotion proceeds through discovery, recording, parameterization, reproduction, review, automation and recurring verification. Demonstration values must be distinguished from defaults and constraints. Store independent discovery, understanding, reproducibility, automation, verification and freshness dimensions; L0–L6 maturity is a summary only.

For UI repair, retain the original failure, assertions and procedure revision. A candidate locator repair needs controlled reproduction and the original business outcome. Changed numerical expectations or missing business steps require investigation and authorized review. Semantic locators and actionability checks precede visual fallback; screenshot interpretation supplements deterministic state verification. Multiple browser contexts separate sessions but still need isolated business datasets.

## Central orchestration and recovery

BC06 owns mission objectives, plans, dependencies, completion and lifecycle. One logical orchestrator can use coordinated replicas. Product backlogs feed priority and fairness policies; the planner checks permissions, reserves budgets, acquires environments and dispatches capability-compatible work. Consider criticality, uncertainty, changes, instability, freshness, usage, waiting time, information gain and cost. Preserve exploration capacity so recurring regression cannot indefinitely starve learning. Scheduling weights and fairness guarantees require a reviewed RFC and experiments; no algorithm is accepted here.

Created → planned → queued → running is the normal path. Running work may pause, await approval, block or recover before resuming, or finish as completed, failed or cancelled. Cancellation must stop new work, reconcile in-flight operations, collect available evidence and release resources. Mission completion is distinct from a successful individual attempt or a passing business assertion.

Each external mutation records intention, target scope, operation identity, observed result and reconciliation method. After loss of a browser or worker, recover durable checkpoints, acquire a fresh session and inspect whether the operation completed. An ambiguous outcome blocks blind retry. Kubernetes replaces containers; the durable engine resumes workflow state; the application reconciles business effects. Assign one retry owner per operation, with bounded attempts and stopping conditions. Jobs and workflow recovery do not guarantee exactly-once external mutations.

## Environment and execution contract

An execution profile declares exact source/artifact references, build and dependency inputs, configuration, readiness checks, synthetic initialization, reset capabilities, approved commands, simulations, evidence collection, resources and cleanup. Automatic profile discovery produces a reviewable proposal before execution. Prefer release artifacts when applicable to avoid testing a different build; retain source builds, existing targets and preview providers as separate capabilities.

Environment capabilities E0–E4 describe existing connection, resettable target, artifact provisioning, source build and comparative execution. A lease records ownership and expiry. Readiness is an observable application condition, not a running container. Cleanup applies on failure and cancellation as well as success; orphan reconciliation must be observable. Hostile builds need dedicated isolation and no control-plane credentials. Namespaces, quotas and NetworkPolicy contribute controls without proving strong isolation alone.

Record repository and system revisions, artifact digest and provenance, profile/configuration/migration/dataset revisions, simulated dependencies, browser engine/version, procedure/scenario/assertion/generator/reference-model revisions, and agent/model/instruction/tool/provider versions. Missing fingerprint fields stay unknown. Differential runs need comparable datasets and configuration; a baseline difference is evidence, not proof that the older output was correct. Historical reproduction depends on retained compatible inputs.

## Independent testing and evaluation

Use deterministic examples for approved known outcomes; property tests generate and shrink inputs, stateful tests generate legal sequences, and model-based tests exercise reviewed transition models. Keep valid generators separate from invalid-input tests. A resettable starting state is required for every generated example and shrink replay. Persist minimal failures with generator, seed, scenario and expectation revisions beyond the runner's local example cache. Promote confirmed defects to explicit regression examples after review.

Source code informs boundaries and scenarios, not authoritative expected results. Code coverage requires instrumentation; reading tests or branches cannot establish execution coverage. Distinguish application defects, automation failures, infrastructure faults, data contamination, changed requirements and inconclusive observations. Retries preserve intermittent failures. Coverage exposes catalog, denominator, role/state/configuration/revision scope, freshness, collection method and evidence; unknown is distinct from zero and not applicable.

Advanced methods include reviewed metamorphic relationships, pairwise/higher-order combinations with explicit high-risk cases, controlled functional mutations, application-clock simulation, migration consistency, asynchronous completion, cross-system lineage, generated documents, localization, mobile and AI application evaluation. Browser time cannot simulate server time. Simulators do not prove real provider compatibility. Performance workloads require bounded approved environments.

BC09 governs independent reference applications, held-out defects and negative cases, expectations and scorers. Evaluated agents cannot edit these assets. Compare deterministic, AI-every-step and hybrid browser strategies under matching journeys and budgets. Record detection and missed defects, false findings, reproduction, explanation accuracy, evidence quality, interventions, cost and model calls. Score repeated configurations and report denominators and uncertainty; a tiny mechanics fixture is not a benchmark. Product-learning and platform-improvement cycles remain separate, with review before changing authoritative criteria.

## Evidence, history and retrieval

Keep transactional state, append-only product history and durable workflow checkpoints distinct. Full event sourcing and a dedicated broker are deferred. Application transactions write domain state and an outbox; idempotent inbox consumers support duplicate delivery and replay. No transaction spans model/browser/network calls. Events carry ID, type, schema version, organization/product/mission/execution, correlation/causation and occurred/effective/recorded time as relevant.

Stable identities have immutable revisions. Effective time records applicability; recorded time records when knowledge arrived. Historical queries distinguish what was believed then from what is now known about then. Corrections append history rather than erasing observations. Evidence metadata records checksums, type, scope, redaction and retention. Keep deletion/expiration metadata where permitted; distinguish expired evidence from absent capture. Retention for routine success, failed runs, confirmed defects and referenced baselines is configurable; exact periods remain open. Database and artifact restore must be tested together.

Route counts and statuses through structured queries, dependencies through graph traversal, document discovery through semantic retrieval and historical questions through temporal queries. Answers cite applicable revisions and evidence, separating approved, observed, inferred, disputed, unknown, superseded and stale material. Only explicitly reviewed generic expertise may cross product boundaries.

## Interface and source contracts

REST, CLI, web, MCP and webhooks call the same authorized application services. MCP tools, resources and prompts expose role-appropriate capability subsets, with Apps/subscriptions/progress only in compatible clients. Persist mission and conversation IDs across disconnections; ordinary status queries remain available. Direct queries avoid inference. Large traces, videos and documents use authorized artifact references. Transport/client compatibility remains untested.

Source ingestion covers requirements, decisions, documentation, code/tests/schema/migrations, Git reviews, delivery artifacts, telemetry, aggregate usage, design/Storybook, support feedback and authorized demonstrations. Snapshots retain immutable source revisions and permitted excerpts. Incremental indexing refreshes changed symbols and invalidates affected mappings. Deployment-to-source reconciliation precedes implementation claims. Feedback and commit messages do not automatically become approved requirements. Raw customer sessions, secrets and unrestricted production data are unnecessary defaults.

The nine [UI workspaces](ui.md) accompany capability delivery. Product, execution, knowledge, operations and evaluation dashboard perspectives share scoped context. Show objectives, elapsed time and remaining budget for open-ended work; percentages require known totals. Graphs need accessible text and table alternatives. Product, organization and platform administration privileges apply server-side, including search, exports, saved views and shared investigations.

## Agent context, memory and resource policy

A shared runtime receives a scoped product/system identity, mission objective, relevant knowledge and procedures, approved rules, permitted tools, execution policy, budget and prior results. Product analyst, explorer, tester, investigator, UX reviewer, repository analyst, curator, reporter, critic, evaluator and researcher are capabilities; they do not imply eleven permanent processes. Begin with specialized modes and separate agents only where independent review, parallel work or evaluation evidence justifies them. An independent critic challenges unsupported conclusions; the evaluator must remain outside the evaluated agent's control.

Route models by task complexity, reasoning and visual needs, measured historical effectiveness, latency, budget, data policy and provider availability. Fallback must preserve the approved data boundary and record the changed model; availability alone cannot authorize exporting restricted context. Deterministic queries should retrieve stored facts without unnecessary inference.

Memory includes product concepts/rules/decisions, executable procedures, execution/mutation history, findings and recurrence, coverage and unexplored behavior, pending work/questions, and evaluation history. The early five-category description was expanded as operations and evaluation became first-class capabilities. Global expertise, organization knowledge, product knowledge, system knowledge, environment observations and mission evidence have distinct scopes. Reuse requires explicit approval; inheritance never grants access to another product's evidence.

BC16 accounts for organization, product and mission budgets, token/model consumption, compute, browser concurrency, deadlines, retries, environment lifetime, evidence retention and storage. Reservation, actual consumption and released capacity are distinct. A failed operation may still consume resources; cancellation must reconcile reservations. Cost accounting is operational governance, with commercial billing excluded. Numerical limits, estimation error and reservation concurrency rules require delivery-time review.

## Source catalog and assertion boundaries

| Source family | Permitted contribution and limit |
|---|---|
| Business intent | Requirements, contracts, specifications and approved decisions inform expected behavior; authority is scoped by subject. |
| Documentation and organizational knowledge | Markdown, manuals, PDFs, approved meeting records and demonstrations supply candidate claims with source revisions; an explanation does not automatically approve a rule. |
| Work management | Issues, feature requests and delivery discussions identify intent and reported defects; closure alone does not establish verification. |
| Implementation and delivery | Repositories, schemas, tests, CI, artifacts and deployment metadata establish implementation/provenance; compare indexed and deployed revisions explicitly. |
| Runtime and usage | UI/API observations, logs, traces, metrics and aggregated funnels inform investigation; sanitize and minimize collected data. |
| Design and support | Design systems, component catalogs, support tickets and approved feedback identify conventions and friction; verify access and avoid raw customer records. |
| Quality and external obligations | Coverage reports, previous findings, provider specifications, standards and approved policy references contribute scoped evidence; applicability and freshness require review. |

Universal assertion candidates address general behavior such as persisted data surviving refresh. Declarative domain assertions express reviewed relationships over observed facts. Specialized executable assertions use independently reviewed reference calculations through approved extensions. Even a seemingly universal assertion needs applicability conditions: a transient form is not necessarily required to persist. Keep assertion identity and revision separate from the procedure that acquires its inputs. Repository-derived generators can explore implementation boundaries without copying implementation calculations into the oracle.

## Finding lifecycle and evidence retention

A normal finding progresses through discovered, investigating, reproduced, confirmed, reported, fix available, retesting, verified and closed. Duplicate, inconclusive, rejected, reopened and accepted limitation are explicit alternative outcomes. Confirmation requires reviewed evidence of an applicable expected-versus-observed discrepancy. A proposed fix is not verification; retesting must identify the tested fix revision and conditions. Recurrence reopens the relevant history rather than overwriting the earlier result.

Retain priority, business impact, classification, product/systems, environment fingerprint, preconditions, reproduction procedure, expected result and its source, observed result, evidence, reproducibility, first observed and last known working revisions, related issues/requirements and regression verification state. Unknown revision bounds remain unknown. Evidence annotations supplement immutable originals, with redaction/access policy enforced at retrieval and export.

Store artifact metadata and references in PostgreSQL; screenshots, recordings, traces, documents, exports, visual baselines and reports use the evidence storage port. Separate evidence, baselines, reports and source documents by policy and access scope. A local persistent filesystem supports a small single-host installation; shared workers motivate S3-compatible storage, with RustFS preferred but untested and SeaweedFS retained as an alternative. Storage consoles administer storage rather than platform business state.

Retention is configurable by artifact purpose and outcome: successful-run video may be discarded, failed-run traces retained, confirmed-defect evidence kept through resolution and a reviewed follow-up period, and baselines retained while referenced. These are policy options, not accepted fixed durations. Deletion must expose missing historical evidence and respect legal/privacy constraints; database backup alone cannot restore referenced objects. Verify joint restore and access controls before claiming disaster recovery.
