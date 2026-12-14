# ADR 0009: Central business orchestration and scoped workers

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC06, BC12, BC16. Validation: V002, V003, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D018 | Scheduled and event-driven execution | accepted | not_started |
| D037 | Centralized multi-product platform | accepted | not_started |
| D038 | Single logical orchestrator | accepted | not_started |
| D039 | Separate product and system concepts | accepted | not_started |
| D040 | Shared agent runtime and scoped contexts | proposed | not_started |
| D041 | Shared capability-based worker pools | accepted | not_started |
| D042 | Organization-aware data ownership | accepted | not_started |
| D047 | Separate business and infrastructure orchestration | accepted | not_started |
| D049 | Dynamic execution workloads | accepted | not_started |

## Context and decision drivers

Many independent products compete for workers, budgets and environments. Container scheduling does not determine business priorities or recover ambiguous application side effects.

## Decision and rationale

Maintain one logical orchestrator for dynamic products and systems. Scope shared runtime contexts and capability-based worker pools by organization/product/mission. BC06 owns mission state and dependency planning; the durable engine manages recovery; infrastructure places/replaces workloads. Record intention and outcome for each mutation and reconcile uncertainty before retry.

## Alternatives and supersession

Permanent agent services per product duplicate infrastructure. A single operating-system process is not required by logical centralization. Overlapping infrastructure, workflow and tool retries are avoided by assigning one retry owner.

## Consequences, trade-offs and open questions

Fairness, resource reservations and cancellation need concurrency tests. Shared pools save idle capacity but require tenant isolation. Detailed scheduling weights and replica coordination remain open engineering decisions; DBOS is a preferred candidate, not a validated selection.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
