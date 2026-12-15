# ADR 0021: Scoped registration and shared interface semantics

## Metadata

Decision: accepted by owner following independent review of `ed9e7bb` and merge of #20. Validation: local typed/adapter/PostgreSQL evidence; independent full workflow remains pending. Implementation: backend registration slice in progress. Related D020/D063/D091/D095/D109/D110, BC01/BC03/BC13/BC17, P01 and [RFC 0001](../milestone-registration.md). Supersession: none; refines earlier candidate contracts without changing historical D states.

## Context and options

Registration must serve UI, REST and MCP without creating separate permission or mutation semantics. Alternatives are independent transport CRUD, a rich aggregate hierarchy for every table, or shared application use cases with narrow ports. Independent CRUD duplicates authorization; speculative aggregates add little for simple metadata registration.

## Decision and rationale

Use shared authorized application services with explicit organization scope, immutable UUID identity and stable scoped keys. Model registration as simple records and use cases; reserve rich aggregates for later lifecycle invariants. BC17 owns memberships; BC01 consumes permissions; BC13 owns immutable history semantics; BC03 knowledge approval stays separate. Duplicate keys conflict, optimistic revisions reject stale updates and foreign scoped IDs appear absent. No operation grants execution authority.

## Trade-offs and consequences

Opaque foreign-resource handling limits diagnostic detail but prevents existence disclosure. Explicit expected revisions require UI reload/conflict handling. Minimal records keep delivery small but ownership transfer/archive need future design. Local identity is an opt-in adapter and cannot establish production authentication compatibility. Interface parity must be independently tested on real adapters.

## Review and validation

Review DTOs, grants, duplicate semantics and scope erasure in RFC 0001 before dependent implementation. Positive/negative contract examples support discussion; #15 owns adapter/isolation tests and #16 owns UI scope races. Acceptance is distinct from product validation and implementation. Material changes require linked ADR amendment or explicit supersession.

## Implementation follow-up

Backend #15 implements this direction; [implementation evidence](../registry-development.md) distinguishes local PostgreSQL/adapter tests, disposable topology checks and pending independent #17 acceptance. Closed string sets use StrEnum with unchanged JSON values and individual-member Literal discriminators. No historical D state or validation experiment is superseded.
