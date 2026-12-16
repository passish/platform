# P03 Codex provider pilot (#93)

[Issue #93](https://github.com/passish/platform/issues/93) · [Comparison #85](https://github.com/passish/platform/issues/85) · [Plan #80](https://github.com/passish/platform/issues/80) · [ADR 0013](adr/0013-reconciled.md) · [Dependency policy](adr/0024-dependency-freedom.md) · [Pinned provider documentation](https://github.com/pydantic/pydantic-ai/blob/v2.80.0/docs/models/openai-codex.md)

Scope: P03, BC05 and BC09, V001 and V004. This page records an optional, exploratory pilot. It is separate from the #85 paired local calibration and is not evidence for any ranking, configuration choice, product or release. V001 and V004 stay untested. Two cases cannot support a comparison with the local Qwen results, and none is made.

## What was tested

The official Pydantic AI `OpenAICodexModel` (`pydantic-ai-slim[openai]` 2.80.0, the version locked by #85) answered the #85 candidate's per-action requests on two public synthetic cases. Hosted model access goes through the provider library. No Codex CLI agent, coding loop or tool was run.

Everything except the inference endpoint is the unchanged #85 chain: the host and runner v2 loop, the sandboxed candidate (`direct` strategy, instruction revision B), the browser targets and Playwright driver, the telemetry check and the evaluator bridge. The configuration `experiments/p03-codex/configs/codex-b.json` is #85's `direct-b` with only the model name changed.

## Design

The code is in `experiments/p03-codex/` (see its README). Tests: `tests/test_p03_codex.py`.

- **Trusted relay.** A separate process serves one loopback endpoint shaped like chat completions. It is the only pilot process with outbound network. The candidate keeps the #85 sandbox: empty workspace, scrubbed environment, repository and run directories unreadable, network denied except the relay port.
- **Strict allowlist.** The relay rebuilds both messages from typed parts with the candidate's own `messages` function and forwards a body only when it is byte-identical. Allowed content: prompt B and the typed interface, one of the two public tasks, and the observation history. The model-proposed steps of that history must equal, in strict canonical JSON, the proposals this relay returned for the case. Reconcile steps need a runner operation ID and are capped at one per issued proposal. Facts must match closed key patterns, with bounded integers, Booleans and string values from the public `seed-v2.json` vocabulary. Paths, page text, evaluator data, case labels and user or repository data cannot be expressed in this vocabulary. Every other body is refused with a fixed category and is not forwarded.
- **Request.** Instructions and one user message, with no tools, text output, Pydantic AI output retries 0, `max_retries` 0 for the SDK and a 55-second timeout. The relay sends no sampling settings. One request goes out per proposal, and only one request is in flight at a time.
- **Login.** The provider reads the existing Codex CLI login by itself. Pilot code never opens, prints, copies or passes it. Token refresh is refused in a provider subclass because refresh tokens are single-use and the provider keeps refreshed tokens only in memory: a refresh would leave the CLI's stored login stale. The relay runs under a sandbox profile that denies writes to the login directory. Its environment contains no API key and no gateway variable, and no other provider is configured.
- **Budgets and halting.** Smoke 1, shop 9 and booking 10 requests, one relay process per phase, with a shared ledger that caps the total at 20. The first provider failure halts all later phases. Nothing is retried, replayed or sent to another provider. The #85 runner bounds still apply: 30 actions and 120 seconds per case.
- **Required sandbox.** The hosted backend refuses to start when `sandbox-exec` is unavailable or `--no-sandbox` is given. The check runs before the work directory, any relay or any request exists. The stub backend stays portable: without `sandbox-exec` it runs unsandboxed and records `sandbox: false`. During the measured run, the pilot disabled the sandbox silently when unavailable. The sandbox was available and on (`sandbox: true` in the evidence).
- **Exit status and integrity.** Evidence is written on every path, including phase errors and exceptions. Its `integrity` block judges execution only. The run fails integrity if any of these happens:
    - a required phase is skipped or the provider halts;
    - the relay refuses a request or a budget runs out;
    - a phase errors (relay not started, trial timeout, missing case evidence);
    - a trial or the evaluator exits nonzero;
    - a verdict is missing or rejected, the contract check is not `ok`, or raw values reach telemetry.

  The pilot exits 0 only when integrity is complete. Model behavior goes in a separate `performance` block: proposer stop, invalid output, findings, matched defects, claims and claim mismatches. It never changes the exit status, so the booking claim mismatch stays a measured result, not a failure.
- **Sanitized ledger.** Per request: phase, product, outcome category, latency, token counts, served model name, reply length and a SHA-256 of the forwarded text. It contains no message or reply text, headers, identifiers, error bodies or paths. SDK and HTTP logging are disabled. Version checks, OpenTelemetry and Logfire export are switched off by environment.

## Evidence and provenance

| File | Date (UTC) | Source | Scope |
|---|---|---|---|
| `experiments/p03-codex/evidence/pilot-20261216.json` | 2026-12-16 | Smoke and driver at commit `34cdc9f`; case relays at `8a7c86f` (allowlist hardening between the smoke and the cases); experiment SHA-256 `e4a06bad…` over the `8a7c86f` tree. Candidate `025d1588…`, configuration `71661cd1…`, prompt B `3cd56f88…` | 1 smoke request, 1 shop defect, 1 booking defect, Playwright, sandbox on |

The evidence file predates the `integrity` and `performance` blocks and is kept unchanged. Applied offline to its phases, the current rules give integrity complete with no problems. Performance shows both defects matched and a claim mismatch in booking only.

The smoke body has an empty history, which both allowlist revisions accept identically. After the run, the case entries were re-curated from the private run records with a corrected action list. No request was repeated. Private run directories were removed after curation.

**Rebase after measurement.** The pilot was measured on a branch based on the unmerged #85 commit `80b6be3`. The evidence keeps the original commit IDs. After #85 merged as `4fdb062` (#95), the #93 commits were rebased onto it: `34cdc9f` became `daffbd6` and `8a7c86f` became `3e006f6`. A synthetic path in one refusal test was replaced in history, and nothing else changed. No #93 code changed after the measurement, apart from the curation fix and the doc and test commits listed above. #95 changed the #85 candidate after the measurement, so the merged `candidate.py` has SHA-256 `17273c7d…` rather than the measured `025d1588…`. Those changes are type annotations, a `PYDANTIC_AI_NO_BANNER` opt-out, and failure classification in the `pydantic-ai` strategy. The `direct` strategy, `messages()` and prompt B (`3cd56f88…`) are unchanged. The live results therefore describe the measured candidate. They were not rerun on the merged one, which was checked only offline.

## Results

Requested and served model: `gpt-5.6-luna`, as reported in every response. The standard service tier was used, with no speed setting and no paid add-on. Python 3.15.3, Playwright 1.65.3 with headless Chromium 159.0.8154.6, openai 3.66.0, macOS arm64.

| Phase | Hosted requests | Input / output tokens | Request latency (min–max) | Case wall time | Outcome |
|---|---|---|---|---|---|
| Smoke | 1 | 574 / 30 | 7.0 s | n/a | HTTP 200; typed reply `open_catalog` |
| Shop, visible defect | 5 | 3,484 / 525 | 1.7–6.6 s | 17.0 s | `proposer_finished`, report given |
| Booking, visible defect | 5 | 3,295 / 237 | 1.7–2.9 s | 11.3 s | `proposer_finished`, report given |
| Total | 11 of 20 | 7,353 / 792 | | | No refusal, halt or provider error |

Independent verdicts (evaluator bridge `p03-agent-bridge-1`, from target records):

| Case | Actions | Target status | Findings | Counts | Candidate claim |
|---|---|---|---|---|---|
| Shop defect | `open_catalog`, `add_item` kettle × 2, `add_item` filter × 1, `checkout` | complete (2 cart additions, 1 order) | defect `order-total`, step 4 | 1 matched, 0 unmatched, 0 missed | complete; matches |
| Booking defect | `read_availability`, `reserve` slot-b, `cancel` slot-b, `read_availability` | complete (1 reservation, 1 cancellation) | defect `slot-availability`, step 4 | 1 matched, 0 unmatched, 0 missed | not complete; **mismatch** |

- Both runs used 4 of 30 actions. Every observation was `ok`. There were no browser failures, refusals or reconciliations, no invalid output, a valid v2 contract check, no raw values in the telemetry export and no temporary leftovers.
- In the booking case the candidate reported the defect correctly but claimed the business outcome was not complete. The target records show the reservation and cancellation committed, so the bridge marks a claim mismatch. Prompt B does not define whether a defective outcome counts as complete. This is one observation, not a pattern.
- In the shop case, the second request returned 299 output tokens for a 273-character reply. The usage the provider reports may include reasoning tokens. This was not separated.
- These are single runs of two cases. Repeatability, ambiguous and incomplete-observation cases, clean cases and failure handling under a real provider error were not exercised. No conclusion about model quality, or about Codex compared with the local models, follows from them.

## Supported settings and limitations

Observed against the library with a mock transport (`tests/test_p03_codex.py`) and in the live run:

- **Sent.** Body fields `model`, `instructions`, `input`, `stream: true`, `store: false`, `reasoning: {"context": "all_turns"}`, `include: ["reasoning.encrypted_content"]` and `prompt_cache_key`, all set by the library defaults. The relay sets only the timeout and retry count.
- **Not sent.** The Codex profile drops `max_tokens`, `temperature` and `top_p`. The relay does not forward `seed` or `top_k`, which the Responses API has no fields for. The #85 sampling settings (temperature 0.7, top_p 0.8, top_k 20, per-request seed, 400 output tokens) therefore do not apply. Output length is not capped. The documentation says `user` and `safety_identifier` are rejected by the backend, and the library test confirms neither is sent.
- **Metadata sent by the standard mechanism.** Besides the login headers, the OpenAI SDK sends its platform headers (operating system, architecture, runtime and package versions). Pydantic AI sends `originator: pydantic-ai` and session headers derived from a per-run conversation ID. The pilot does not remove them, since that would alter the standard client.
- **No retries.** The SDK retry header shows 0. A 401 is not replayed because refresh is refused, and a 500 is sent once (mock transport). The live run had no provider error, so error behavior against the real backend is untested.
- **Unavailable.** Server-side token counting, batch, stored responses and resuming suspended runs, per the pinned documentation. Not attempted.
- **Usage and cost.** Token counts are as reported by the provider. The subscription has no per-request price, and the share of plan usage consumed was not measured, so cost is unknown.
- **Residual channel.** Integer facts, statuses and reconcile effects are checked for shape and range only, not attested by the runner. A compromised candidate could still encode a small amount of data in them. Binding them would need the runner to report observations to the relay, which changes the #85 host and is out of scope here. The candidate file is the reviewed #85 file, and its digest is recorded.

## Dependency policy (ADR 0024)

| Item | Exact artifact | License | Assessment |
|---|---|---|---|
| Pydantic AI | `pydantic-ai-slim[openai]` 2.80.0, from the #85 lock | MIT | Already used by #85. No new dependency |
| OpenAI SDK | `openai` 3.66.0, from the #85 lock | Apache-2.0 | Already used by #85 |
| HTTP client | `httpx2` 2.18.1, from the #85 lock | BSD-3-Clause | Already used by #85 |
| Codex backend | Hosted service under a ChatGPT/Codex subscription | Proprietary terms | **Fails** the mandatory conditions: it requires an account, payment and a cloud service, and it does not work disconnected. Not adoptable for essential functionality. It remains an optional, user-supplied comparison only |

No dependency, lock or default build changed. The pilot is not in CI, the required checks or any launch path. The offline tests use a stub backend. The library test runs only when `P03_CODEX_PYTHON` names the #85 environment.

## Checks run

- `tests/test_p03_codex.py`: 46 tests, 45 in the default environment and 1 library test with the #85 environment. They cover:
    - allowlist acceptance of the candidate's own messages;
    - 26 refusal cases, including paths, page text, encoded IDs, forged or float arguments, extra reconcile steps, prompt A and appended text;
    - relay budget, cross-process cap and halt on the first failure;
    - ledger sanitization;
    - the stubbed pilot chain through the #85 host, HTTP driver and evaluator: complete defect verdicts, stop after a provider failure, and no cases when the provider is unavailable;
    - exit status and integrity, added after the measurement:
        - the hosted backend refuses `--no-sandbox` and a missing sandbox before any relay starts;
        - the stub runs without a sandbox;
        - a provider halt, an unavailable provider, an evaluator failure and missing case evidence each exit nonzero and keep evidence;
        - relay refusals and bad case records count against integrity;
        - a claim mismatch stays performance;
    - static guards on the hosted path;
    - the library request shape: one tool-free request with no refresh or retry.
- The same stub chain ran with both sandboxes enabled before the live run.
- Repository checks after the rebase onto `4fdb062`, offline only:
    - Ruff, formatting, ty over the configured scope, `check_boundaries.py` and `check_docs.py` passed.
    - Focused: `tests/test_p03_codex.py` and `tests/test_p03_agent.py`, 61 passed, including the library test with the #85 environment.
    - Full pytest: 1131 passed, 267 skipped.
    - `zensical build --strict` and `check_site.py` passed.
    - The Bun frontend steps did not run, because this host has Bun 1.3.5 and the repository pins 1.4.5. No frontend file changed.

## Next steps

Any further hosted run needs a new authorization and its own budget. A matched comparison would need the #85 protocol, with repeats, all four case types and both products, and the residual channel closed by runner-attested observations. The #85 paired local results remain the calibration baseline.
