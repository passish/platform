# ADR 0004: Persistent knowledge and temporal history

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC02, BC03, BC13. Validation: V006, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D010 | Persistent versioned memory | accepted | not_started |
| D011 | Historical ledger | accepted | not_started |
| D021 | Application-specific knowledge represented as data | accepted | not_started |

## Context and decision drivers

Model context windows, runner logs and current documents cannot reconstruct what was known at an earlier release. A discovered bug must not become the next expected result.

## Decision and rationale

Own persistent product knowledge and append-only historical events. Application-specific rules and procedures are versioned data; keep stable concept identities, effective time and recorded time. Preserve independent application, dataset, procedure, assertion and agent revisions.

## Alternatives and supersession

Conversation memory alone loses continuity. Workflow-engine logs do not encode product meaning. Full event sourcing and dedicated graph/vector databases are deferred until measured needs justify their complexity.

## Consequences, trade-offs and open questions

Temporal data and artifact retention complicate storage and restoration. Approved, observed and inferred claims remain separate; deletion policies must reconcile provenance with privacy obligations.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
