# Product registry UI

Delivery: [#16](https://github.com/passish/platform/issues/16), supporting [#14](https://github.com/passish/platform/issues/14). Dependencies: shell [#6](https://github.com/passish/platform/issues/6), reviewed [registration contract](milestone-registration.md) / [#5](https://github.com/passish/platform/issues/5), and API [#15](https://github.com/passish/platform/issues/15). Scope: O045/REQ-0045, O082/REQ-0082, O083/REQ-0083 and the isolation slice of O090/REQ-0090; BC01/BC13/BC17/BC18, P01, D020/D063/D091/D095/D109/D110. This implements the browser presentation and client; it does not establish independent V001–V008 validation or acceptance of the integrated milestone.

## Structure

`App.svelte` retains the nine workspace routes, skip link, history/focus handling and Skeleton theme switch. `registry/RegistryPanel.svelte` keeps organization/product context mounted across workspace changes. Overview contains organization/product registration and product-owned system/environment metadata; History shows the selected product's registry timeline. Execution, Operations and Administration render the [mission UI](mission-ui.md) with the same scope and principal. Other workspace placeholders remain explicit. System and environment registration has only the reviewed key and display-name fields: no target URLs, deployment mapping, contact or provisioning actions.

`registry/client.ts` owns typed wire DTOs and same-origin `/api/v1` fetch calls. It validates response identities, organization/product scope, revisions, pages, session grants and discriminated history payloads before exposing data. Additive response properties are tolerated. Malformed success bodies, mismatched history kinds/actions, foreign scopes and malformed error details fail closed. Only fixed client messages and validated field reasons are shown; arbitrary server messages, transport errors and submitted values are not copied into error feedback. Mutations are never retried automatically.

`registry/store.svelte.ts` owns view state, selection, pagination and request lifetimes. `RecordList.svelte` and `RecordForm.svelte` compose Skeleton-styled native controls with connected labels/errors, pending states, keyboard submission and focus recovery. The frontend ESLint parser configuration includes Svelte TypeScript rune modules; request-local deduplication sets do not need reactive collection wrappers. No packages, locks, SDKs, backend code or migrations change.

## Scope and concurrency

Every organization, product or client/principal change aborts outstanding requests and advances a generation. Every asynchronous read, pagination, reconciliation and mutation callback checks its captured generation, organization/product IDs and abort signal before changing view state. A→B→A rejects the first A response even though its IDs match the current selection. Client replacement disposes the prior store. Cancellation does not roll back a server mutation; read state before retrying an ambiguous result.

Organization selection immediately clears products, children, history and forms. Product selection clears children/history and scoped forms. Scope is in memory; workspace hashes and Browser Back preserve it, while page reload or session refresh clears it. Neither query parameters nor local storage establish identity or ownership. Pagination deduplicates identities/event IDs and rejects a repeated next cursor. There is no background polling or unbounded duplicate search: the duplicate-record action opens a product directly, or loads one additional scoped child/organization page per action. Conflict reconciliation for a known child reads at most 20 pages; an inconclusive scan retains the edit and reports failure instead of overwriting.

Session grants control creation/write affordances. Organization creation refreshes the session projection because it may grant initial ownership. A 401/403 invalidates visible scope and refreshes verified authority; it never replays the operation. UI visibility is not authorization: every request still relies on authoritative server checks. Production identity-provider integration remains deferred by the contract.

## Session refresh

Refresh session ([#78](https://github.com/passish/platform/issues/78)) erases the selection and all scoped data, as before, and reads a fresh session. The button stays in place while the session is read, so keyboard focus stays on it after success, an empty session or a failed read; the next Tab reaches the Organization selector when the session is shown. The fresh session is compared with the last session shown, matching grants by organization and product IDs as sets. One persistent status region, present before the read, then says "Session refreshed. No access was removed.", "Session refreshed." when no session was shown before, or which kinds of access were removed: membership, product access, write access (each counted in organizations) or permission to create organizations. The notice names no organization, product or ID, and the comparison keeps only the previous grants in memory until the read completes. Reordered grants or product IDs and gained access are not reported as a loss. A read that a later action superseded, or that failed, announces nothing; a refresh repeated while one is pending, or after a failure, still compares with the session shown before; a session whose organizations are still being read was never shown and is not compared with. Focus that the user moved elsewhere during the read is kept. A denied Refresh registry, which reads a fresh session and removes that button, moves focus that went with it to Refresh session. The access notice after a loss reported by the mission workspace ([#74](https://github.com/passish/platform/issues/74)) is unchanged.

Fixture evidence: `registry/access.test.ts` covers unchanged, reordered, widened, revoked, demoted and removed grants and the wording; `registry/SessionRefresh.test.ts` covers, through the panel with an open mission, keyboard activation with the session read held, unchanged, reordered, revoked booking, demoted owner, removed membership and empty sessions, a failed read followed by a successful one, focus moved during a held read, a refresh repeated while one is pending, a refresh repeated while the organization list after a changed session is held, a first success after a failed initial read, and the denied reload. The first nine panel tests fail on the revision before #78; the last two fail on its first commit. Happy-dom has no layout or real Tab navigation, so the next Tab is checked as the next focusable element in document order, and activation is a click on the focused button. Screen-reader speech and real browser focus behavior are not established here; an independent browser recheck is pending.

## Forms and errors

| Outcome | UI behavior |
|---|---|
| Loading | Busy regions and pending labels; no stale child/history rows after scope changes |
| Empty | Separate organization, product, system, environment and history messages |
| 401 / 403 | Authentication/permission message, authority refresh and scope clearing |
| 404 | Scoped record unavailable; no foreign-resource distinction |
| 409 duplicate_key | Existing permitted record action, with bounded pagination when needed |
| 409 stale_revision | Retain display-name edit; read current revision, then explicitly submit again |
| 422 invalid_input | RFC 6901 command-field paths map to connected field errors and first-invalid focus |
| 503 / network / invalid response | Safe feedback; require an explicit read before mutation retry |

Successful changes focus the affected record or section heading. Errors focus the first invalid input or form error summary. Keys stay immutable; rename commands use the displayed record revision. Same-scope reconciliation preserves unfinished registration input and never submits it automatically. All history entries expose readable kind/action, registered name/key or old/new names, entity revision, UTC recorded time, actor and identifiers. History cannot imply knowledge approval.

## Local verification

Use frozen `make bootstrap` with the pinned Bun version, then `make web`. The Vite development proxy sends `/api/v1` to loopback port 8000 by default; `PASSISH_API_PROXY` can select an explicitly configured disposable local API origin. This server-side setting is not a browser environment variable. A deployed SPA requires its separately configured same-origin API proxy; Vite's development proxy is not a production server.

Development exposes an explicit local bearer-token field for the backend's opt-in local identity adapter. It is a password input, cleared on connect, retained only in the active in-memory client and never stored, placed in URLs or logged. Clear local session replaces the client and invalidates prior callbacks. The field is eliminated from production builds; no default identity or credential is supplied. Backend launch/migration/identity configuration is owned by #15, not inferred by the UI.

`registry/testing/fixture.ts` is a deterministic wire simulator imported only by tests or explicitly by the browser test operator. It has no application entry, fixture query switch or production bundle import. It is separate from the independent shop/booking acceptance applications in #2. The older `shell-fixture` development query still exercises the historical presentation-only shell and cannot enable production data.

Contract-first evidence includes runtime client rejection tests, delayed A→B→A reads and mutation success/failure, principal disposal, authority refresh, explicit latest-revision reconciliation, semantic axe checks and keyboard landmarks. DOM tests exercise a two-product organization/system/environment journey over the wire simulator, isolated history, read-only affordances, connected field focus, duplicate actions, stale edits and ambiguous-failure input retention. Axe contrast is disabled in jsdom because it has no layout.

Orca browser evidence uses the synthetic wire simulator, not the actual API: Enter submits registration forms; invalid input moves focus; duplicate recovery focuses the existing record; a simulated competing rename produces a stale revision, preserves the edit and permits explicit retry after a read. Desktop 1440×1000 and mobile 390×844, both themes, readable child/rename history and Browser Back were exercised without horizontal overflow. Screenshots are retained locally under ignored `dist/registry-ui-evidence/`; no private browser captures or tokens belong in tracked files.

## Actual API evidence

Orca browser verification also exercised the isolated #15 REST API at backend revision `6a718d9cb03164f40675703e85ca9a7d426bc89f` through the development proxy, using the explicitly configured synthetic owner. It created UI Review Studio, shop and booking products, independent systems and environments, then switched products and read isolated histories. An empty second organization exercised scope changes. The organization/product created before an API process restart retained their identities afterward; this is not a database-restart durability test.

Duplicate registration returned 409 and the existing-record action restored focus. A separate authorized concurrent rename caused a stale revision; the browser preserved the edit, read the current revision and explicitly retried successfully. A real A→B→A read was held after fetching its old response while ignoring abort, a separate authorized update advanced the product revision, and the later A read selected the new record; releasing the earlier response did not replace the new revision or selection. Replacing the client with the synthetic reader erased prior context and exposed no organization-creation affordance. Browser Back restored Overview focus and retained selected scope. Both themes and desktop/mobile layouts were rechecked against this API.

The typed web client independently checked actual 401, 403, foreign-resource 404, field 422 and duplicate 409 outcomes, current revisions and UTC history. Earlier integration rejected non-UTC history timestamps from the development snapshot; the backend owner normalized them and added a non-UTC PostgreSQL-session regression before the committed rerun. The client retains its UTC contract check. No authentication value, private environment configuration or raw conversation is included in this evidence.

Frozen bootstrap and `make check` passed with 87 Python tests, 47 web tests, five client tests, lint/format/types, production build and strict documentation/link checks. `make infra-check` and `make audit` passed; Helm ignored an incompatible preinstalled helm-secrets plugin, while rendering and invalid-values/security checks passed. Browser canvas sampling of the semantic tokens measured the following contrast pairs; this is a bounded token check, not certification of every component or state.

| Pair | Light | Dark |
|---|---|---|
| Text / panel | 14.33:1 | 15.51:1 |
| Muted / panel | 7.33:1 | 6.38:1 |
| Text / background | 18.26:1 | 18.26:1 |
| Muted / background | 9.35:1 | 7.52:1 |
| Control border / input background | 7.27:1 | 5.15:1 |
| Focus / panel | 5.60:1 | 5.96:1 |

Screen-reader behavior, other browser engines, production identity, actual outage/503 UI handling, database restart durability and independent #17 acceptance remain untested here. Transport simulation and DOM checks cover outage states separately. This UI has no schema changes; rollback is a source revert. Existing third-party notices and licenses remain intact; no model/agent evaluation or live environment action is added.

## Retained captures

Actual API desktop light/dark, duplicate/stale recovery and a mobile light viewport are retained. Earlier simulator captures include both mobile themes and readable history. Repeated Orca renderer frame timeouts prevented the additional actual mobile/history/principal captures; their DOM, geometry and keyboard assertions completed separately. Captures contain only synthetic names and cleared or collapsed credential fields.

| Actual API capture | SHA-256 |
|---|---|
| `actual-desktop-dark.png` | `eec4bccfc928c14208fcac751b054836ae0b338b4ad481c471ae3966951c5866` |
| `actual-desktop-light.png` | `49c88e5e0e390434f305b97752ace7f72c4efd61d3828daa78daf76f5b742459` |
| `actual-duplicate-dark.png` | `04dfd62160a241bbf2c7f4efb48b6e43373bb017214fedf2d4ba038eb59b5bda` |
| `actual-mobile-light.png` | `fb275b999bc2f13762a626927f228a04d8cfa076b1dbc8113b6ee9f12f3a0e82` |
| `actual-stale-dark.png` | `aafdc8941fc4fee8f743803388db47907348117e4dd2a576b90e73b3ccff4e3b` |
