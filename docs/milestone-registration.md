# Multi-product registration specification (RFC 0001)

Decision: proposed, awaiting maintainer acceptance. Validation: untested product workflow.
Implementation: contract examples only; persistence, adapters and UI belong to follow-up work.

Delivery: [#14](https://github.com/passish/platform/issues/14), contract [#5](https://github.com/passish/platform/issues/5), backend [#15](https://github.com/passish/platform/issues/15), UI [#16](https://github.com/passish/platform/issues/16), acceptance [#17](https://github.com/passish/platform/issues/17).
Scope: O045/REQ-0045, O082/REQ-0082, O083/REQ-0083 and isolation slice of O090/REQ-0090; P00/P01; D020/D063/D091/D095/D109/D110. V001–V008 remain independent, untested experiments; registration does not validate autonomous agents.

## Review gate and history

This specification refines revision 0.26 at baseline `d96ee4f`, preserving the historical decision register. The existing #5 already tracks the registration contract; #14–#17 track delivery, implementation and independent acceptance, so no duplicate issue is needed. The issue/PR search found no overlapping open PR at triage. Older issue bodies saying only Phase 0 milestones exist are historical: #14–#17 now belong to Milestone 1 — Multi-product registration. Issue #5 remains a foundation prerequisite.

Review [ADR 0021](adr/0021-registration-boundaries.md) and [ADR 0022](adr/0022-registration-storage.md), including authorization and transport parity, before product persistence implementation. Approval must name the reviewed revision; changes after approval need renewed review of affected contracts. Example tests establish contract behavior only. They are not database, REST, MCP, security-provider or UI evidence.

## Dependency and delivery boundaries

```mermaid
flowchart LR
  I1["#1 local infrastructure"] --> I17["#17 independent acceptance"]
  I2["#2 synthetic fixtures"] --> I17
  I5["#5 reviewed contracts"] --> I15["#15 persistence REST MCP"]
  I5 --> I16["#16 registration UI"]
  I6["#6 accessible shell"] --> I16
  I15 --> I16
  I15 --> I17
  I16 --> I17
  I17 --> I14["#14 delivery evidence"]
```

First wave: independent infrastructure, shell and fixtures may progress against this proposed contract. Backend and frontend must coordinate DTO changes; no fixture or local fake is production behavior. Shared navigation, roadmap and registry changes belong to contract ownership. Schema migrations belong to backend ownership.

## Context review and pragmatic model

| Context | Owns in this milestone | Excluded or consumed |
|---|---|---|
| BC01 | Product, System, Environment registration metadata and scoped revisions | No repository execution, environment provisioning or autonomous discovery |
| BC17 | Organization, principal, membership, permission decisions | BC01 consumes verified authority; no body-supplied roles or implicit grants |
| BC13 | Append-only registry history envelope and scoped timeline projection | No generic evidence artifact store or retention engine |
| BC03 | No implementation; preserves knowledge approval boundary | Registry display-name update never approves a claim, business rule or requirement |

Product is a small record with identity, owner organization, stable key, editable display name and revision. System and Environment are product-owned records with their own identities and revisions. Registration is an application use case, not a rich aggregate hierarchy. Product ownership and parent scope are immutable in this milestone; cross-organization transfer and archival are deferred. No generic repository, speculative event bus or framework domain model is needed. If later lifecycle invariants justify an aggregate, introduce it without changing wire identity.

Organizations are security tenants. Products are independent scopes within a tenant; systems represent deployable logical components; environments describe named targets under one product. A system is not a repository and environment metadata grants no permission to contact its target. Multiple systems may share a repository reference without sharing identity. Environment-to-system deployment mappings are deferred.

## Identity, names and authority

Use server-generated UUIDs for organization_id, product_id, system_id, environment_id and event_id. Slugs are stable client-selected keys: lowercase ASCII `[a-z][a-z0-9-]{0,62}`. Display names are trimmed, nonempty, at most 120 characters. Reject unknown input fields; do not silently coerce revisions or identifiers. UUIDs are opaque strings on the wire and must never be treated as authorization.

Uniqueness: organization key globally; product key within organization; system and environment keys independently within product. Names can duplicate. Keys cannot be changed through rename. Parent identifiers must agree with the route and authorized scope. Request bodies omit organization ownership for product registration; adapters construct explicit scope after authentication and membership resolution.

For disposable local acceptance, an explicitly enabled development identity adapter maps synthetic bearer tokens to server-side principals and organization grants. Disable it outside local mode; fail startup on missing or conflicting identity configuration. Never accept arbitrary identity headers, request-body permissions or a default administrator. The production identity provider remains deferred and untested. Tokens are local configuration and never committed or logged.

| Permission | Allowed operations |
|---|---|
| platform:organizations:create | Create an organization and its initial owner membership atomically |
| registry:read | List/get products, systems, environments and registry history in granted organization |
| registry:write | Register and rename these records in granted organization |

Membership is required even with a guessed product UUID. An organization owner has read/write; a reader has read only. Organization creation is a separate platform grant, not automatic membership in other tenants. No public registration, invitation or membership administration is delivered here. Authorization is checked in each use case before ports; transports never bypass it. Missing authentication is 401; missing operation permission is 403; missing or foreign scoped resource is indistinguishable 404. Denied list calls return no rows, counts or next cursors from another organization.

## Use cases and application ports

CreateOrganization, ListOrganizations, RegisterProduct, ListProducts, GetProduct, RenameProduct, RegisterSystem, ListSystems, RenameSystem, RegisterEnvironment, ListEnvironments, RenameEnvironment and ListRegistryHistory are shared use cases. Organization listing returns memberships only; creation writes organization and owner together. Child registration first resolves the parent within the authorized organization. Rename carries expected_revision; no blind update or mutable ownership is allowed.

One application-owned unit of work surrounds each mutation: authorize, resolve scoped parent, validate command, insert/update record, append history, commit. Repository methods never commit. A narrow RegistryWriter port handles typed scoped insert and compare-and-swap updates; RegistryQueries returns DTO projections directly. Membership lookup is a BC17 application port. Do not hydrate unrelated contexts or import their ORM internals. Query implementations must also constrain organization_id.

Concurrent same-key insert: one succeeds, the other returns duplicate with the existing authorized identity; exactly one creation history event. Exact retry and changed-name retry both return 409 duplicate_key; they never rename or append history. No implicit idempotency key protocol is introduced. Stale revision update returns 409 stale_revision and current authorized revision; it writes neither record nor history. Updates increment revision by one; identical-name successful update also increments revision and records the explicit request. Rollback after history failure removes all mutation effects. Connection failures are 503 unavailable; clients must read state before retrying an ambiguous mutation.

## REST and MCP version 1

All registry paths begin `/api/v1`. MCP tools use the same commands, application ports, authority and response DTOs. Tool arguments carry organization_id and product_id where applicable, independently checked against authenticated grants. MCP transport sessions are not identity or ownership. There is no tool that performs arbitrary SQL or accepts unrestricted network targets.

| REST operation | MCP tool | Result |
|---|---|---|
| POST /organizations | create_organization | OrganizationSummary, 201 |
| GET /organizations | list_organizations | organizations page, 200 |
| POST /organizations/{organization_id}/products | register_product | ProductSummary, 201 |
| GET /organizations/{organization_id}/products | list_products | products page, 200 |
| GET /organizations/{organization_id}/products/{product_id} | get_product | ProductSummary, 200 |
| PATCH /organizations/{organization_id}/products/{product_id} | rename_product | ProductSummary, 200 |
| POST/GET .../products/{product_id}/systems | register_system / list_systems | SystemSummary / systems page |
| PATCH .../products/{product_id}/systems/{system_id} | rename_system | SystemSummary, 200 |
| POST/GET .../products/{product_id}/environments | register_environment / list_environments | EnvironmentSummary / environments page |
| PATCH .../products/{product_id}/environments/{environment_id} | rename_environment | EnvironmentSummary, 200 |
| GET .../products/{product_id}/history | list_registry_history | history page, 200 |

POST bodies for all four registrations are `{ "key": "shop", "display_name": "Synthetic Shop" }`. Organization creation uses the same shape. Child responses add system_id or environment_id and the parent product_id to the common fields. OrganizationSummary omits product_id and uses organization_id. Product example:

```json
{
  "product_id": "00000000-0000-4000-8000-000000000101",
  "organization_id": "00000000-0000-4000-8000-000000000001",
  "key": "shop",
  "display_name": "Synthetic Shop",
  "revision": 1
}
```

PATCH body: `{ "display_name": "Synthetic Shop Updated", "expected_revision": 1 }`.
List response: `{ "items": [], "next_cursor": null }`; limit defaults to 50, range 1–100. Sort by immutable UUID, ascending; opaque cursors bind organization, parent and filters and reject cross-scope reuse with invalid_input. History sorts by recorded_at then event_id; concurrent insertion may require a new first page. No snapshot isolation claim is made for multi-page browsing.

```json
{
  "error": {
    "code": "duplicate_key",
    "message": "Key already registered in this scope",
    "details": {"existing_id": "00000000-0000-4000-8000-000000000101"},
    "request_id": "synthetic-request-002"
  }
}
```

| Error code | REST status | Safe details |
|---|---|---|
| unauthenticated | 401 | none |
| forbidden | 403 | none |
| not_found | 404 | none; foreign IDs use identical payload |
| duplicate_key | 409 | existing_id in authorized scope only |
| stale_revision | 409 | current_revision in authorized scope only |
| invalid_input | 422 | field names and reasons, no submitted secrets |
| unavailable | 503 | retryable boolean; no SQL, DSN or stack trace |

MCP success returns the same DTO in structuredContent with equivalent JSON text fallback. Application errors set isError true and return the same error envelope; JSON-RPC malformed method/params remain protocol errors. Tool discovery advertises schemas and read-only/mutation annotations, but annotations never authorize an operation. Exact transport integration and OpenAPI compatibility remain #15 tests. v1 adds optional output fields only; new required inputs, changed meaning or removed fields require v2 and migration guidance.

## History and PostgreSQL migration contract

Each committed mutation appends schema_version=1, event_id, event_type (`registry.product_registered`, `registry.product_renamed`, corresponding system/environment/organization names), organization_id, nullable product_id for organization events, entity_id, revision, actor_id, request_id, occurred_at and recorded_at (UTC RFC3339), and payload containing key/display_name or old/new display names. Server clock owns both times; no effective knowledge time is asserted. History contains no credentials, arbitrary user payloads or model conversations. Registry timeline is BC13's bounded projection, not evidence that a requirement is approved. No external publication in this milestone; a future outbox is needed before cross-process consumers.

PostgreSQL adapter proposal:

| Table | Keys and constraints |
|---|---|
| organizations | UUID PK, unique key, display_name, revision >= 1 |
| memberships | (organization_id, principal_id) PK, constrained role; FK organization |
| products | UUID PK, organization_id FK, unique (organization_id,key), unique (organization_id,id), display_name, revision |
| systems / environments | UUID PK, organization_id, product_id, key, display_name, revision; composite FK (organization_id,product_id) to products; unique (organization_id,product_id,key) |
| registry_history | UUID PK, organization_id FK, nullable product_id composite FK, entity_id, event_type, schema_version, revision, actor_id, request_id, occurred_at/recorded_at timestamptz, bounded JSONB payload |

Organization history is retained but product history queries exclude organization events. Index list/history predicates by organization_id/product_id then ordering fields. Check revisions and string bounds in database as well as application. Parameterize queries. Runtime DB role has no DDL and no history UPDATE/DELETE grants; schema owner is separate. This does not claim cryptographic tamper resistance. Tenant predicates and composite FKs are mandatory; row-level security is deferred until connection-pool scope reset is independently proven.

Use backend-owned ordered Alembic revisions with one head, reviewed upgrade and development reset instructions, lockfile-pinned compatible dependencies and explicit schema-version readiness check. No table creation or migration at API startup. Run migrations once with a separate migration role before starting compatible API replicas. Compare-and-swap update predicate includes organization, product/child ID and expected revision. READ COMMITTED plus unique constraints and atomic updates suffice for these invariants; no network calls inside transactions. Destructive migration requires backup/restore rehearsal; application rollback requires compatible schema or restore. Never downgrade a data-bearing database automatically. Ephemeral acceptance reset is explicitly opt-in and limited to its disposable volume.

## Frontend integration and design system

Keep Svelte/TypeScript/Vite/Bun and official Skeleton/Tailwind. Shared semantic light/dark tokens, focus, form fields, status/error feedback and layout live in reusable UI; registry API client, organization/product state and forms live in feature modules. Add only needed components. Nine workspace navigation entries remain; the portfolio selector and registration are the first functioning slice. Other workspace placeholders must state availability honestly.

Transport DTOs stay separate from UI state. Organization switch cancels in-flight calls, clears selected product/history and query caches, and drops late responses tagged with the old scope. Product switch does the same for systems/environments/history. Every request includes the selected organization route. Never rely on hidden controls for authorization. Show distinct loading, empty, unavailable, duplicate and stale states; duplicate links to the existing permitted record, stale offers reload and explicit retry without overwriting user input. Forms label fields, connect errors, focus the first invalid field, expose pending state and retain keyboard navigation at narrow widths. #16 must test actual API integration and both themes; automated DOM tests do not establish screen-reader or contrast review.

## Local topology and operational contract

Disposable local topology: browser SPA → same-origin HTTP proxy → FastAPI application → PostgreSQL persistent local volume. MCP adapter invokes the same application; no model, agent worker or provider credentials. #1 owns images/chart and local install; #15 owns schema/migrations/adapters; #2 owns unrelated shop/booking fixtures; #17 owns independent evidence. Do not add a queue, distributed service or paid resource for registration.

Actual baseline: GET /healthz returns 200 `{ "status": "ok" }` for process liveness only; registry routes, database configuration and readiness are not implemented. Target: GET /readyz returns 200 `{ "status": "ready" }` only after a bounded read-only DB probe and matching migration revision, otherwise 503 `{ "status": "not_ready" }` without DSN or internal errors. It performs no migration. PASSISH_DATABASE_URL is supplied via Secret. Migration command is explicit, opt-in and disabled by default; its executable is not yet fixed. Infrastructure confirms it retains existing /healthz probe by default until backend /readyz support is confirmed; database readiness is not established by that fallback. Registry deployments must explicitly enable /readyz after #15 verification.

## Acceptance scenarios and evidence ownership

| Scenario | Expected evidence and owner |
|---|---|
| Positive registration | #15 uses fake ports first, then ephemeral PostgreSQL: organization owner registers shop and booking with independent systems/environments; GET and MCP return identical identities/revisions |
| Duplicate and concurrency | #15 exact and changed-payload duplicate returns 409, one ID and history event; competing inserts exercise real unique constraint |
| Revision conflict | #15 two updates at revision 1: one revision 2, one stale_revision; stale path leaves history unchanged |
| Isolation | #15 outsider and read-only principal exercise list/get/register/rename/history over REST and MCP; no foreign details, counts, cursors or writes |
| Rollback and restart | #15 injects history failure and proves atomic rollback; #17 restarts API/database and compares IDs, rows and ordered history |
| UI | #16 switches scopes while request is delayed, handles 401/403/404/409/422/503, keyboard and narrow-width checks; #17 verifies actual integrated UI |
| Clean install/cleanup | #1/#17 record pinned versions, explicit migration, readyz behavior, fresh synthetic data and scoped teardown without touching other environments |

Record tested commit, commands, actual outcomes, redacted DTOs, expected negative result and remaining gaps. Evidence must not contain tokens, private messages or live environment data. Contract tests in this PR cover typed input, duplicate, stale and authority examples with an application port; database constraints, rollback, migrations, transport parity, browser accessibility and restart durability remain untested until their owners provide independent evidence. #14 closes only after reviewed integrated acceptance, not after this RFC or its unit tests. No release, merge, deployment or documentation publication is implied.
