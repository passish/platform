# Mission timeline and controls (#48)

[Issue #48](https://github.com/passish/platform/issues/48) · [Issue #10](https://github.com/passish/platform/issues/10) · [Mission API](mission-api.md) · [RFC 0002](mission-orchestration.md) · [Delivery](mission-delivery.md) · [Registry UI](registry-ui.md)

Scope: P02, BC06 with BC12, BC16 and BC18, O081 / REQ-0081, D038, D047, D050 and D069, V002. This is the browser presentation and typed web client for the [#47 contract](mission-api.md). Implementation is in progress. Validation of O081 and V002 is unchanged. Cluster execution stays with [#49](https://github.com/passish/platform/issues/49), and integrated acceptance with [#50](https://github.com/passish/platform/issues/50). Nothing here is a production rollout, and no backend behavior, schema or migration changes.

## Structure

The mission views live in the established shell and reuse the registry's organization and product selection and its in-memory local session. One principal holds both clients: connecting or clearing the local session replaces the registry client and the mission client together.

| Workspace | Mission content |
|---|---|
| Execution | Missions with a state filter, the product queue, preview and creation, and the mission detail: state, origin and reason, controls, approval, plan dependency graph with an equivalent task table, budget and holds, evidence and cleanup status, recovery rounds, revision history and activity log |
| Operations | Organization and product budgets, workers with their liveness, and recorded environment readiness |
| Administration | Policy status with grant revision and control version, and the opt-in enable, pause (suspend) and revoke controls |

`mission/client.ts` holds the typed wire DTOs and same-origin `/api/v1` calls. It checks the schema version, the requested organization, product and mission identities, UTC timestamps, resource amounts, plan edges that reference known tasks, increasing history revisions and the error vocabulary before data reaches view state. Additive properties are tolerated. Foreign scopes, malformed bodies, unknown codes and status mismatches fail closed as `invalid_response`. Only fixed messages and stable reason codes are shown; server messages and free-text details are never copied into error feedback. Reconciliation sends only the request key and expected revision, so a caller cannot assert a result, proof or decision.

`mission/store.svelte.ts` owns view state and request lifetimes. Components in `mission/` are Skeleton-styled native controls and semantic tables. No packages, locks or backend code change.

## Scope, generations and replay

- Any principal, organization or product change aborts requests, advances a generation, and erases missions, queue, status, policies, the open mission, its timeline, previews and pending intents. Forms remount on a scope change.
- Every read, pagination and mutation callback checks its captured generation, organization, product and, for mission data, the mission and a separate mission generation. A→B→A therefore rejects the first A response even when abort is ignored and the identifiers match. Callbacks check again after every await, so a stale-revision mark, an announcement or a selection made after a refresh is dropped once the scope or mission has changed.
- Cancellation has two lifetimes. Product reads and every write are aborted only by a scope or principal change; mission reads are also aborted when another mission is selected. A write is never aborted by a selection, because the server may still apply it; its completion is observed and discarded.
- The busy flags for writes and for "Load more" are owned by a token. Each operation releases only the flag it set, even when its result is discarded, so a late completion never clears a newer operation's flag and no completion leaves controls or polling disabled.
- After creating a mission the store reads the product, then opens the admitted mission only if the scope is unchanged and no other mission was opened meanwhile.
- Mission snapshots only move forward by revision, and policies only by control version. A delayed or replayed body never replaces newer state on screen.
- Mission commands send the displayed `expected_revision`. Policy controls send the displayed control `version` as `expected_version`, never the grant `revision`.
- Every change carries a `request_key`. After an ambiguous outcome (a network failure, a reason-less `unavailable` or an invalid response) the input and key are kept, and resubmitting the identical input reuses the key so the server replays rather than repeats. Any change to the input, including a newer revision or version, gets a new key. A definitive answer ends the intent.
- After every successful change the store reads canonical state, because a replay returns the recorded body. A policy response is applied only if its version is not older than what is shown, then the policy is read again.
- `stale_revision` keeps the input, reads the current state, marks the view as possibly outdated and asks for an explicit new decision; nothing is resent automatically. `request_conflict` keeps the input and the next submission is a new request.
- An `unavailable` answer that names a reason, such as `recovery_target_unconfigured`, is a definitive refusal that recorded nothing, and the UI says so instead of offering a replay.
- Lost access erases every scoped value. An unauthenticated or forbidden answer to any read, a `not_found` for a product-level read (missions, queue, operations or policies), or an unauthenticated write clears missions, queue, status, policies, the open mission, previews, admissions and pending intents, whatever was visible, and advances the generation so that late reads and writes are discarded. The error and its announcement remain. A `not_found` for a mission read, timeline page or mission write erases that mission at once, then reads the product's missions: if that read is refused too, the product was lost (for example a revoked grant) and the whole scope is erased as above; otherwise only the missing mission is gone and the list is current. A write answered `forbidden` hides controls immediately. Every loss and withdrawn write authority asks the registry to read a fresh session. The registry session grant decides which controls are shown; it is only a hint, and the server authorizes every request. Readers see read-only notes instead of controls.

For a product-restricted reader ([#69](https://github.com/passish/platform/issues/69)), the registry client validates the session's `access` and `product_ids` and treats a listed product outside the grant as an invalid response. A `not_found` inside a selected organization, or a lost mission scope reported by the mission workspace, erases registry and mission state and reads a fresh session, which shows the narrower grant. This includes the visible Refresh mission button and timeline paging: neither waits for a poll. Store tests drive revocation during a detail refresh, during timeline paging, after a write and before its read-back, with deferred late responses that must be discarded, and a genuinely missing mission that leaves the product intact. Operations show the withheld organization budget as not shown, not as unconfigured.

There is no server push. Reads happen on selection, after each change and on explicit "Read current …" actions. An opt-in checkbox refreshes the open mission, queue and list every ten seconds while nothing is pending; it is off by default.

## Showing what is and is not known

- The plan graph is drawn only from the submitted plan and the task view. Without a plan the UI says planning is a runtime operation and never generates or infers one. Conditional edges are dashed and labelled as refused at dispatch. The scrollable graph is keyboard reachable, has a text summary, and the task table carries the same dependencies, status, delivery, attempts, generation and actions.
- Policy pause and mission cancellation are separate controls in separate workspaces, with text explaining that suspending stops new occurrences and leaves missions unchanged, and that cancelling stops one mission and leaves its policy unchanged. Revocation requires an explicit confirmation. After enabling or pausing, the announcement says existing missions keep their state. After revoking, it says revocation is final and cancels missions no remaining origin authorizes, and the store reads the mission list, the queue and the open mission so the cancellations are shown as recorded.
- Worker liveness `null` is shown as unknown, with "not tracked" when the API reports `worker_liveness_untracked`. A `null` budget level is shown as not configured. Environment readiness is labelled as the recorded value.
- Evidence is shown as status only, because no evidence artifacts are stored. Cleanup status, confirmation and retry time are shown as recorded.
- Recovery rounds show result, proof, fenced generation and decision from target evidence. Without a configured target, reconciliation reports that it is unavailable and that nothing was reserved or contacted.
- The activity log is labelled as log documents, not a versioned contract. As in #47, its details can include worker identifiers visible to product readers.

## Accessibility

Each section is a labelled landmark with headings. Status changes are announced through one polite live region. Opening a mission or completing a command moves focus to the mission heading; a failure moves focus to its alert; field errors from `invalid_input` paths focus the first invalid field. Loading states set `aria-busy` and announce progress; empty, stale, denied and error states have their own text. Controls keep a 44 px minimum height and the shell's focus outline. Tables scroll inside their own container, and the panel uses a single column, so the page does not scroll horizontally.

When focused content disappears, focus moves to a stable element after rendering ([#74](https://github.com/passish/platform/issues/74)):

- A missing mission: once the product's mission list has been read again, focus moves to the Missions heading. The next Tab reaches the state filter and then the Open buttons. Closing a mission does the same.
- A lost product or membership: the mission view is erased and a fresh session is read, which removes the whole registry body. When the session is shown, focus moves to the Organization selector, whose description is the access notice ("Your access changed…"). If the session cannot be read, focus moves to the Product registry heading. When the product is lost, the Missions heading is not focused first, so the two cases stay distinct.

Each panel remembers the element last focused inside it. Focus moves only if that element was removed and nothing else holds focus. Focus that a background refresh did not remove, or that the user moved elsewhere while the reads were pending, stays where it is. The announcements and the erasure of data are unchanged.

## Local verification

`scripts/mission_ui_harness.py` serves the real FastAPI application for browser checks. With `PASSISH_TEST_ADMIN_URL` pointing at an explicitly configured loopback PostgreSQL server, it provisions a random database with separate migration and runtime roles plus a synthetic target database. It seeds the synthetic shop and booking through the real application services: a mission awaiting approval and a mission whose order committed at the target with its response lost, for each product, and an enabled preauthorized policy for each. One port configures the synthetic recovery target; a second port serves the same database with the default fail-closed composition. A background loop plays the relay, workers and in-process engine. Random bearer tokens are written only to the named file with owner-only permissions. Everything it creates is dropped on exit. Run it with frozen `uv`, then start `make web` with `PASSISH_API_PROXY` set to one of its ports. It is a development tool, not a test, and it is not the #2 acceptance applications.

`mission/testing/fixture.ts` is a test-only wire simulator with request-key replay, revision and control-version compare-and-swap, roles and an optional recovery target. No application entry imports it.

## Evidence

Fixture evidence: Vitest and Testing Library over the simulator, plus targeted client and store tests.

- Client: foreign organization, product and mission identities, dangling plan edges, non-UTC times and unordered history are rejected; only the stable error vocabulary is mapped and server text is not copied; reconcile bodies carry only the key and revision; policy bodies carry the control version; network failures are ambiguous and reasoned `unavailable` answers are not.
- Store: delayed A→B→A mission reads and product lists with abort ignored; a held mutation callback after a scope change and back is discarded; an identical retry after a lost response reuses the key and converges on one recorded change; a changed input gets a new key; a stale revision keeps input and sends nothing until asked; a request conflict ends the intent; a delayed replay of an earlier `enabled` cannot reverse a later suspension, and the server refuses the stale version; an unauthenticated read erases scoped data; an outsider sees not found; a reader's change is refused locally without a request. Ownership and lifetime, each with real abort and with abort ignored: a successful creation releases its flag and a second action runs; selecting another mission during a pending command or timeline page leaves no busy flag and the command's final announcement is dropped; a late page from before a scope change does not clear a newer page's flag; A→B→A while the post-creation refresh is held selects nothing, announces nothing and leaves controls free; a manual selection during creation wins; a stale revision is not marked after a selection; a forbidden read erases queue, status, policies, preview and admission and discards a held read; a `not_found` product read with only policies visible erases them; and revoking announces the cancellation of a policy-only mission while a mission with another origin keeps running. Thirteen of these tests fail on the previous store revision.
- Focus (#74): after "Read current mission state", an owner whose membership was removed and a booking-only reader whose grant was revoked land on the Organization selector, described by the access notice, with the mission erased. A missing mission and a closed mission land on the Missions heading, with the next Tab on the state filter, the announcement kept and the product's other missions listed. Focus stays on an unrelated control when a background refresh removes the mission, when the user moves before a held mission read is answered as lost, and when the user moves while the fresh session read is held. The four restoration tests fail on the previous revision. The three keep-focus tests fail if focus is restored unconditionally.
- DOM: keyboard opening of a mission with focus on its heading, the graph summary and equivalent task table, approval with an announced result, unconfigured recovery with focus on the alert and no replay offer, recovery rounds with a target, reader without controls and scope erasure on product change, preview before create with field focus and retained input and with preview and cancel enabled after the creation, policy pause separate from mission state with a disabled revoke, a stale policy version with focus on the alert, unknown liveness and unconfigured budgets, and the empty scope. Axe semantic checks pass for the execution, administration and operations views; contrast is disabled in happy-dom because it has no layout.

Real API evidence, in the Orca embedded browser against `scripts/mission_ui_harness.py` on a private PostgreSQL 17 cluster bound to loopback in a temporary directory:

- Keyboard: the Execution link was activated with Enter; Enter on "Open" for the shop mission awaiting approval moved focus to its heading. Enter on "Approve plan" recorded the approval, the live region announced the mission as queued at revision 4, and focus returned to the heading.
- Shop recovery: Enter on "Reconcile 1 uncertain assignment" ran one round on the fencing target; the table showed `present`, `target fenced`, fenced through 1 and `completed`.
- Booking without a recovery target: reconciliation reported the unconfigured capability with focus on the alert and the mission still recovering at revision 6.
- Policy replay: on the booking policy, pause moved it to suspended at version 3. An enable whose response was dropped in the browser applied version 4 on the server; the UI kept showing suspended. Another owner then suspended it through the API at version 5. Retrying the identical enable returned `200` from a version-5 policy, which is only possible as a replay of the recorded version-4 body; the UI still showed suspended at version 5 after its canonical read.
- A→B→A: a shop mission list was held in the browser for five seconds, ignoring abort. Meanwhile another owner created a shop mission through the API, and the product was switched to booking and back. The held list, which lacked the new mission, arrived last and was discarded.
- Principals: the synthetic reader saw read-only notes in Execution and Administration and no policy buttons, and the API returned `403` for a direct reader cancel. An outsider saw no organization and no mission panel, and the API returned `404`.
- Layout: 1440×1000 and 390×844 in light and dark themes had no element overflowing the viewport outside table and graph scroll containers. Operations showed unknown liveness (not tracked), configured organization and product budgets, and recorded readiness.

Two defects were found only against the real API and fixed in this change: a two-column layout that squeezed the queue at 1440 px, and an unconfigured-capability `503` that was presented as an unknown outcome with a replay offer. The approval and shop reconciliation ran on the earlier revision of this branch; the remaining real checks ran after both fixes. Captures are kept locally under ignored `dist/mission-ui-evidence/`; they contain only synthetic data and no tokens.

| Capture | SHA-256 |
|---|---|
| `actual-detail-desktop-dark.png` | `f22468cf310cba5896dda59abfc84607cc6369e68009764d621914b9e0234d82` |
| `actual-detail-desktop-light.png` | `decf9be97019919b316988db3ce8546b8743d4d8c45c3f2d0d7567ae61936f88` |
| `actual-detail-mobile-dark.png` | `997a8d0a896301a468303ef392e81c801e6be880c487fc6ffcb44cfea48d5d58` |
| `actual-detail-mobile-light.png` | `1f38d768e85683acaa6a8ac4f46e3111b964b576fa64b6ab1d4f5da3cbeb2463` |
| `actual-operations-reader-dark.png` | `4531bb99f0b628cd8d1eee8c64fdfc337d0a54460ca1492e2c0c7e1b51d06012` |
| `actual-unconfigured-dark.png` | `f641461ab990bda3a02a7d01d49c26f5f89cc0b020ed70e9efd30dcf495d71d7` |

## Limits

- Untested: screen readers, other browser engines, measured contrast of the new graph and table styles (they reuse the existing semantic tokens), production identity, real outages and load. The browser-side response drops and delays were injected in the page; the server outcomes were real.
- Policy terms cannot be created or edited in the UI; `put_policy` stays on REST and MCP. Approval renewal and the evaluator verdicts of #50 are not shown beyond the recorded state.
- Planning, claims and execution belong to the runtime. The harness drives them in-process; cluster execution (#49) is not involved.
- No push updates; the opt-in refresh is polling of the same reads.
- The mission client lives in the web application, like the registry client. The separately licensed TypeScript and Python client packages still do not include mission operations.
- The real-API checks above ran before the cancellation-lifetime, busy-flag ownership, lost-access and revocation-announcement changes. Those changes are covered by the fixture tests only; they were not repeated in a browser against the real API.
- Focus restoration (#74) is covered by happy-dom tests, which have no layout and no Tab navigation. The next Tab is checked as the next focusable element in document order. Real browser behavior is not established here: whether a browser fires `focusout` when it removes or disables a focused element, and how a screen reader speaks the access notice next to the focus move. An independent browser recheck against the real API is pending for both roles, including the next Tab.
- The manual "Refresh session" button now keeps focus and announces lost access ([#78](https://github.com/passish/platform/issues/78)); see the [registry UI](registry-ui.md#session-refresh).
- Rollback is a source revert; no data or schema changes.
