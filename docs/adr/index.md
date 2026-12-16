# Decision records and stable-ID crosswalk

ADR numbers identify documents; D numbers identify preserved design decisions. ADR-0001 and ADR-0002 retain their existing meaning. Related D decisions share a record only when they share rationale and trade-offs. Grouping does not change individual statuses. Validation remains untested for product design; foundation checks are separate evidence.

| Record | Preserved decisions |
|---|---|
| [ADR-0001](0001-foundation.md) | Engineering foundation; original broad references retained |
| [ADR-0002](0002-svelte-bun.md) | Accepted Svelte/Skeleton/Bun implementation choice |
| [ADR-0003](0003-reconciled.md) | D001, D002, D003, D004, D005, D006, D007, D008, D009, D020, D023, D027, D028 |
| [ADR-0004](0004-reconciled.md) | D010, D011, D021 |
| [ADR-0005](0005-reconciled.md) | D012, D013, D088, D089, D090, D091, D092, D093, D094, D095, D096 |
| [ADR-0006](0006-reconciled.md) | D014, D022, D043, D058, D062, D069 |
| [ADR-0007](0007-reconciled.md) | D015, D050, D053, D054, D055, D056, D057 |
| [ADR-0008](0008-reconciled.md) | D016, D017, D024, D025, D026, D034 |
| [ADR-0009](0009-reconciled.md) | D018, D037, D038, D039, D040, D041, D042, D047, D049 |
| [ADR-0010](0010-reconciled.md) | D019, D051, D063 |
| [ADR-0011](0011-reconciled.md) | D029, D030, D031, D032, D033, D035, D036 |
| [ADR-0012](0012-reconciled.md) | D044, D045, D046, D048, D059, D064, D068, D071, D072 |
| [ADR-0013](0013-reconciled.md) | D052, D060, D061 |
| [ADR-0014](0014-reconciled.md) | D065, D066, D067, D070 |
| [ADR-0015](0015-reconciled.md) | D073, D074, D075, D076, D077, D078, D079, D080, D081, D082, D083, D084, D085, D086, D087 |
| [ADR-0016](0016-reconciled.md) | D097, D098, D099, D100, D101, D102, D113, D114 |
| [ADR-0017](0017-reconciled.md) | D103, D104, D105, D106, D107, D108, D109, D110, D111, D112, D115 |

| [ADR-0018](0018-zensical.md) | D103–D112/D115; Zensical adoption |
| [ADR-0019](0019-lifecycle.md) | D101/D106–D115; lifecycle stewardship |
| [ADR-0020](0020-quality-tooling.md) | D070/D111; ty-only and Bun-first policy |

| [ADR-0021](0021-registration-boundaries.md) | Accepted scoped registration; D020/D063/D091/D095/D109/D110 |
| [ADR-0022](0022-registration-storage.md) | Accepted atomic registry storage; D020/D063/D091 |
| [ADR-0023](0023-mission-policy.md) | Accepted dual mission model, D038/D041/D042/D047/D050/D068/D069/D070 |
| [ADR-0024](0024-dependency-freedom.md) | Dependency freedom and Dapr Workflow first for V002, D038/D047/D050/D069/D070 |
| [ADR-0025](0025-bun-runtime.md) | Accepted Bun-only frontend runtime ([#33](https://github.com/passish/platform/issues/33), [#35](https://github.com/passish/platform/pull/35)), D070/D111; refines ADR-0002 and ADR-0020; `bun test` re-evaluated in [#37](https://github.com/passish/platform/issues/37), Vitest kept |
| [ADR-0026](0026-orchestration-runtime.md) | Development adapter and recovery boundary, D038/D047/D050/D063/D069. Mandatory adoption remains open. |
| [ADR-0027](0027-native-jobs.md) | D068 refined. Native Kubernetes Jobs are the default. Kueue admission is deferred. |
| [ADR-0028](0028-product-access.md) | Proposed product-restricted readers, BC17/BC06, D042/D063. Acceptance pending ([#69](https://github.com/passish/platform/issues/69)). |
| [ADR-0029](0029-agent-evaluation.md) | Proposed P03 action proposals, business checks and independent evaluation, D052. Acceptance pending ([#80](https://github.com/passish/platform/issues/80)). |
| [ADR-0030](0030-governed-learning.md) | Proposed P04 claim history, scoped authority and procedure repair ([#9](https://github.com/passish/platform/issues/9)). |

## Typed UUIDs and HTTP Problem Details

[Roadmap requirements](../roadmap.md#cross-cutting-api-requirements) · Planned. Implementation and validation are pending.

### Typed UUIDs

Use one UUID per identifier. Its representation changes at the [adapter boundaries](../architecture.md). The prefixes below are illustrative.

| Layer | Product ID example | Responsibility |
| --- | --- | --- |
| API | `prod_550e8400-e29b-41d4-a716-446655440000` | The API mapper validates the expected prefix and parses the UUID on input. It serializes the typed ID with its prefix on output. Apply the same format to paths, query parameters and JSON fields. |
| Application and domain | `ProductId(uuid_value)` | Wrap the UUID in a distinct type. A function expecting `ProductId` must reject `OrganizationId` at type-check time, even when both wrap the same UUID. |
| Database | `550e8400-e29b-41d4-a716-446655440000` | The persistence mapper unwraps the ID for writes and reconstructs the field’s declared type on reads. Primary and foreign keys use native UUID columns. |

Verify a round trip through both mappers preserves the type and UUID. Reject a malformed UUID or a mismatched prefix such as `org_` in a product field before lookup. A valid prefix does not establish ownership or access rights.

### Explicit, type-safe mappers

When data changes representation between layers, use a named mapper with concrete input and return types. Map fields explicitly so reviewers can see how each value is validated and where it goes. Keep transport and database formats in their adapters. Application and domain code can share a typed value unchanged.

For example, `parse_product_id(value: str) -> ProductId` validates the prefix and UUID before constructing the wrapper. The persistence mapper accepts `ProductId` and returns a native `UUID`. Passing an `OrganizationId` should fail static checking.

Avoid implicit coercion and unchecked dictionary unpacking across boundaries. Python’s `typing.cast` changes the type checker’s view of a value without validating or converting it. Never use it as a substitute for a mapper. Test malformed inputs, swapped identifiers and round trips.

### HTTP Problem Details

Use [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457.html) and `application/problem+json` for HTTP API errors. Give clients stable problem type URIs and preserve safe field-level validation details. Keep missing and out-of-scope resources indistinguishable.

### Compatibility

Prefixed IDs change the current wire format. Before rollout, define the prefix registry and migration path for bare UUIDs, update OpenAPI and SDK types, and map the [existing error envelope](../milestone-registration.md) to HTTP Problem Details. Test compatibility with the web client, SDKs and MCP tools. Current contracts remain in effect until rollout.
