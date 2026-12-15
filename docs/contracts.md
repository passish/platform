# Proposed interface and event contracts

These are illustrative design contracts, not implemented endpoints or final wire schemas. Review versioning, authorization and compatibility when implementing the owning context. The current implemented API remains the public liveness endpoint described in [development](development.md).

The first delivery slice has concrete proposed v1 DTOs and errors in [RFC 0001](milestone-registration.md); it remains subject to review before persistence.

## Shared use cases and capability catalog

All entry adapters invoke the same authorized application services. Tools are grouped by permission and task to avoid presenting every operation to every client. Read-only projections do not need model inference. A reasoning request carries explicit cost and data-handling policy.

| Capability / owner | Representative operations | Authority and evidence |
|---|---|---|
| Registration / BC01 | list/register products; get systems, repositories and environments | Authorized organization/product scope; registration does not grant execution |
| Agent conversation / BC18 | ask agent, continue conversation, provide feedback, get open questions | Persist conversation identity; feedback is candidate knowledge |
| Missions / BC06 | create/list/get/update, progress/timeline, pause/resume/cancel/retry | Distinct create/read/control grants; recheck changed plan revision |
| Findings / BC08 | search/list/get, evidence/history, reproduce, verify fix, propose external issue | Reproduction is work; external publication has separate approval |
| Verification / BC07 | list/inspect scenarios, run test/suite/regression/property/exploration | Only approved scope/expectations; return persisted execution identity |
| Coverage / BC08 | flow/role/configuration coverage, gaps, compare and suggest tests | Explicit catalog, denominator, method, revision and freshness |
| Product Model / BC02 | concept/relationship/dependency queries, navigation/lifecycle/action contract, execution path | Normative, observed and procedural dimensions stay separate |
| Learning / BC04 | start discovery, progress, hypotheses, experiments, exploration backlog and maturity | Unknown/inferred results cannot become authoritative approval |
| Procedures / BC05 | list/get/execute, demonstration, revision proposal and export | Preconditions, effects, cleanup, recovery and compatibility accompany definitions |
| Knowledge / BC03 | rules, decisions, contradictions, clarification answers, traceability | Approved answer requires authority; effective and recorded time preserved |
| Repository / BC10 | architecture, symbols, implementation mappings, existing tests, PR impact and deployed revision | Reading differs from execution; static analysis differs from measured coverage |
| Releases / BC08 | compare, regressions, behavioral changes, first failure and last known good, readiness | Earliest observed is not proven first occurrence without comparable evidence |
| Reports / BC15 | generate/list/get, daily digest, quality/economic/UX/domain assessments | Scope, uncertainty, source revisions and permitted recipients |
| History / BC13 | ledger query, event/timeline, mutations, screenshot/trace/recording references | Authorized artifact downloads; large binaries stay out of routine model context |
| Organizational / BC15 | guides, training, support reproduction, demos, simulations and capability explanation | Review drafts; disclose unsupported simulation clauses and unverified capabilities |
| Evaluation / BC09 | benchmark run, compare agent/model/instruction versions and historical scores | Independently governed scorer/corpus, immutable configuration fingerprints |
| Operations / BC12/BC16 | health, queues, workers, resources, AI usage, schedules and policy inspection | Process health differs from readiness/completion; edits require separate grants |
| Administration / BC17/BC18 | configure permitted settings, approvals and session takeover/handback | Product/organization/platform scopes; audit actor, client, target, result and approval |

MCP supports tools, resources and reusable prompts such as release readiness, investigation, feature exploration and coverage review. Apps and subscriptions are optional client capabilities; structured/text fallback and explicit status queries must work without them. Request progress describes an active request; persisted mission progress survives disconnection. Resource identifiers such as `qa://products/{product}/missions/{mission}/progress` are proposed stable references, not bearer authorization. Streamable HTTP is the remote candidate; stdio is an optional local adapter. Transport sessions do not own mission lifetime.

## Mission request and response

```json
{
  "product_id": "synthetic-commerce",
  "environment": "disposable",
  "type": "investigation",
  "objective": "Compare checkout totals against approved rules",
  "required_capabilities": ["browser.chromium", "evidence.trace"],
  "constraints": {"synthetic_data_only": true},
  "completion": ["assertions_evaluated", "evidence_collected"]
}
```

The authorized context supplies organization ownership and effective permissions; request-body IDs alone are insufficient. Return a persisted mission ID, state, progress reference and relevant review requirements. Unknown workload totals omit percentage completion. Retries reference the original mission, plan and operation identities rather than duplicating an unobserved mutation. Invalid preconditions, unavailable capabilities, budget exhaustion, denied permission and unresolved expected outcomes need distinct reviewable outcomes before execution.

## Integration event envelope

```json
{
  "event_id": "synthetic-event-001",
  "event_type": "verification.assertion_failed",
  "schema_version": 1,
  "organization_id": "synthetic-org",
  "product_id": "synthetic-commerce",
  "mission_id": "synthetic-mission-001",
  "execution_id": "synthetic-attempt-002",
  "correlation_id": "synthetic-request-001",
  "causation_id": "synthetic-event-previous",
  "occurred_at": "2026-01-01T10:00:00Z",
  "recorded_at": "2026-01-01T10:00:01Z",
  "payload": {
    "scenario_revision": "scenario-3",
    "assertion_revision": "assertion-2",
    "evidence_ids": ["synthetic-evidence-001"]
  }
}
```

Effective time applies to rules and facts when it differs from occurrence/recording. Each producer owns its contract: registry registration, source revision availability, implementation change, rule approval/conflict, capability discovery, procedure verification, mission planning, reservation, readiness, attempt completion, assertion failure, finding confirmation and evaluation regression. Duplicate delivery is expected; consumers use idempotent inboxes and preserve correlation. State and outbox write atomically, publishing after commit. Additive versus breaking changes and replay behavior require compatibility tests; these examples do not freeze payload version 1 for implementation.

## Source synchronization and execution profiles

Connectors retain external reference, immutable revision/snapshot, permitted excerpt, sync checkpoint, freshness and deletion/error state. Read and write permissions are independent. Sources may supply intent, implementation, delivery, runtime observations, aggregate usage or human feedback; no single source is authoritative for every question.

An environment provider supports provision, wait-ready, initialize-data, reset, collect-evidence and destroy. Profile revisions declare artifacts/source, runtime dependencies, configuration, approved commands, simulations, deadlines/resources and cleanup. Automatic discovery proposes a profile for review. Readiness timeouts, partial provisioning, lost leases, expired credentials and unsuccessful cleanup remain explicit states with evidence. Provider adapters translate these contracts; product-specific business meaning stays in scoped data or reviewed independent extensions.

[Context ownership](contexts/index.md) · [Detailed design](architecture-detail.md) · [Traceability](traceability.md)
