# Architecture and component design

The proposed deployment is a modular monolith with independently scalable execution workers. Eighteen logical bounded contexts are design boundaries, not instructions to create eighteen services or empty frameworks. Extract services only for measured scaling, isolation or operational needs. The [register](registers.md) records ownership.

## Dependency rule

Domain ← application ← adapters; the composition root wires concrete implementations. Domain code uses standard Python and owns business invariants. Application code coordinates use cases, authorization, transactions and ports. HTTP, MCP, CLI, ORM, workflow engines and Kubernetes are adapters. SDK/client packages depend on wire contracts, never core internals. Public DTOs and event envelopes are versioned contracts, not serialized ORM entities.

Use [explicit, type-safe mappers](adr/index.md#explicit-type-safe-mappers) when crossing layers with different data representations. The adapter owns conversion to and from its external format. Validate incoming data before passing typed values into the application.

`scripts/check_boundaries.py` enforces import boundaries, prohibits cross-context internal imports and prevents clients importing the core. Tests include deliberately invalid examples to verify that the checker actually rejects violations. The current health query needs no aggregate, persistence or repository.

## Choose DDD per component

| Component and example | Design choice | Boundary and testing |
|---|---|---|
| Mission plan, lifecycle, budgets and legal transitions | Rich Mission aggregate when implemented; methods enforce invariants | Repository port for Mission aggregate; test invalid transitions and budget exhaustion without infrastructure |
| Approved requirement revisions, contradiction resolution | Rich KnowledgeClaim aggregate with authority and version rules | Aggregate repository and optimistic revision check; never update an observed claim into approval implicitly |
| Finding lifecycle and independently approved resolution | Rich Finding aggregate if invariants justify it | Context-owned repository; unit tests for reopen/verification rules |
| Register product or request environment | Application use-case service with input/output DTOs | Policy checks, transaction and port orchestration; fake ports test failure paths |
| Health, listings, report projections | Simple query handler returning DTOs | Read-only query port only when external data is needed; no aggregate hydration or generic repository |
| HTTP, SQL, object store, Kubernetes and provider mapping | Thin adapter implementing a narrow port | Contract tests verify wire/schema mapping, errors, timeouts and cancellation |
| Client health parsing | Independent wire DTO and transport policy | No core import, caller owns connection and credentials |

Use strategic DDD for ownership and language; use tactical DDD only where invariants and lifecycle complexity pay for it. Apply SOLID without interface-per-class proliferation, DRY without merging distinct context meanings, KISS for operations and YAGNI for persistence/services. An anemic mutable ORM entity is not a rich aggregate. DTOs and straightforward scripts are appropriate for simple work.

## Transactions, consistency and isolation

The application use case owns one unit-of-work transaction; repositories never commit. Repository ports exist for relevant aggregate roots, not each table or every entity. Pass tenant identity explicitly from the authorized context and constrain every load/write by tenant; never trust a request-body tenant alone. Choose optimistic concurrency for revisions, define uniqueness in the database, and select stronger isolation only for demonstrated invariants.

Within a transaction, persist state and pending domain events through an outbox; publish after commit with idempotent inbox consumers. Do not hold database transactions across model, browser or network calls. Cross-context workflows use identifiers, published contracts and application ports rather than shared ORM models or distributed transactions. Retry ownership is explicit: infrastructure replaces containers; workflow recovery resumes checkpoints; application reconciliation resolves ambiguous external side effects. Cancellation and retries must not repeat a business mutation blindly.

## Contracts and observability

Version event schemas and include event ID/type, schema version, organization/product scope, mission/execution IDs, correlation and causation IDs, occurred/effective/recorded time as appropriate. Separate workflow recovery logs from the append-only product intelligence ledger. Use DTO compatibility tests and provider contract tests; document additive versus breaking changes.

Future traces connect request → use case → execution → evidence across retries. Record structured outcomes, bounded-cardinality metrics, timeouts and retry ownership. Redact secrets and sensitive payloads before logging; do not put tenant IDs in unbounded metric labels. Distinguish process liveness from dependency readiness and business completion. The current `/healthz` is liveness only; OpenTelemetry is unimplemented; the registry persistence/readiness slice is documented in [registry development](registry-development.md).

## Testing strategy

Use pure unit/property tests for rich invariants, application tests with fake ports, adapter contracts against ephemeral dependencies, and a small set of cross-boundary journeys on unrelated synthetic reference applications. Test tenant isolation, duplicate delivery, cancellation, reconciliation and transaction rollback as those capabilities arrive. Mocked contract tests do not establish Kubernetes, real browser or provider compatibility.

The frontend uses semantic HTML, keyboard access, visible focus, meaningful loading/error/empty states, reduced-motion support for future animation and accessible data alternatives to graphs. Automated axe checks complement manual keyboard, contrast and screen-reader review. UI permission hiding never replaces server-side authorization.

## Kubernetes and autonomous agents

The Helm baseline supplies one non-root, read-only API Deployment, Service, dedicated tokenless ServiceAccount, requests/limits, probes, temporary storage and deny-by-default NetworkPolicy. No cluster role, ingress, data store or execution permission is granted. Build/pin images before deployment; cluster execution is untested. Future worker Jobs use distinct least-privilege identities, quotas, TTLs and isolated disposable namespaces. Never run untrusted source builds with control-plane credentials.

Agent tools must be allowlisted, bounded, scoped and auditable. Treat application/repository content as untrusted data, constrain egress and redact evidence. Separate planning from authorization and mutation approval. Evaluation corpus/scorers remain inaccessible for modification by evaluated agents. Track false positives, missed defects, reproduction, evidence quality, interventions and cost using independent held-out cases; record models/prompts/tools/seeds and do not claim statistical validity from a tiny fixture.
