# ADR 0006: Replaceable providers and domain ownership

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC05, BC09, BC12, BC14. Validation: V001, V004, V007, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D014 | Configurable AI providers | accepted | not_started |
| D022 | Independent extensions | proposed | not_started |
| D043 | Dynamic provider architecture | accepted | not_started |
| D058 | Technology-independent execution interfaces | accepted | not_started |
| D062 | Preserve ownership of domain intelligence | accepted | not_started |
| D069 | Technology independence through providers | accepted | not_started |

## Context and decision drivers

Tying product knowledge to a model vendor, browser framework or execution engine would make accumulated intelligence difficult to retain and independent operation difficult to support.

## Decision and rationale

Keep models, browsers, repository sources, storage, environments and evaluation execution behind narrow application ports. Own Product Model semantics, independent verification, canonical findings, history and evaluation criteria. Optional specialized extensions use independent contracts; avoid an elaborate plugin framework before a real need.

## Alternatives and supersession

A single vendor stack simplifies integration but constrains portability. A universal generic provider interface was not adopted: each capability needs explicit typed contracts. Reusing an execution library does not transfer domain ownership.

## Consequences, trade-offs and open questions

Adapters and compatibility tests add maintenance. Provider claims and licenses need component review. An optional commercial model provider is permitted only with a usable independent deployment path and explicit data policy.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
