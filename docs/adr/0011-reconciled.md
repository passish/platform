# ADR 0011: Reproducible environment lifecycle and provenance

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC10, BC11, BC13. Validation: V005, V007, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D029 | Multiple execution targets | accepted | not_started |
| D030 | Dedicated Environment Manager | accepted | not_started |
| D031 | Disposable environments | accepted | not_started |
| D032 | Prefer existing release artifacts where applicable | proposed | not_started |
| D033 | Independent source-based builds | accepted | not_started |
| D035 | Runtime telemetry as knowledge | accepted | not_started |
| D036 | Environment fingerprints | accepted | not_started |

## Context and decision drivers

Shared mutable targets hinder repeatable generated tests and revision comparison. Source HEAD may differ from the actual deployment and an independent build may differ from the release artifact.

## Decision and rationale

Use an Environment Manager for existing, preview, artifact and source targets. Prefer released artifacts where applicable; retain approved source builds. Acquire leases, initialize synthetic data, check readiness, capture fingerprint and evidence, then reset/destroy on every exit. Correlate permitted runtime telemetry with product actions.

## Alternatives and supersession

Existing URLs remain the lowest integration depth. Artifact deployment avoids an unnecessary divergent build. Source builds enable unit tests and historical scenarios at higher operational cost. Simulations enable controlled failures but need separate real-provider checks.

## Consequences, trade-offs and open questions

Reproduction requires retained inputs, dependencies and migrations. Unknown fingerprints limit comparisons. Build isolation, cleanup and restore evidence are essential; successful container startup is insufficient readiness.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
