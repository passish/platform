# ADR 0028: Product-restricted readers within one organization

## Metadata

Decision: proposed in [#69](https://github.com/passish/platform/issues/69); maintainer acceptance pending. Validation: local real-PostgreSQL and fixture evidence only. Implementation: in progress. Related [BC17](../contexts/bc17.md) and [BC06](../contexts/bc06.md), [O081 / REQ-0081](../requirements/o081-o090.md#o081), [O090 / REQ-0090](../requirements/o081-o090.md#o090), [D042](0009-reconciled.md) and [D063](0010-reconciled.md), phase P02, with [#50](https://github.com/passish/platform/issues/50) and [#10](https://github.com/passish/platform/issues/10). Supersession: none. It refines the membership model of [ADR 0021](0021-registration-boundaries.md) without changing the `owner` or `reader` roles.

## Context

Before this change an organization membership was either `owner` or `reader`, and both covered every product of the organization. The #50 acceptance needs a booking reader in the same organization as the shop who cannot see the shop. That reader must get no write authority, and neither histories, aggregated status nor the session may disclose sibling work.

## Options

1. **Positive grants on the existing `reader` role.** A reader with grants sees only those products, and a reader without grants sees everything. Removing the last grant silently widens scope to the whole organization, so this option was rejected.
2. **A per-membership flag such as `restricted boolean`.** This separates the restriction from the grants, but it leaves a second axis beside `role` that every check must combine, and `owner` with the flag would be ambiguous. Rejected.
3. **A distinct `product_reader` role with positive per-product grants.** The role states the restriction, and the grants list what is readable. Removing grants narrows scope and never widens it. The role cannot write. Selected.
4. **Per-product memberships for everyone.** This would replace organization-wide roles and migrate every membership, which is more change than the acceptance needs. Deferred until product-level owners are required.

## Decision

Add the `product_reader` membership role and a `membership_products` table of positive read grants. A product reader reads only granted products and never writes. `owner` and `reader` keep organization-wide scope and their current semantics.

- **Schema.** Migration `0008_product_access` widens the role check, adds `UNIQUE (organization_id, principal_id, role)` on memberships as a foreign-key target, and creates `membership_products`. Its `role` column must be `product_reader`, and it references the membership by `(organization_id, principal_id, role)` and the product by `(organization_id, product_id)`. A grant therefore cannot exist for an owner or reader or for another organization's product. A restricted membership with grants cannot be updated into an organization-wide role. The runtime role can only `SELECT` grants.
- **Authorization order.** Each use case resolves membership first, then the product grant, then write authority. A product outside the grants returns `not_found`, exactly like a product of another organization. A write on a granted product returns `forbidden`. The check runs before any record, mission, request key, replay, cursor or view lookup, as before.
- **Discovery.** Product listings are filtered in the query before paging. The organization itself stays visible to its members.
- **Session.** Each organization grant adds `access` (`organization` or `products`) and `product_ids` (`null`, or the granted ids, possibly empty). A `products` grant only ever carries `registry:read`. Both fields are additive.
- **Aggregates.** For a product reader, `get_product_status` withholds the organization budget, which aggregates sibling holds and usage, as `null` with the reason `organization_budget_restricted`. A worker's product set is intersected with the grants in the application view.
- **Seeding.** Grants change only through `python -m passish_api.access` with the migration or owner role, never through a public endpoint. The tool only creates, grants, revokes or removes `product_reader` memberships. It never converts an owner or reader.

## Consequences and trade-offs

- `not_found` for sibling products hides their existence at the cost of diagnostics, as ADR 0021 already does across organizations.
- A product reader still sees the organization's name and identifier, and admission or activity reasons such as `budget:organization:…` can say that the organization pool constrained booking work. Neither names a sibling product or mission.
- Grant changes write no `AccessPolicyChanged` event yet. The operator tool prints the resulting membership, and auditing these changes remains open in BC17.
- Owner-of-record checks for policies and approvals still use the role alone, so a product reader can never stand in for them.
- The web client validates the session shape and refuses any listed product outside the grant. On a denial or a scoped `not_found` it erases scoped state and reads a fresh session. Hidden controls still never grant authority.

## Migration impact

Upgrading keeps every existing membership and its scope. Existing owners and readers get `access: "organization"` in the session, and clients that ignore unknown fields are unaffected. The runtime role gains `SELECT` on one table. The downgrade refuses while any `product_reader` membership exists, so a restricted principal is never widened to a reader. After those memberships are removed, it drops the table and the constraints.

## Validation and open items

[Mission API evidence](../mission-api.md#product-restricted-readers-69) lists the tests. They run on private loopback PostgreSQL with synthetic data and cover both transports, zero grants, a grant, revocation, a demoted owner's replay, sibling scope and unchanged organization readers. The independent #50 acceptance, production authentication, product-level owners and full BC17 validation remain open.

## Rollback

Remove `product_reader` memberships with the operator tool, then downgrade to `0007_environment_leases` and deploy the previous application. A restricted principal simply loses access in the meantime. No mission, policy or history data changes.
