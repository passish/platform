# ADR 0005: Unified human and machine experience

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC17, BC18. Validation: V008, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D012 | Dedicated web interface | accepted | scaffolded |
| D013 | Full MCP integration | accepted | not_started |
| D088 | Unified web application for all personas | accepted | scaffolded |
| D089 | Administration as a permission-controlled workspace | accepted | not_started |
| D090 | Dedicated operational dashboards | accepted | not_started |
| D091 | Shared authorisation and application services across interfaces | accepted | not_started |
| D092 | Remove SQLAdmin from the baseline stack | accepted | not_started |
| D093 | No mandatory secondary administration application | accepted | not_started |
| D094 | Starlette-Admin as the preferred candidate for an optional maintenance console | accepted | deferred |
| D095 | Administrative capabilities through API, CLI and appropriately scoped MCP tools | accepted | not_started |
| D096 | Configurable, role-aware dashboard perspectives | accepted | not_started |

## Context and decision drivers

People need to observe, teach, investigate and govern autonomous work. A generated CRUD admin can bypass domain rules and cannot replace operational and knowledge views.

## Decision and rationale

Use one permission-controlled web application with product, execution, knowledge, operations and evaluation perspectives across nine workspaces. REST, MCP, CLI and web share authorized use cases. Keep persistent mission/conversation IDs; client disconnect does not cancel autonomous work. SQLAdmin leaves the baseline. Starlette-Admin remains an optional restricted maintenance candidate, deferred.

## Alternatives and supersession

Separate everyday administration was rejected because it duplicates authorization and application logic. SQLAdmin was initially proposed but superseded. Starlette-Admin can offer read-only diagnostics when a demonstrated maintenance need justifies it; a maintenance CLI is another option.

## Consequences, trade-offs and open questions

A unified experience costs more initial UI work. No interface may mutate immutable history directly. MCP Apps, subscriptions, streaming and external client support require independent validation; text/query fallback remains necessary. Svelte, Skeleton and Bun are established by ADR 0002.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
