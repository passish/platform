# Independent two-product registration acceptance

Tracking: [#17](https://github.com/passish/platform/issues/17), delivery
[#14](https://github.com/passish/platform/issues/14); dependencies #1/#2/#5/#6/#15/#16.
Scope: BC01/BC03/BC13/BC17, O045/REQ-0045, O082/REQ-0082,
O083/REQ-0083 and registration/isolation within O090/REQ-0090; P00/P01;
D020/D063/D091/D095/D109/D110. Maintainer acceptance and issue closure remain
separate. No V001–V008 state changes, agent execution or deployment are implied.

## Tested source and topology

Environment date: 2026-12-15. Both merged API and Svelte UI were tested together
at `dec5c972d590e488dbc8c31f39ce027c2a685abb`, including merged #22 and #23.
The acceptance change adds only a runner and curated evidence/documentation.
It does not replace implementation with mocks or modify the evaluated application.

Two distinct disposable topologies were exercised:

* Native loopback: actual Orca Chromium browser → Svelte/Vite development proxy →
  Uvicorn/FastAPI → private PostgreSQL data directory, with separate migration and
  runtime roles. Native PostgreSQL 17.12, Python 3.15.3 and Bun 1.4.5 were used.
  This topology provides the integrated UI and database-process restart evidence.
* Existing `deploy/local.py --registry --build-dns 1.1.1.1`: newly built local image,
  unique Podman/kind cluster, PostgreSQL 19.0, explicit migration Job, Secret identity
  injection and `/readyz`. Installation, configuration upgrade/rollback, records
  retained through configuration changes, Helm uninstall and owned-cluster deletion
  passed. The browser did not connect to this cluster; the two topologies are not
  presented as one end-to-end Kubernetes UI deployment.

Native authentication used private generated synthetic tokens in process memory
and a mode-0600 temporary file. No model or provider credentials were used.
Native database trust authentication was restricted to this owned loopback server
and private socket directory; it is not production authentication evidence.

## Observed acceptance

| Criterion | Independent observation |
|---|---|
| Clean installation | Frozen bootstrap with pinned Bun; explicit schema migration before API startup; `/healthz` and `/readyz` succeeded. Disposable cluster installation also passed. |
| Two unrelated products | Registered Synthetic Shop/storefront and Synthetic Booking/scheduling, each with its own test environment, without application code changes. Executed all four `reference-v1` shop/booking observation commands separately; seeded outcomes remain fixtures, not agent evaluation. |
| Actual Svelte forms | In Orca, registered Browser Control, its system/environment and Synthetic Browser Organization through actual forms. Enter submitted product registration; successful writes appeared in actual API data. Organization creation refreshed grants and cleared prior selection. |
| Scope and history | Selected both reference products and read their distinct five-event histories. Shop later had explicit product/system edits; booking remained separate. Booking History contained five booking events and no shop content. Empty new-organization selection cleared product/child context. |
| Duplicate | Exact and changed-payload registrations returned REST 409 and matching MCP `duplicate_key`; no extra history. Browser duplicate showed the existing-record action and retained input. |
| Stale edit | Independent API update advanced shop to revision 2 while a revision-1 browser draft remained open. Browser submission showed `stale_revision`, preserved the draft and disabled resubmission. Read current state retained the draft; an explicit subsequent submission wrote revision 3 with the correct old/new names. |
| Rapid switching | Held an actual shop systems response after fetching it, committed system revision 3 independently, switched A→B→A, then released the old response. The UI retained the fresh revision-3 name. Only response completion timing was instrumented; actual requests used the real API. |
| Authority | Reader writes returned 403; outsider reads/writes returned indistinguishable 404 across REST/MCP for product, systems, environments and history. Switching the browser to the synthetic reader erased previous context, listed only its member organization and exposed no register/rename forms. |
| REST/MCP parity | Shared identities/revisions, product/child listings and history matched. Child registrations used MCP and were read/renamed via REST; stale, duplicate and denied outcomes matched structured/text MCP envelopes. |
| Actual outage | Stopped the owned native database. Refresh registry showed safe unavailable feedback and cleared stale data. Restoring the explicit original server address and reading current state recovered; the form retained input and required explicit submission. |
| Restart durability | After browser edits, snapshotted both reference products, children and ordered histories, terminated the API, fast-restarted PostgreSQL in its existing owned directory, restarted API and compared complete JSON projections exactly. Both reference snapshots matched. This is orderly process restart, not crash/restore or pod-replacement durability. |
| Rollback | Cluster configuration upgrade and rollback retained registrations and restored liveness. Database schema downgrade was not attempted; destructive downgrade is intentionally disabled. Database transaction/history/grant rollback is covered separately by real PostgreSQL integration tests. |
| Accessibility slice | Keyboard Enter submitted registration; keyboard Space changed theme; connected stale feedback retained the draft. Actual history was inspected in both themes and at 390 CSS pixels without horizontal overflow. Reader token field was empty after connection; local/session storage had no keys. This is not a full screen-reader or contrast certification. |
| Cleanup | Native API/Vite/PostgreSQL stopped, private directory removed, and all three listening ports were confirmed closed. Reloaded and closed the owned browser tab. Cluster runner reported Helm teardown and owned-cluster removal; no ambient cluster or database was used. Ordinary image/build caches can remain. |

The first native runner attempt hit the Unix socket pathname length limit before
server startup; shortening its private directory prefix resolved it. During the
browser outage exercise, PostgreSQL was initially restarted without its explicit
port and remained unavailable to the API; it was stopped and restarted with the
original address before recovery was asserted. A captured-output pipe initially
held the restart command open; the runner now redirects restart output to its
private log, and the unattended repeat verifies that correction. These were
acceptance harness/setup corrections, not application defect fixes.

## Reproduction

Use the frozen environment, pinned Bun 1.4.5 on process-local PATH, and an explicitly
selected PostgreSQL binary directory. No global tool, kubeconfig or container
configuration needs changing.

```sh
make bootstrap
uv run --frozen python scripts/accept_registration.py \
  --postgres-bin "$PASSISH_POSTGRES_BIN" \
  --evidence /tmp/registration-native.json --checks --hold
```

The runner creates a new local server, separate database roles, explicit migration,
real REST/MCP assertions and both reference products. It prints only private run
directory and loopback origins. In Orca, open its web origin and expand Local
development session. Read the generated owner token from the private `tokens.json`
file, fill the password field privately and connect; never publish that file or
paste its content into evidence. Select Synthetic Reference and each product.

Reproduce the browser sequence:

1. In Overview, register a new product and its system/environment, then submit an
   already registered product key. Confirm the duplicate action and unchanged history.
2. Open Rename on shop and enter a draft. Use a second authenticated REST client to
   rename that product at its displayed revision. Submit the browser draft, read
   current state, verify retained input and explicitly submit again.
3. Switch products in History and verify that each timeline contains only its
   selected product's entity IDs. For the response race, delay completion of one
   actual systems fetch, switch A→B→A, update the server independently and release
   the old response; inspect the displayed revision.
4. Create an organization and inspect the new empty scope. Connect the reader token,
   check member-only scope and absent write forms. Inspect 390-pixel layout, both
   themes and keyboard submission/focus. Stop only the owned PostgreSQL process to
   observe unavailable feedback, then restore its explicit original port/socket.
5. Reload/close the owned browser tab and write an empty `finish` file inside the
   printed private directory. The runner compares snapshots across API/database
   restart, stops its processes, removes its private directory and writes sanitized
   JSON to the requested evidence path. Without `--hold`, it runs unattended.

Run the separate container lifecycle using the documented prerequisites:

```sh
uv run --frozen python deploy/local.py --registry --build-dns 1.1.1.1
make check
make infra-check
make audit
```

For real PostgreSQL integration tests, point `PASSISH_TEST_ADMIN_URL` only to an
explicitly owned disposable server. No database URL, credential or local path is
retained in the evidence files.

## Combined checks

Frozen bootstrap, `make check`, `make infra-check` and `make audit` passed. The
combined suite included 115 Python tests with real PostgreSQL (no database skips),
47 web tests, five TypeScript client tests, lint/format/types, production web build,
strict Zensical and rendered-link checks. Infrastructure had 22 passing tests.
Audits reported no known vulnerabilities; they are point-in-time results. Helm
ignored an incompatible preinstalled plugin while chart checks passed.

The first browser journey used ambient Node 24.24.0 tooling. The final automated
repeat and combined checks use the repository-pinned Node 26.15.0 alongside Bun
1.4.5; the runner now checks both versions. The initial browser tooling difference
is recorded rather than presented as pinned-toolchain evidence. A subsequent actual
Orca UI run under the pinned Node/Bun stack reconnected the owner, selected both
reference histories and confirmed 390-pixel no-overflow behavior before closing
the owned tab. Browser runtime
was Orca Chromium 156.0.8078.129 / Electron 45.6.1. Container tooling was Podman
6.1.4 client / 6.0.2 server, kind 0.33.0, kubectl 1.37.4 and Helm 4.3.3; uv was
0.13.15. No global installation was changed.

The documentation privacy check now decodes binary evidence with replacement,
retaining ASCII pattern scanning instead of failing on PNG bytes. A temporary
PNG with a synthetic forbidden credential marker was rejected and removed;
visual review remains required for image content.

## Retained evidence and limits

* [Native run and exact final projections](evidence/registration-native.json).
* [Unattended repeat](evidence/registration-repeat.json).
* [Stale draft, dark theme](assets/registration-acceptance/stale-dark.png).
* [Read-only booking history, narrow light theme](assets/registration-acceptance/booking-mobile-light.png).

| Capture | SHA-256 |
|---|---|
| booking-mobile-light.png | `1f66ed58fcb157238118e51c8570b967ff530c51d5d71f2c2b917c42172387e5` |
| stale-dark.png | `1529ec0f01d03f700e7aac06d808b59cc8a8ec1f751fa6dc1343e85d35ec50d9` |

Screenshots were visually inspected before inclusion and contain only synthetic
records and an empty/collapsed credential field. Hashes and combined check results
are recorded with the acceptance PR. The automation does not capture raw headers,
SQL connection strings, browser network dumps or private machine configuration.

Passing this bounded local registration journey is independent evidence for the
listed #14/#17 criteria. It does not validate autonomous agents, broaden opportunity
acceptance or change V003. PostgreSQL pod replacement still loses emptyDir data;
production identity, enforced NetworkPolicy, crash/restore, persistent deployment,
other browser engines and full manual assistive-technology review remain untested.
Maintainers own final acceptance, lifecycle/Project reconciliation and issue closure.
