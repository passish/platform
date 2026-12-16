# #83 browser prototype: synthetic targets, typed action host, scripted control

Refs [#83](https://github.com/passish/platform/issues/83) and [#80](https://github.com/passish/platform/issues/80). Results, the candidate assessment and limits are in [P03 browser prototype](../../docs/p03-browser.md). This directory is an isolated experiment. It is not part of the default build, CI or deployment, and it uses no model.

| Path | Purpose |
|---|---|
| `pyproject.toml`, `uv.lock` | Isolated hash-locked environment: `playwright==1.65.3`, `pytest==9.2.0` |
| `seed-v2.json` | Synthetic seed, revision `p03-browser-v2`. Separate from `evaluation/data/v1.json`, which is unchanged. The historical v1 seed is at commit `55483bd` |
| `p03browser/targets.py` | Shop and booking targets: state, variants, business rules, append-only effect records |
| `p03browser/server.py` | Loopback HTTP adapter, one product per server, no reset, record or answer endpoint |
| `p03browser/envelope.py` | Versioned JSON envelope with monotonic steps and separate streams |
| `p03browser/host.py` | Typed actions, proposer port, scope, actor and budget checks, error boundary and reconciliation halt |
| `p03browser/browser.py` | Playwright adapter: the only module that imports Playwright |
| `p03browser/httpdriver.py` | Standard-library HTTP driver for offline controls; not a browser |
| `p03browser/procedures.py` | Deterministic scripted control with literal labels and no recovery |
| `p03browser/run.py` | Harness: reset, rotate, run, evaluate, write curated evidence |
| `p03eval/` | Independent evaluator and `answers-v2.json`. Only `run.py` calls it, after the procedure ends |
| `evidence/` | Curated run evidence. Provenance per file is in the results page |

Standard library only, apart from Playwright in `browser.py`.

## Commands

From the repository root, the offline tests and the offline controls run in the default
environment, where the driver and live tests are skipped:

```sh
uv run --frozen python -m pytest tests/test_p03_browser.py tests/test_p03_browser_driver.py tests/test_p03_browser_live.py
cd experiments/p03-browser
uv run --frozen --project ../.. python -m p03browser.run --driver http --repeats 3 --evidence <private>/offline.json
```

Live runs need the isolated environment and a run-owned browser directory. Stage the
pinned headless shell once, outside the repository, then run the tests and the harness:

```sh
cd experiments/p03-browser
export PLAYWRIGHT_BROWSERS_PATH=<private>/browsers
uv run --frozen python -m playwright install --only-shell chromium
uv run --frozen python -m pytest ../../tests/test_p03_browser.py ../../tests/test_p03_browser_driver.py ../../tests/test_p03_browser_live.py
uv run --frozen python -m p03browser.run --driver playwright --repeats 3 --evidence <private>/run.json
```

Remove `<private>` afterwards. The harness points `TMPDIR` at a run-owned directory so the
launch profile lands there, checks it is empty after the browser closes and removes only
that directory. It reports leftovers instead of deleting them by pattern.

## Safety bounds

- Targets bind `127.0.0.1` on ephemeral ports. Data is synthetic; actors are names, with no credentials.
- Chromium runs headless with a temporary profile. Every page request outside the target origin is aborted by a context route, service workers are blocked and `--host-resolver-rules` maps every host except `127.0.0.1` to not-found. Traffic outside the browser context (background services, the driver process) is not observed.
- The host allows 30 actions and 120 seconds per case. Refused proposals spend budget. Nothing is retried. After any uncertain click, mutations stay refused until the harness reconciles from the target's effect records.
- Evidence keeps source provenance (commit, uncommitted path count, source digest), versions, outcomes, counts, digests and timings. It never records page text, ports, paths or the answer key.
