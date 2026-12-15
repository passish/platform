# Product definition

Passish is designed as a standalone, self-hosted, Kubernetes-first autonomous software quality and product intelligence platform. One logical orchestrator coordinates multiple independent products and distributed workers. The core contains no application-specific business logic and requires neither source access nor an active workstation to discover an authorized application.

## Assets and evidence

Five durable assets outlive individual models and providers: the Product Model, procedural memory, repository intelligence, historical ledger and independent evaluation corpus. The Product Model describes structure, semantics, behavior, procedures, normative expectations, history and evidence. It connects decisions to requirements, rules, capabilities, workflows, assertions, executions and artifacts.

Approved requirements determine correctness. Repository code explains implementation; observed behavior supplies evidence. An earlier revision is comparative evidence, not an oracle. A failing test cannot silently rewrite its own expectation. Approved, documented, observed, inferred, disputed, unknown and superseded claims retain provenance and revision history.

## Scope and operation

Organization → product → systems → repositories, environments and releases defines ownership. Missions own objectives; executions are attempts performed by capability-based workers. Product-specific knowledge stays isolated. Sharing approved organization knowledge and cross-product workflows requires explicit authorization.

Onboarding may be autonomous, documentation-first or guided. Browser discovery combines semantic and visual observations, progressively promoting exploratory journeys into reproducible procedures with reviewed assertions, cleanup and compatibility metadata. Human teaching, approval, takeover and handback remain explicit.

Verification includes deterministic, exploratory, property-based, model-based, differential, metamorphic, mutation, accessibility, localization, document, mobile, performance and AI application testing. Measured, inferred and unknown coverage stay separate across requirements, rules, roles, actions, state transitions and configurations.

The platform should support disposable environments, synthetic datasets, artifact provenance, service simulation, recovery and revision comparison. Every execution records application, build, environment, dataset, procedure, assertion, model and instruction revisions. Effective time and recorded time remain distinct.

Findings carry expectations and their authority, observations, reproduction steps, revisions, impact, evidence, uncertainty and regression status. Reports expose critical gaps and freshness rather than hiding them in an arbitrary composite score. Organizational services include approved documentation, support, training, demos and impact analysis; no commercial billing is planned.

## Technology direction

Python, FastAPI, Pydantic, Svelte, TypeScript, Vite and Bun supply this foundation. Pydantic AI/Evals, Dapr Workflow (first V002 trial), SQLAlchemy/Alembic, PostgreSQL/pgvector, S3-compatible evidence storage, Playwright, Hypothesis, Allure, WireMock, Pact, OpenTelemetry, Prometheus and Grafana remain candidates for their corresponding future capabilities. RustFS is a storage candidate, with filesystem development support to evaluate. kind, Kueue, KEDA, CloudNativePG and Argo remain optional infrastructure candidates. No commercial control plane or proprietary hosted service is mandatory.

Integrations sit behind repository, documentation, issue, telemetry, build, deployment, model, simulation and storage provider contracts. REST, MCP, CLI and the web application must use shared authorization and application services. MCP is both an inbound interface and an outbound integration candidate; neither is implemented in Phase 0.

The initial end-to-end milestone uses two unrelated synthetic applications: commerce and an approval workflow. A real-world target follows separately. No private target identity or data belongs in this repository. Success metrics require measured baselines; no detection, reliability, cost or performance targets have been established.

[Dependency freedom](adr/0024-dependency-freedom.md) governs adoption and upgrades. Candidate listings do not establish eligibility.
