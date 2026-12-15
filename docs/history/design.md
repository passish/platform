# Design history, 0.01–0.26

Design revisions describe changes in intent, not software releases. Early records use `0.1` through `0.9`; this index displays them as `0.01` through `0.09` to distinguish them from `0.10`. This is a presentation crosswalk, not evidence that separate zero-padded originals existed. Earlier unnumbered proposals are summarized below. No missing ledger entry has been reconstructed as a historical fact.

| Revision | Design change | Preserved identifiers and disposition |
|---|---|---|
| 0.01 | Persistent autonomous QA, evidence, web and MCP; broader organizational opportunities | D001–D019, O001–O020; implementation unstarted |
| 0.02 | Consolidated layers, product model, independent expectations and organizational use cases | Same IDs; expanded description rather than new acceptance |
| 0.03 | Guided, autonomous and documentation-first onboarding; questions and learning | O021–O028; authority distinct from observation |
| 0.04 | Semantic and visual browser interaction, versioned procedures, human teaching | O029–O036; benchmark and promotion remain untested |
| 0.05 | Seven knowledge dimensions, typed graphs, action contracts and temporal models | O037–O044; independent maturity dimensions refine summary levels |
| 0.06 | Application onboarding becomes data; independent optional extensions | D020–D022, O045–O052; product modules in core superseded |
| 0.07 | Optional repository intelligence and hybrid testing | D023–D028, O053–O064; source is implementation evidence, not the oracle |
| 0.08 | Environment Manager, existing/artifact/source targets and richer sources | D029–D036, O065–O080; execution and reading have separate authorization |
| 0.09 | One logical orchestrator for many products and systems | D037–D043, O081–O090; logical centralization permits coordinated replicas |
| 0.10 | Kubernetes workload mapping and distributed execution | D044–D050, O091–O100; namespaces do not establish hostile-workload isolation |
| 0.11 | Evaluate the tester; advanced verification and economics | O101–O116; proposals at this point |
| 0.12 | First 116 opportunities accepted; evaluation foundational | D051–D052; D051 later superseded by expanded D063 |
| 0.13 | Research, governance, collaboration and advanced testing proposals | O117–O156; still proposals at this revision |
| 0.14 | Capability reconciliation, research and 18 context boundaries | D053–D062, BC01–BC18, eight experiments; Testkube investigation proposed |
| 0.15 | Native Kubernetes first, community and open-source preference | D063–D072; O117–O156 accepted; D059 superseded |
| 0.16 | Project remains open source; billing removed | D073–D079; O090 becomes organization isolation |
| 0.17 | Libre direction; AGPL recommended | D080–D084; no invented continuous ledger numbering |
| 0.18 | MIT/Apache/AGPL comparison; permissive core recommended temporarily | Recommendation only; later mixed licensing takes precedence |
| 0.19 | Anti-hosting source-available licensing explored | D085–D087; interim restriction and ELv2 later superseded |
| 0.20 | Open-source requirement reaffirmed | Anti-SaaS restriction conflicts with that requirement; AGPL proposed |
| 0.21 | Mixed licensing accepted | D079/D087; later clarification fixes core at AGPL-3.0-only |
| 0.22 | Consolidated baseline, roadmap and unresolved questions | 156 opportunities, 87 decisions; detailed orchestration still open |
| 0.23 | Unified web and optional maintenance console proposed | D088–D096, O157–O170 |
| 0.24 | Unified application and all 170 opportunities accepted | Nine workspaces; UI starts with foundation; console deferred |
| 0.25 | GitHub organization, docs as code, ADR/RFC and traceability accepted | D097–D115; no obligation to create 170 delivery tickets |
| 0.26 | Reconcile engineering documentation with merged foundation and owner decisions | Svelte/Skeleton/Tailwind/Bun, lean tagged CI, Zensical and lifecycle stewardship |

Before numbered discovery, a workstation-hosted bot, Temporal, a local evidence volume, MinIO and a separate CRUD administration UI were considered. Standalone operation superseded workstation dependence. DBOS became a preferred durable-engine candidate, never a validated implementation. A storage port retained the filesystem option while S3-compatible candidates were investigated. Kubernetes-first superseded Compose as the reference execution direction. SQLAdmin was removed; Starlette-Admin remains an optional deferred maintenance candidate.

The engineering foundation was delivered in [PR #7](https://github.com/passish/platform/pull/7); [PR #8](https://github.com/passish/platform/pull/8) superseded React/npm and earlier component-library proposals with Svelte, Bun and Skeleton. Preserve [ADR 0001](../adr/0001-foundation.md) and [ADR 0002](../adr/0002-svelte-bun.md) as implementation history, rather than renumbering them to match D001/D002.

## Limits and unresolved design

This history preserves design changes rather than claiming perfect recovery of every argument. No measured performance or stakeholder-value baseline exists. Detailed scheduling weights, lease/concurrency policy, retention periods, provider selection, authoritative model schemas and extension trust policy remain design work. At the 0.26 baseline all eight validations were untested. The historical 36-question register included naming and licensing questions now resolved; planning algorithms, specialization, model selection, retention, sensitive evidence handling, operating costs and runtime compatibility still require decisions. A conceptual graph or workflow diagram does not settle those questions.

[Q01–Q36](questions.md) retains individual questions and reconciled positions. Earlier capability groups and implementation horizons were planning views, superseded by the context matrix and P00–P10 sequence without deleting opportunity identities. Historical illustrative measurements, schedules and budgets are not performance promises.

## Continuation after the 0.26 baseline

The [registration acceptance](../registration-acceptance.md) records the first integrated shop and booking flow. [ADR 0025](../adr/0025-bun-runtime.md) records Bun as the installed runtime and retained Vitest coverage. Track late timer errors independently in [#39](https://github.com/passish/platform/issues/39).

[ADR 0023](../adr/0023-mission-policy.md) combines explicit missions and opt-in stewardship. [ADR 0024](../adr/0024-dependency-freedom.md) sets the community and offline criteria. [ADR 0026](../adr/0026-orchestration-runtime.md) limits upstream Dapr to an optional development integration. The [evidence and delivery record](../mission-delivery.md) separates historical custom builds, official runs and remaining work. V002 is in progress. The other seven validation protocols remain untested. The historical IDs and earlier alternatives remain searchable.
