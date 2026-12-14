# Technical validation program

All eight experiments are **untested**. Each experiment needs an approved protocol, environment/revision fingerprint, negative cases, raw evidence and a decision. Passing foundation tests does not validate these candidates.

## V001 — Browser intelligence

Candidates: Pydantic AI + Playwright, Playwright Agents, Browser Use, Stagehand.

Compare completion, locator recovery, false findings and cost on identical synthetic journeys.

State: untested. Evidence: none.

## V002 — Durable orchestration

Candidates: DBOS, Temporal, Restate.

Interrupt before and after a side effect; prove recovery and reconciliation without duplicate mutations.

State: untested. Evidence: none.

## V003 — Kubernetes execution

Candidates: Native Jobs, Kueue.

Measure cancellation, quotas, worker loss, cleanup and isolation on a disposable cluster.

State: untested. Evidence: none.

## V004 — Agent evaluation

Candidates: Pydantic Evals, Promptfoo, Deterministic evaluators.

Score held-out known defects and negative cases with evaluator independence and reproducible revisions.

State: untested. Evidence: none.

## V005 — AI observability

Candidates: OpenTelemetry, Langfuse.

Correlate a mission across retries without leaking credentials, prompts or tenant payloads.

State: untested. Evidence: none.

## V006 — Knowledge storage

Candidates: PostgreSQL relationships, pgvector.

Exercise versioned claims, contradictions, temporal reconstruction and scoped retrieval.

State: untested. Evidence: none.

## V007 — Application provisioning

Candidates: Existing environments, Artifacts, Source builds.

Provision two unrelated targets, record fingerprints, seed synthetic data and prove cleanup on failure.

State: untested. Evidence: none.

## V008 — Technical reporting

Candidates: Allure, ReportPortal.

Preserve evidence provenance and distinguish simulated, inferred, verified and unknown results.

State: untested. Evidence: none.

The first end-to-end milestone must register two unrelated synthetic applications via API/MCP, isolate their knowledge, provision and destroy environments, reproduce a learned procedure, detect seeded functional discrepancies, recover from worker loss without duplicate mutation, preserve screenshots/traces and compare two agent revisions. That milestone is not part of Phase 0. A small contract fixture tests evaluation mechanics only; it is not an agent benchmark.
