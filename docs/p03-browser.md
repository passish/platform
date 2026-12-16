# P03 browser prototype (#83)

[Issue #83](https://github.com/passish/platform/issues/83) · [Plan #80](https://github.com/passish/platform/issues/80#issuecomment-7761408995) · [Validation V001](validation.md#v001-browser-intelligence) · [ADR 0013](adr/0013-reconciled.md) · [Dependency policy](adr/0024-dependency-freedom.md)

Scope: P03, BC05 and BC09, D061 and V001. D061 stays proposed and V001 stays untested: this page records a deterministic control and the harness for later comparisons. No model, agent framework or AI strategy was run. Nothing here is product or release evidence.

## What exists

The harness is in `experiments/p03-browser/` (README, `p03browser/`, `p03eval/`). Tests are `tests/test_p03_browser.py` (offline) and `tests/test_p03_browser_live.py` (real browser).

- **Two resettable targets.** A shop and a booking product run as separate loopback HTTP servers with their own state and synthetic seed (revision `p03-browser-v1`). The reference-v1 fixtures in `evaluation/` are not read or changed. Each target appends an effect record for every committed business change. The browser, the action host and the procedures never see these records; the server has no reset, record or answer endpoint. Reset happens in process and restores data and ID counters.
- **Variants.** Each product has `clean`, `defect` (shop overcharges by 100 minor units; a cancelled booking leaves its slot unavailable), `relabel` (changed control wording and section order) and `unavailable` (checkout disabled; cancellation control absent). The booking journey uses two actors, a customer who books and staff who cancel, in separate browser contexts. The customer cannot cancel.
- **Typed action host.** The proposer submits one typed action at a time: `goto`, `click` by role and exact accessible name, `fill` by exact label, or `observe`. Before execution the host checks cancellation, pending reconciliation, the action budget, the time budget, permitted kinds, actors and that a path stays on the product origin. A disabled control is never forced. A click whose acknowledgement does not arrive in time is marked uncertain and blocks further actions until reconciliation. The proposer cannot retry it.
- **Envelope.** `schema_version`, `run_id`, `case_id`, `product`, `attempt`, `step`, `kind`, `payload`, with strictly increasing steps. Observations, candidate findings, target events and verdicts are kept in separate streams.
- **Deterministic control.** Scripted Playwright procedures with literal labels. A missing, ambiguous or disabled control ends the procedure with its original failure. There is no recovery in this strategy.
- **Independent evaluator.** `p03eval` alone reads the answer key. It takes completion from the target's own records, not from the procedure's claim. It reports matched, unmatched, missed (complete runs) and unresolved (incomplete runs) findings with no aggregate score.

## Results

Run `evidence/run-b1b9cc47.json`, 2026-12-16, one host. Eight cases, three repeats with fresh resets and rotated order, plus one lost-acknowledgement case.

| Case | Outcome, 3 of 3 | Target as intended | Findings | Original failure |
|---|---|---|---|---|
| shop-clean | completed | yes | none | none |
| shop-defect | completed | no | `incorrect-total` matched | none |
| shop-relabel | incomplete | no | none | field not found (2nd action) |
| shop-unavailable | stopped as expected | yes | none | control disabled |
| booking-clean | completed | yes | none | none |
| booking-defect | completed | no | `cancelled-slot-unavailable` matched | none |
| booking-relabel | incomplete | no | none | control not found (2nd action) |
| booking-unavailable | stopped as expected | yes | none | control not found |

- No unmatched findings, no missed defects and no disagreement between claims and target records.
- Within each case the observation stream digest was identical across all three repeats.
- **Lost acknowledgement.** The checkout acknowledgement was delayed past the 5-second action timeout. The host marked the action uncertain after 6 actions and refused further actions. Reconciliation from the target records found one committed order, and nothing was retried.
- **Network.** No request left the target origin during the run (0 blocked). A separate live test confirms that requests to a TEST-NET address and to a reserved `.invalid` name are aborted in the browser.
- **Temporary profile.** The run-owned temporary directory was empty after the browser closed and was removed.

The relabel results are the expected weakness of a literal script, not a defect in the targets. They are the cases where later locator recovery has to be measured. The evaluator scores them as incomplete, and a recovering strategy must still complete them with the intended target state.

### Measurements

| Item | Value |
|---|---|
| Platform | Darwin arm64, Python 3.15.3 |
| Playwright | 1.65.3 (PyPI wheel, Apache-2.0). 1.66.0 is inside the 7-day cooldown |
| Browser | chromium-headless-shell 159.0.8154.6 (revision 1255), 209 MiB staged with ffmpeg in a private directory |
| Browser launch | 1608 ms on the first run on this host, 236 ms in the recorded run |
| Case time | Complete journeys 184–245 ms; relabel stops 25–39 ms; unavailable stops 117–191 ms |
| Recorded run | 12.7 s wall time for 24 cases and the lost-acknowledgement case, which waits 7.5 s |
| Memory | 150 MiB maximum resident size reported by `time -l` for the largest reaped process. Browser process memory was not measured |
| Actions | 6 per complete journey against a cap of 30 |

Times are single-host observations, not thresholds.

## Checks run

- `tests/test_p03_browser.py`: 25 offline tests: target rules, reset, effect records, loopback endpoints, variants, host scope and budget refusals, cancellation, lost acknowledgement, failure recording, envelope validation, evaluator counting and rejection, answer-key boundary and import isolation.
- `tests/test_p03_browser_live.py`: 11 real-browser tests: all eight cases, repeatability after reset, lost-acknowledgement reconciliation and blocked external requests. Skipped in the default environment.
- Mutation control: inverting the total check made `shop-clean` report a false finding and `shop-defect` miss its defect. Both live tests failed, and the change was reverted.
- Ruff and formatting over the experiment and tests. ty with all rules as errors over the experiment and both test files against the isolated environment.

## Browser candidates against #80

Registry metadata was checked on 2026-12-16. Documentation claims come from the projects' own repositories. None of these candidates was installed or run, so every operational row is unverified.

| Candidate | Release and license | Local and disconnected operation | Fit and concerns |
|---|---|---|---|
| Playwright Python (control) | 1.65.3, Apache-2.0 | Exercised here with egress denied in the browser. Browser binaries come from the Playwright CDN and must be staged | Deterministic baseline and the adapter for the other Python candidates |
| Pydantic AI with Playwright | `pydantic-ai-slim` 2.81.0, MIT | Documented local models through OpenAI-compatible or Ollama providers. Price updates are fetched only after an explicit call. Logfire is optional and not part of `slim` | Fits the existing host: the model proposes one typed action and the host validates it. Recommended first AI strategy |
| Browser Use | 1.0.12, MIT | `Browser('chromium')` is local. The default `Browser()` provisions a paid cloud browser. Anonymized telemetry is on by default and turns off with `ANONYMIZED_TELEMETRY=false` | Owns its own agent loop and browser session, so host checks have to sit behind its domain restrictions or a custom tool set. It pins `pydantic-ai-slim==2.66.0`, which conflicts with a current Pydantic AI in the same environment |
| Stagehand | 4.5.0 (npm), MIT | Local browser and own model documented. Telemetry export is off unless configured. v4 caching of `act`/`observe`/`extract` needs Browserbase servers and has no local cache | Requires Node 22.18 or later, while the repository allows only Bun as a JavaScript runtime. Its depended-on `@browserbasehq/sdk` was not reviewed. The cloud-only cache removes the documented hybrid path under ADR 0024 |
| Playwright Test Agents | `@playwright/test` 1.66.0, Apache-2.0 | Agent definitions run inside an external loop (VS Code, Claude Code or opencode) with that loop's model | Produces plans, tests and repairs rather than per-action control. The healer can rewrite a generated test, so it may only run against copies, with approved expectations held outside its workspace. Node and Bun compatibility is unverified |

Not assessed: actual telemetry attempts under a disconnected run, transitive licenses and notices, the browser binaries' notices beyond Playwright's bundled `ThirdPartyNotices.txt`, and model quality.

## Next steps for matched agent runs

1. Add a Pydantic AI proposer behind the existing `Host` with a local model served on loopback. Run it per action against the same eight cases and keep its results apart from the scripted control. Record model and weights provenance, settings, prompts, calls, tokens and time.
2. Add a hybrid strategy: the scripted procedure first, and the model called only after a failure. Count each recovery attempt and keep the original failure in the stream. Relabel is the primary case.
3. Add the plan's missing case types before the paired run: an ambiguous requirement and an incomplete observation for each product, plus a layout change that preserves labels.
4. Stage Browser Use in a separate environment with telemetry off and `Browser('chromium')`, then run it against the same targets with the evaluator unchanged. Defer Stagehand and Playwright Test Agents until the Node runtime exception is decided. Neither is blocked on license.
5. Integrate with #81 (agent boundary) and #82 (scoring) before any comparison is reported. Repeat stochastic strategies at least three times with paired resets under the same budgets.

## Untested limits

- One host and one browser engine. Firefox, WebKit and headed mode were not run.
- The control names reported in observations approximate accessible names from labels and text. The host's own locators use Playwright's accessibility queries.
- Every click is treated as potentially state-changing. Navigation-free clicks and in-page updates are not exercised.
- Egress denial covers the browser's page and DNS paths. Chromium background services and the Playwright driver were not observed at the network level.
- Visual-only changes, concurrent actors, session expiry and pages that need JavaScript were not exercised.
- Three repeats of a deterministic script show repeatability of the harness, not of a stochastic strategy.
