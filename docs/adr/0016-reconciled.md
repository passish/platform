# ADR 0016: GitHub collaboration and actionable delivery

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC18. Validation: V008, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D097 | Dedicated GitHub organization | accepted | not_started |
| D098 | GitHub Free plan | accepted | not_started |
| D099 | Public monorepo | accepted | scaffolded |
| D100 | Organization-level GitHub Project | accepted | not_started |
| D101 | GitHub Issues for actionable work | accepted | not_started |
| D102 | GitHub Discussions for community conversation | accepted | not_started |
| D113 | Independent project governance and roles | accepted | scaffolded |
| D114 | Progressive opportunity conversion into delivery work | accepted | scaffolded |

## Context and decision drivers

An independent project needs durable governance and collaboration without duplicating authoritative records across subscription tools.

## Decision and rationale

Use a dedicated public GitHub organization, platform monorepo, community repository and one organization Project. Issues track actionable grouped work with acceptance and dependencies; Discussions support exploration. Maintain roles, protected feature-branch review and progressive conversion of opportunities into delivery work.

## Alternatives and supersession

A personal repository has less independent organization governance. Additional repositories/projects are deferred until ownership or release needs justify them. A 170-ticket dump was explicitly avoided. GitHub hosts development but the product itself keeps provider independence.

## Consequences, trade-offs and open questions

Remote visibility, permissions, project fields and protection settings require live verification; repository configuration files alone do not prove them. Public discussions must not hold secrets or raw private design conversations.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
