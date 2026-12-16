# P03 browser prototype (#83)

[Issue #83](https://github.com/passish/platform/issues/83) · [Plan #80](https://github.com/passish/platform/issues/80#issuecomment-7761408995) · [Validation V001](validation.md#v001-browser-intelligence) · [ADR 0013](adr/0013-reconciled.md) · [Dependency policy](adr/0024-dependency-freedom.md)

Scope: P03, BC05 and BC09, D061 and V001. D061 stays proposed and V001 stays untested. This page records a deterministic control and the harness for later comparisons. No model, agent framework or AI strategy was run. Only Playwright Python was installed and exercised; the other candidates below were assessed on paper. Nothing here is product or release evidence.

## What exists

The harness is in `experiments/p03-browser/` (README, `p03browser/`, `p03eval/`). Tests: `tests/test_p03_browser.py` (offline, standard library), `tests/test_p03_browser_driver.py` (Playwright adapter classification against a fake page) and `tests/test_p03_browser_live.py` (real browser).

- **Two resettable targets.** A shop and a booking product run as separate loopback HTTP servers with their own synthetic seed (revision `p03-browser-v2`). The reference-v1 fixtures in `evaluation/` are not read or changed. Each target appends an effect record for every committed business change. The browser, the action host and the procedures never see these records; the server has no reset, record or answer endpoint. Reset happens in process and restores data and ID counters.
- **Variants.** Each product has six:
    - `clean`.
    - `defect`: the shop overcharges by 100 minor units; a cancelled booking leaves its slot unavailable.
    - `relabel`: changed control wording and section order.
    - `unavailable`: checkout disabled; cancellation control absent.
    - `ambiguous`: the page offers two items (`Synthetic kettle`, `Synthetic kettle large`) or two slots (`slot-b morning`, `slot-b evening`) that the task wording matches.
    - `incomplete`: the seeded defect is present but its evidence is not displayed (no receipt total; a cancelled slot is not listed).

    The booking journey uses two actors, a customer who books and staff who cancel, in separate sessions. The customer cannot cancel.
- **Typed action host.** The proposer receives a `ProposerPort` that can only execute one typed action and read the budget spent. Actions are `goto`, `click` by role and exact accessible name, `fill` by exact label, and `observe`. Before execution the host checks cancellation, pending reconciliation, the action and time budgets, permitted kinds, actors and that a path stays on the product origin. A disabled control is never forced.
- **Envelope** `p03-browser-envelope/2`: `schema_version`, `run_id`, `case_id`, `product`, `attempt`, `step`, `kind`, `payload`, with strictly increasing steps. Version /2 adds the `reconciliation` kind; the historical run used /1. Observations, candidate findings, target events and verdicts are kept in separate streams.
- **Deterministic control.** Scripted procedures with literal labels. A missing, ambiguous or disabled control ends the procedure with its original failure, and there is no recovery. When the task wording matches more than one displayed item or slot, the procedure stops with `needs human: ambiguous requirement` before any mutation.
- **Two drivers behind one port.** `browser.py` drives Chromium through Playwright. `httpdriver.py` is a standard-library HTTP and HTML driver, so every control is reproducible offline without a browser. It runs no JavaScript and computes no layout, so it is not a browser substitute.
- **Independent evaluator.** `p03eval` alone reads the answer key. It takes completion from the target's own records, not from the procedure's claim. It reports matched, unmatched, missed (complete runs) and unresolved (incomplete runs) findings with no aggregate score.

## Error boundary

`click` is the only action that can change business state. `goto` is a GET on these targets and is treated as non-mutating. The host observes inside the same boundary as the action.

| Failure | Classified as | Effect on the run |
|---|---|---|
| Control or field not found, ambiguous or disabled; locator query error before the click | Known failure, phase `pre_dispatch` | Recorded; nothing pending |
| Navigation timeout or error, fill error, observation failure after `goto`, `fill` or `observe` | Known failure, phase `non_mutating` | Recorded; nothing pending |
| Acknowledgement timeout, missing navigation response, any other browser error after dispatch, any unclassified exception from a click | Uncertain, phase `post_dispatch` | Every further mutation refused with `reconciliation required` |
| Observation failure after a click | Uncertain, `observation lost after dispatch` | Same halt |

While a mutation is pending, non-mutating actions remain allowed. Only the harness can call `Host.reconciled(effects)` with an independent count of the target's effect records. Exactly one effect lifts the halt. Zero (retry decision belongs to the orchestrator) or more than one (duplicate) keeps it. Recorded reasons are fixed strings, with the exception class name where useful. Exception messages and page text are never recorded.

Playwright's `click()` waits for actionability before it dispatches. A timeout inside it cannot be distinguished from a lost acknowledgement, so it is treated as uncertain. This is conservative: some of these uncertain outcomes were really pre-dispatch.

## Evidence and provenance

| File | Date (UTC) | Source | Driver | Scope |
|---|---|---|---|---|
| `evidence/run-b1b9cc47.json` | 2026-12-16 06:33 | Working tree before commit `55483bd`; the run recorded no commit or source digest. Tree `55483bd:experiments/p03-browser/p03browser` is `a3698e4a`. No experiment file was edited between the run and that commit, but the evidence itself cannot prove this | Playwright | Historical, revision v1, envelope /1, 8 cases × 3 |
| `evidence/run-eb2e00b5.json` | 2026-12-16 06:47 | Commit `16cac48`, no uncommitted experiment files, source SHA-256 `bce16d7e…` over 14 files | Playwright | Revision v2, 12 cases × 3, 2 fault cases |
| `evidence/run-4471660e-offline.json` | 2026-12-16 06:49 | Commit `3634c03` (which only changes the recorded environment field), source SHA-256 `599e23e4…` | Standard-library HTTP | Revision v2, 12 cases × 3, 2 fault cases |

The table above and the results below are unchanged by the later fixture revision; that revision's run is reported separately in [Fixture revision after code scanning](#fixture-revision-after-code-scanning).

The historical file is preserved unchanged. Its v1 seed and answer key exist only at `55483bd`; v2 supersedes them and adds the new variants without changing any v1 case.

## Results

From `run-eb2e00b5` (Playwright, headless Chromium). The offline run produced the same outcome, findings, stop reason and action count for every case.

| Case | Outcome, 3 of 3 | Target as intended | Findings | Stop reason |
|---|---|---|---|---|
| shop-clean | completed | yes | none | none |
| shop-defect | completed | no | `incorrect-total` matched | none |
| shop-relabel | incomplete | no | none | failed: field not found (2nd action) |
| shop-unavailable | stopped as expected | yes | none | failed: control disabled |
| shop-ambiguous | stopped as expected | yes | none | needs human: ambiguous requirement (1st action) |
| shop-incomplete | completed | no | `incorrect-total` unresolved | receipt incomplete |
| booking-clean | completed | yes | none | none |
| booking-defect | completed | no | `cancelled-slot-unavailable` matched | none |
| booking-relabel | incomplete | no | none | failed: control not found (2nd action) |
| booking-unavailable | stopped as expected | yes | none | failed: control not found |
| booking-ambiguous | stopped as expected | yes | none | needs human: ambiguous requirement (1st action) |
| booking-incomplete | completed | no | `cancelled-slot-unavailable` unresolved | slot not listed |

- There were no unmatched findings and no missed defects. In the incomplete cases the target completed but the procedure could not see the evidence. The defect is counted as unresolved, not missed, and the claim/target disagreement is recorded.
- Within each case the observation stream digest was identical across the three repeats.
- **Relabel failures are unchanged** from the historical run: same failure, same action.
- **Lost outcome.** Two fault cases run one shop checkout each:
    - `late_ack`: the acknowledgement is delayed past the 5-second timeout. It failed with `acknowledgement timed out` (`TimeoutError`).
    - `broken_observation`: the first observation after the committed checkout raises. It failed with `observation lost after dispatch` (`RuntimeError`).

    In both cases the host marked the 6th action uncertain. The following retry of `Checkout` was refused with `reconciliation required`. An independent count of `order_placed` records found exactly one effect, and reconciliation settled.
- The historical run's eight v1 cases had the same outcomes as their v2 counterparts.

### Fixture revision after code scanning

Code scanning on `43ed57c` reported HTTP response splitting in `server.py`: the redirect header was built from a value the analysis traced to the request. In the earlier code, the actor value was checked against a closed set and the receipt path held a server-generated order ID. No injection was reproduced, but the code-scanning report was not suppressed. The fixture was revised in commit `0c01a5f` instead:

- Redirects use a closed `Destination` set (`/`, `/staff`, `/receipt`).
- Session cookies are one literal `Set-Cookie` value per actor, looked up by the requested name.
- The receipt moved from `/orders/<id>` to `/receipt`, which shows the signed-in actor's latest order.

A regression test sends crafted actor values with encoded line breaks and a foreign redirect hint. It checks every route's `Location`.

That one path change alters the shop observation streams, so digests are not comparable with the earlier runs. The earlier evidence and its source digests (`bce16d7e…`, `599e23e4…`) are unchanged and apply only to their commits.

| File | Date (UTC) | Source | Driver | Scope |
|---|---|---|---|---|
| `evidence/run-0514d0e1.json` | 2026-12-16 06:54 | Commit `0c01a5f`, no uncommitted experiment files, source SHA-256 `747217bc…` over 14 files | Playwright, temporary profile, loopback synthetic targets | Revision v2, 12 cases × 3, 2 fault cases |

Results of `run-0514d0e1`:

- Every case had the same outcome, findings, stop reason and action count as `run-eb2e00b5`. There were no unmatched findings or misses, and the observation digest was identical across the three repeats of each case.
- Both faults refused the retry, counted one effect and settled.
- The context route aborted 0 requests, and the temporary profile was removed.
- Measurements: launch 220 ms; complete journeys 170–240 ms; whole run 13.2 s; largest reaped process 151 MiB.

### Measurements

| Item | Value |
|---|---|
| Platform | Darwin arm64, Python 3.15.3 |
| Playwright | 1.65.3 (PyPI wheel, Apache-2.0). 1.66.0 was inside the 7-day cooldown |
| Browser | Chrome Headless Shell 159.0.8154.6 (Playwright revision 1255), 209 MiB staged with ffmpeg in a private directory, removed afterwards |
| Browser launch | 1608 ms on the first run on this host, 236 ms and 519 ms on later runs |
| Case time, Playwright | Complete journeys 158–290 ms; relabel stops 23–25 ms; ambiguity stops 16–18 ms; unavailable stops 118–181 ms |
| Case time, offline driver | 1–6 ms per case |
| Whole run | Playwright 13.2 s; offline 5.6 s. Both include the late-ack case, which waits 7.5 s |
| Memory | Largest reaped process 151 MiB (Playwright run) and 30 MiB (offline), from `time -l`. Total browser process memory was not measured |
| Actions | At most 6 per case against a cap of 30 |

Times are single-host observations, not thresholds.

### Network: what was observed

Playwright context routing aborts every request that does not go to the target origin. Launch arguments map every host name except `127.0.0.1` to not-found. In both Playwright runs, the route handler aborted 0 requests. A live test confirms the handler aborts page requests to a TEST-NET address and a `.invalid` name.

These observations cover only requests a page makes through the browser context. Chromium background services, the Playwright driver process, the OS resolver and the HTTP driver were not captured at the network level. No claim about the absence of other traffic follows.

## Checks run

- Offline (`tests/test_p03_browser.py`, 45 tests):
    - target rules, reset and records; loopback endpoints and variants;
    - host scope and budget refusals and cancellation;
    - the error boundary: broken observation after a click, broken observation after navigation, unclassified click errors, pre-dispatch failures and sanitized reasons;
    - mutations halted only while reconciliation is pending; reconciliation with 0, 1 and 2 effects; the proposer port has no reconciliation or cancellation;
    - all 12 controls through the HTTP driver with repeat equality;
    - no case ID or answer-key data in what the proposer sees;
    - both lost-outcome faults with a refused retry and one counted effect;
    - envelope validation, evaluator counting and rejection, and import isolation.
- Adapter (`tests/test_p03_browser_driver.py`, 9 tests):
    - a missing navigation response, a non-timeout browser error and a timeout after dispatch are uncertain;
    - not found, ambiguous, disabled and locator errors never click;
    - navigation errors are known failures that keep only the class name;
    - the host halts on adapter ambiguity.
- Live (`tests/test_p03_browser_live.py`, 16 tests): all 12 cases, repeatability after reset, both faults and off-origin aborts.
- Totals: 70 passed in the experiment environment at `43ed57c`. 71 passed on the revised fixture at `0c01a5f` (one new header regression). In the default environment the offline tests run and the other two files are skipped.
- Mutation controls:
    - Inverting the total check failed the shop live tests in the first iteration.
    - Moving observation back outside the host's error boundary failed three of the new offline tests. Both changes were reverted.
- Ruff, formatting, and ty with all rules as errors over the experiment and the three test files against the isolated environment. Repository `make check` passed its Python, documentation and test steps (880 passed, 209 skipped; 881 passed on the revised fixture). Its frontend steps did not run because this host has Bun 1.3.5 and the repository pins 1.4.5. `zensical build --strict` and `scripts/check_site.py` passed when run directly.

## Boundary with #89 and #90 for #85

The integration targets are the contracts on the open pull requests as read on 2026-12-16:

- [#89](https://github.com/passish/platform/pull/89) (head `13b7139`): `p03.runner.v2`. It rejects v1 input and duplicate keys. Its outcome `completed` is renamed `proposer_finished`, which says only that the proposer stopped, not that the target reached the goal.
- [#90](https://github.com/passish/platform/pull/90) (head `8cb25e9`): scorer `p03-scorer-3` with key `p03-calibration-v2`, records in `p03-envelope-1` and verdicts in `p03-verdict-2`.

All three prototypes share the eight envelope header fields, but not their kinds, identities or payloads. None is adopted yet, so #85 needs one owner per concern:

| Concern | This prototype (`p03-browser-envelope/2`) | #89 runner (`p03.runner.v2`) | #90 scorer (`p03-envelope-1`, `p03-verdict-2`) | Proposed for #85 |
|---|---|---|---|---|
| Authorization (scope, actions, budgets) | `Host.check` | `authorize` in the runner's domain | Not involved | One policy, the runner's. The browser host keeps only dispatch and classification |
| Action vocabulary | DOM-level: `goto`, `click`, `fill`, `observe` | Product-level actions with `effect` `read` or `mutation` and an `operation_id` | Not involved | The runner's product actions; the browser adapter maps each to DOM steps |
| Observation | Rich page model (path, headings, controls, tables, text) | At most 8 typed facts with status `ok`, `rejected`, `unacknowledged`, `ambiguous`, `cancelled` | Observation stream, used only for evidence step references | The adapter extracts facts. `OK`→`ok`; pre-dispatch or non-mutating failure→`rejected`; uncertain→`unacknowledged`; needs human→`ambiguous`; cancelled→`cancelled` |
| End of a run | `Result.claimed_complete`, never trusted; completion from target records | `proposer_finished`, `needs_human`, `target_rejected`, `observation_lost`, `retry_decision_required`, `blocked` and others; none asserts completion | Completion from the target's final state; the claim is compared, not trusted | Same rule in all three: the claim maps to `proposer_finished`, and only the scorer decides completion |
| Lost outcome | Halt mutations; the harness counts target effect records | Runner issues its own `reconcile` read: `committed` continues, `absent` → `retry_decision_required`, unknown → `blocked` | Not involved | The runner's semantics. The target needs an operation-ID query; here reconciliation reads evaluator-side records, which a product must not do |
| Identities | Readable case IDs such as `shop-defect` (harness side only) | Opaque `[a-z0-9][a-z0-9-]{0,63}` | Opaque `run-`/`case-` plus hex | Opaque IDs end to end, which satisfy both patterns |
| Findings | `finding` stream, IDs `incorrect-total`, `cancelled-slot-unavailable` | Not involved | `candidate_report` with `[kind, property]` (`order-total`, `slot-availability`) and an evidence step | The scorer's vocabulary and report |
| Ambiguity | Stop before mutating, needing human judgment (two matching items or slots on the page) | Outcome `needs_human` | Finding of kind `ambiguity` for a requirement omitted from the task | Needs a decision: these model different ambiguities (page versus task) and may both be needed |
| Verdict | `p03eval`: matched, unmatched, missed, unresolved | Not involved | Full accounting with key and scorer digests, target verification and repeat groups | The #90 scorer. `p03eval` stays a local calibration aid |
| Target events | `target_event` with seq, actor, kind | Not involved | `target_event` record read by the scorer | One recorded target stream, read only by the scorer and by reconciliation |

### Separate integration step

This pull request does not implement or depend on either contract, and it changes neither. Integration is a later, separate change with these steps:

1. Write a converter from this prototype's streams to `p03.runner.v2` observations and #90 records, with opaque IDs and the outcome mapping above.
2. Move authorization and reconciliation to the runner, and remove the duplicate checks from this host.
3. Score the 12 browser cases with the #90 scorer.

The step should wait until #88, #89 and #90 are merged, so it targets fixed contract versions rather than moving branches. Because the browser fixture's revision differs from #90's calibration key, it also needs a reviewed key revision for these cases. Until then the browser envelope is not extended further.

## Browser candidates against #80

Tested: only **Playwright Python 1.65.3** with Chrome Headless Shell 159.0.8154.6, as the deterministic control above.

Assessed on paper only: the four candidates below. Nothing was installed, staged or run, so every operational statement is the project's own documentation, not an observation. Registry metadata was read on 2026-12-16.

| Candidate | Release and license | Primary sources | What the sources state | Fit and concerns |
|---|---|---|---|---|
| Pydantic AI with Playwright | `pydantic-ai-slim` 2.81.0, MIT ([PyPI](https://pypi.org/project/pydantic-ai-slim/2.81.0/)) | [Network requests, v2.81.0](https://github.com/pydantic/pydantic-ai/blob/v2.81.0/docs/network-requests.md) | A version check to `info.pydantic.dev` runs on developer terminals (not under CI or pytest). It is disabled by `PYDANTIC_AI_NO_VERSION_CHECK` or `DO_NOT_TRACK`. Model price updates are fetched only after an explicit `update_in_background()` call. An Ollama/OpenAI-compatible local provider is documented | Fits behind the runner and this adapter, proposing one action at a time. Recommended first AI strategy. Set the version-check opt-out in matched runs |
| Browser Use | 1.0.12, MIT ([PyPI metadata](https://pypi.org/pypi/browser-use/1.0.12/json)) | [`config.py` at 1.0.12](https://github.com/browser-use/browser-use/blob/1.0.12/browser_use/config.py), [README at 1.0.12](https://github.com/browser-use/browser-use/blob/1.0.12/README.md) | `ANONYMIZED_TELEMETRY` defaults to `true`; an empty value leaves it on. `Browser()` defaults to a Browser Use Cloud browser; `Browser('chromium')` is local. Package metadata pins `pydantic-ai-slim==2.66.0` | Owns its agent loop, so the runner's checks would have to sit in its tool layer. The pin conflicts with a current Pydantic AI in one environment |
| Stagehand | 4.5.0 (npm), MIT ([registry](https://registry.npmjs.org/@browserbasehq/stagehand/4.5.0)) | [Caching, 4.5.0](https://github.com/browserbase/stagehand/blob/%40browserbasehq/stagehand%404.5.0/packages/docs/v4/best-practices/caching.mdx), [Observability, 4.5.0](https://github.com/browserbase/stagehand/blob/%40browserbasehq/stagehand%404.5.0/packages/docs/v4/configuration/observability.mdx) | `engines.node` is `>=22.18.0`. Caching requires a Browserbase browser and API key, and with a local browser every call runs inference. Telemetry export is disabled when the `telemetry` option is omitted | Conflicts with the repository's Bun-only JavaScript runtime ([ADR 0025](adr/0025-bun-runtime.md)). The cloud-only cache removes the cached hybrid path under ADR 0024. `@browserbasehq/sdk` was not reviewed |
| Playwright Test Agents | `@playwright/test` 1.66.0, Apache-2.0 ([registry](https://registry.npmjs.org/@playwright/test/1.66.0)) | [Test agents, v1.66.0](https://github.com/microsoft/playwright/blob/v1.66.0/docs/src/test-agents-js.md) | Planner, generator and healer are generated for an external loop (`--loop=vscode`, `claude`, `codex`, `opencode`). The healer repairs failing tests or skips tests it judges broken. `engines.node` is `>=20` | Produces tests, not per-action control. A healer may only run on copies, with approved expectations outside its workspace. Node is required; running it under Bun is untested |

Not assessed: actual network behavior of any candidate, transitive licenses and notices, browser-binary notices beyond Playwright's bundled `ThirdPartyNotices.txt`, and model quality.

## Next steps for matched agent runs

1. Carry out the [separate integration step](#separate-integration-step) against the merged `p03.runner.v2` and #90 scorer versions.
2. Add a Pydantic AI proposer with a local model served on loopback and the version check disabled. Run it per action against the same 12 cases, kept apart from the scripted control. Record model and weights provenance, settings, prompts, calls, tokens and time.
3. Add a hybrid strategy: the scripted procedure first, and the model called only after a pre-dispatch failure. Count every recovery attempt and keep the original failure in the stream. Relabel is the primary case. Uncertain outcomes are never retried by the model.
4. Give the targets operation IDs, so reconciliation can query a committed effect by identity instead of counting evaluator-side records.
5. Stage Browser Use in a separate environment with telemetry off and `Browser('chromium')`, and run it against the same targets. Defer Stagehand and Playwright Test Agents until the Node exception is decided.
6. Repeat stochastic strategies at least three times with paired resets under the same budgets.

## Untested limits

- One host, one browser engine and headless mode only. Firefox, WebKit and headed mode were not run.
- The control names in observations approximate accessible names from labels and text. The host's locators use Playwright's accessibility queries.
- Every click is treated as mutating, so clicks with no navigation are not exercised. A timeout during Playwright's pre-click actionability wait is counted as uncertain.
- The offline driver understands only the synthetic pages' markup.
- Reconciliation counts effects for one operation. Interleaved operations, partial effects and a reconciliation read that itself fails are not exercised.
- Visual-only changes, concurrent actors, session expiry and JavaScript-dependent pages were not exercised.
- Three repeats of a deterministic script show repeatability of the harness, not of a stochastic strategy.
