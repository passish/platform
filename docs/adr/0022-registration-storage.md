# ADR 0022: Atomic scoped registry persistence and history

## Metadata

Decision: proposed; maintainer acceptance pending. Validation: PostgreSQL/migration/restart behavior untested. Implementation: no persistence in this change. Related D020/D063/D091, BC01/BC13/BC17, P01 and [RFC 0001](../milestone-registration.md). Supersession: none.

## Context and options

The first workflow must preserve registrations and scoped history after restart. Options: in-memory examples only, separate registry/history services, or PostgreSQL in the modular monolith. In-memory examples cannot satisfy durability. Separate services need distributed consistency without a demonstrated need.

## Proposed decision and rationale

Use PostgreSQL with composite ownership foreign keys, scoped unique keys, revision compare-and-swap and append-only history in one application-owned transaction. Repositories never commit. Use narrow write ports and projection queries rather than generic table repositories. Ordered Alembic migrations run explicitly with separate DDL authority; API startup never mutates schema. Readiness checks database and migration compatibility. No event broker is needed until external consumers exist; introduce an outbox before publishing across processes.

## Trade-offs and consequences

READ COMMITTED requires atomic predicates and real constraint-race tests. Application tenant predicates are auditable but need exhaustive isolation tests; row-level security is deferred pending pooled-connection scope proof. Append-only runtime grants prevent ordinary edits, not owner tampering. Schema rollback is constrained by compatibility and restore evidence; destructive downgrades are never automatic. A separate migration identity adds setup but keeps runtime privileges narrow.

## Review and validation

Review schema, history envelope, grant boundaries and deployment contract before #15 persistence. Backend owns pinned compatible migration dependencies and actual command. #15 tests unique races, stale updates, history failure rollback, absent schema and unavailable DB; #17 independently tests restart and clean installation. No local example establishes these results.
