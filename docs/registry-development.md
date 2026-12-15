# Registry backend development and evidence

Implements the accepted [RFC 0001](milestone-registration.md), [ADR 0021](adr/0021-registration-boundaries.md) and [ADR 0022](adr/0022-registration-storage.md) for [#15](https://github.com/passish/platform/issues/15). BC01/BC13/BC17, O045/O082/O083/O090, REQ-0045/0082/0083/0090 and P01 are scoped to registration, history and isolation; wider opportunity acceptance remains untested. BC03 approval and V001–V008 are unchanged. V003 remains open.

## Explicit local configuration

The foundation API still starts with neither database nor identity settings. It serves liveness and reports `/readyz` as 503 `not_ready`. Configuring either registry setting requires all three:

| Variable | Meaning |
|---|---|
| PASSISH_ENVIRONMENT | Exactly `local`; this is an explicit disposable development mode |
| PASSISH_DATABASE_URL | PostgreSQL runtime-role URL, never the migration/owner credential |
| PASSISH_LOCAL_IDENTITIES | Private JSON mapping of generated bearer tokens to synthetic principal IDs and a boolean can_create_organizations |

Mapping shape: `{ "<generated-token-at-least-24-characters>": { "principal_id": "synthetic-owner", "can_create_organizations": true } }`. Generate tokens with `secrets.token_urlsafe(32)` into a temporary mode-0600 file or Secret; do not put real or generated tokens in tracked examples, shell history, browser persistence, URLs or logs. Configure a separate non-creator principal to exercise denied organization creation. Memberships are persisted, not accepted from headers or tool arguments. A newly created organization grants its creator ownership atomically; there is no membership administration endpoint in this milestone. Tests seed readers directly through the separate migration/admin identity.

Missing settings, empty/malformed maps, duplicate JSON keys, duplicate principal IDs, unknown identity fields, nonboolean grants and non-local mode fail startup. There is no implicit administrator or fallback when a database is configured. Production identity is unimplemented. Use an existing same-origin development proxy for UI requests; the API grants no wildcard CORS access. MCP is restricted to explicit loopback/test hosts and loopback origins.

## Schema and privileges

Use a dedicated disposable database owned by `passish_migrator`, separate from `passish` runtime. Both are non-superuser, NOCREATEDB, NOCREATEROLE logins. Runtime must not own the database, schema or tables. The migration command validates role separation before DDL and defaults its grant target to `passish` (override using `--runtime-role` or PASSISH_RUNTIME_ROLE). It uses the migration-role URL in PASSISH_DATABASE_URL for that process only:

```sh
uv run --frozen python -m passish_api.migrate
```

The built image uses `python -m passish_api.migrate` without uv. Alembic revision `0001_registry` creates scoped tables, foreign keys, uniqueness/check constraints and history indexes. A single transaction advisory lock covers Alembic schema changes, revision advancement and runtime privilege grants; all phases roll back together on failure. This prevents concurrent catalog ACL updates as well as schema races. Upgrades are explicit, not performed during API startup. Repeating an upgrade is safe. Runtime receives SELECT/INSERT/UPDATE on registry metadata, SELECT/INSERT on memberships and history, and SELECT on the revision table. Revision `0002_missions` adds BC06 mission storage. Runtime may update only the `document` column of `missions` and has SELECT/INSERT on mission plans, history, outbox, request and inbox records; see [BC06 persistence](contexts/bc06.md#persistence-and-v1-contracts-43). Revision `0003_admission` adds admission, assignment and budget storage. Runtime may update only the documents and lease or expiry columns of policies, assignments and reservations, the amounts of budget accounts, readiness and worker records, and scheduler scan cursors. It has SELECT/INSERT on admissions, decisions, claims, usage events and the admission log; see [BC16](contexts/bc16.md#admission-scheduling-and-budgets-44). `/readyz` expects `0003_admission`. It cannot change/delete history, modify migration revisions or create schema objects. No delete operation is exposed.

The initial schema owns the dedicated database's public schema and revokes public CREATE. Do not apply it to a shared database. SQL identifiers are fixed table mappings or explicitly quoted role names; values are parameterized. Application transactions include record, owner membership where applicable and history; the storage adapter commits only when the application UoW exits successfully. Compare-and-swap updates and database uniqueness arbitrate races under READ COMMITTED. No external publication, network call or model work occurs inside a registry transaction.

The runtime opens a new connection per use case, with bounded connection, statement and lock waits; no connection pool or performance claim is introduced. `/readyz` performs only a bounded read of the Alembic head and returns 200 ready for the exact expected revision, otherwise 503 not_ready. `/healthz` stays independent. Database errors use safe unavailable envelopes without SQL or DSN. After an ambiguous mutation failure, read state before retrying. History converts PostgreSQL session timestamps to UTC before RFC3339 serialization.

Revision `0008_product_access` adds the `product_reader` role and `membership_products` read grants from [ADR 0028](adr/0028-product-access.md). Runtime has SELECT only on grants. `python -m passish_api.access` seeds them with the migration role, as described in the [mission API](mission-api.md#product-restricted-readers-69). Its downgrade refuses while product readers exist, so none is widened.

Destructive downgrade is disabled. Compatible application rollback does not revert schema or erase events. Backup/restore compatibility for persistent deployments remains untested and out of scope. Reset only an explicitly owned disposable database or cluster. The local chart uses emptyDir: pod replacement destroys PostgreSQL data; it is not a production persistence setup.

## REST and MCP

REST `/api/v1` and official SDK Streamable HTTP `/mcp` use the same validated commands and application services. Tools are stateless at the transport layer; authenticated principal and current persisted memberships are resolved on every request. Session IDs never authorize a registry operation. Read-only and mutation tool annotations are descriptive only. Tool discovery advertises input/output JSON Schemas, including enum string values and registered/renamed history discriminators. Pydantic remains in adapters; framework-free values use StrEnum and individual enum-member Literal discriminators.

REST uses strict command-relative field errors and response schemas. Missing authentication is 401 with Bearer challenge; unauthorized operation permission is 403; missing or foreign scope is 404. Global organization-key conflicts omit an existing ID rather than expose another tenant. Product/child duplicate errors identify the existing record in authorized scope. History and list cursors bind operation, organization, product and principal; they never replace server authorization. Pagination is ordered, without multi-page snapshot guarantees.

MCP structuredContent and text fallback contain the same JSON DTO or error envelope; application errors set isError. Malformed JSON-RPC method/params remain protocol errors. The pinned SDK supports the tested `2025-11-25` handshake and stateless requests. Actual provider/remote OAuth clients and every protocol version are untested. Client caches must use the generation-token rules in RFC 0001, including A→B→A and principal changes.

## Reproducible tests

Run frozen bootstrap and `make check`, `make infra-check`, `make audit`. The existing Foundation checks job adds one disposable PostgreSQL 19.0-bookworm service; check names, PR-only triggering and cancellation are preserved. No additional job or paid service is introduced.

For native local PostgreSQL integration, set PASSISH_TEST_ADMIN_URL to an explicitly owned loopback test server. `tests/test_registry_postgres.py` creates randomly named test databases and separate owner/runtime roles and drops only those objects on exit. Never use a live or shared server. It skips clearly when the variable is absent; a check run with skips is not database evidence.

```sh
uv run --frozen python -m pytest tests/test_registry_postgres.py tests/test_registry_adapters.py
```

Positive and negative cases cover real uniqueness/revision races, foreign-parent constraints, membership isolation, read-only grants, atomic history/organization-owner rollback, cursor scope and paging, REST/MCP DTO/error parity, strict fields/UUIDs/revisions, unavailable database, absent/stale migration heads, and non-UTC session serialization. Recreating the application checks that state is not in memory. `tests/test_mission_postgres.py` adds a native crash-and-restart check of a private cluster when PASSISH_TEST_POSTGRES_BIN names a local PostgreSQL binary directory; it skips otherwise.

For the scoped Podman/kind workflow:

```sh
uv run --frozen python deploy/local.py --registry --build-dns 1.1.1.1
```

The resolver option is per-build and optional. This creates a unique owned cluster, private identities, separate DB roles, explicit migration Job and `/readyz` probe. It checks two products, missing/invalid identity startup, configuration upgrade/rollback and teardown. It disables migrations before making a rollback target. Default mode is explicitly foundation-only: PostgreSQL can be checked independently without injecting a DSN into the API. Registry mode requires the existing identity Secret reference; the chart never contains credentials in values or generated identities in a ConfigMap. Refer to the [deployment runbook](https://github.com/passish/platform/blob/main/deploy/README.md) for resource and cleanup limits.

## Dependency and evidence limits

Official PyPI stable releases checked against the environment date 2026-12-15: [psycopg 3.3.10](https://pypi.org/project/psycopg/3.3.10/), [Alembic 1.20.1](https://pypi.org/project/alembic/1.20.1/), [SQLAlchemy 2.1.10](https://pypi.org/project/SQLAlchemy/2.1.10/) and [MCP 2.3.0](https://pypi.org/project/mcp/2.3.0/). Direct versions and transitive lock are committed. Psycopg binary includes its bundled library notices; Psycopg LGPL distribution terms are compatible with AGPL core use. Alembic/SQLAlchemy/MCP preserve their MIT notices through installed distributions. No source was copied into a permissive client. Audit results are point-in-time evidence, not proof of absence of defects.

Native checks use PostgreSQL 17.12/Python 3.15.3; disposable topology checks target PostgreSQL 19.0. Hosted results and tested SHAs belong in the PR and issue evidence. Browser/manual accessibility, independent integrated #17 acceptance, production identity, NetworkPolicy enforcement, crash/restore recovery and deployment/release are separate gates. Passing backend tests does not close #14 or validate agent autonomy.

The initial split between schema migration and grants exposed an ACL catalog race in hosted CI. An isolated reproduction of the unprotected grant phase returned PostgreSQL InternalError/SQLSTATE XX000. The corrected migration command shares one SQLAlchemy connection, transaction and advisory lock across Alembic and grants; tests run three batches of four concurrent CLI processes and inject a grant failure to verify DDL/ACL rollback. Failed CLI diagnostics expose a bounded SQLSTATE or configuration category only, never raw errors, DSNs or credentials.
