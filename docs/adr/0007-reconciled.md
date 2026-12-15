# ADR 0007: Proportionate domain and transaction boundaries

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC01–BC18. Validation: V002, V006, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D015 | Modular monolith with workers | proposed | not_started |
| D050 | Infrastructure-independent application core | accepted | not_started |
| D053 | Domain-driven modular monolith | proposed | not_started |
| D054 | 18 logical bounded contexts | proposed | not_started |
| D055 | Explicit application contracts | proposed | not_started |
| D056 | Versioned domain integration events | proposed | not_started |
| D057 | Transactional state and historical ledger | proposed | not_started |

## Context and decision drivers

Eighteen ownership domains do not establish eighteen services. Distributed transactions and shared ORM models would make the first implementation harder to reason about and test.

## Decision and rationale

Propose a modular monolith with independently scalable workers. Domain owns invariants, application owns use cases and transactions, adapters translate. Use rich aggregates only for meaningful lifecycle rules, DTO/query services for simple operations, versioned contracts, transactional outbox and idempotent inbox consumers. Keep transactional state alongside append-only history.

## Alternatives and supersession

Premature microservices, repository-per-table and framework-dependent domain models are rejected as design defaults. Full event sourcing and a dedicated broker remain deferred. Extract services only for measured scaling, isolation or operations.

## Consequences, trade-offs and open questions

Logical boundaries require import checks and disciplined contracts. Eventual consistency makes duplicate delivery and projection freshness visible. Long browser/model/network calls must not hold database transactions. These detailed boundaries remain proposed rather than experimentally proven.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
