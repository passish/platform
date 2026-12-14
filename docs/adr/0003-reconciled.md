# ADR 0003: Independent multi-product registration

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC01, BC10, BC14. Validation: V007, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D001 | Standalone application | accepted | not_started |
| D002 | Independent of development workstations and IDEs | accepted | not_started |
| D003 | Independent autonomous execution | accepted | not_started |
| D004 | Containerized deployment | accepted | not_started |
| D005 | Self-hosted infrastructure | accepted | not_started |
| D006 | Dedicated repository | accepted | scaffolded |
| D007 | Use an independently managed real-world validation target after synthetic reference applications | accepted | not_started |
| D008 | Application-independent core | accepted | not_started |
| D009 | Black-box operation without source access | accepted | not_started |
| D020 | Onboarding without platform code changes | accepted | not_started |
| D023 | Repository as optional knowledge source | accepted | not_started |
| D027 | Multiple repositories per product | accepted | not_started |
| D028 | Independently selectable integrations | accepted | not_started |

## Context and decision drivers

A workstation-bound assistant or a product-specific code module would couple testing availability to development sessions and require platform releases for every onboarding. Products, systems, repositories and environments need independent lifecycles.

## Decision and rationale

Run a separately deployed self-hosted application. Attach products dynamically through data and independently selected integrations. Browser-only operation remains useful; code access adds intelligence without becoming a prerequisite. Validate first on unrelated synthetic reference applications before an independently managed real-world target.

## Alternatives and supersession

A bot hosted inside a development environment was superseded by runtime independence. Product-specific core modules were superseded by configuration and optional extensions. A mandatory integration ladder was refined into independently selectable capabilities.

## Consequences, trade-offs and open questions

Independent operation adds identity, storage and operational responsibilities. Black-box discovery has incomplete implementation visibility and cannot establish authoritative expectations without sources.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
