# #93 optional Pydantic AI Codex pilot

Refs [#93](https://github.com/passish/platform/issues/93), [#85](https://github.com/passish/platform/issues/85) and [#80](https://github.com/passish/platform/issues/80). Results and limits are in [P03 Codex pilot](../../docs/p03-codex.md). This directory is an isolated, optional experiment. It is not part of the default build, required checks, CI or any launch path, and it adds no dependency: it runs in the #85 environment (`experiments/p03-agent/uv.lock`, `pydantic-ai-slim[openai]` 2.80.0).

It reuses #85 unchanged: host, candidate (`direct` strategy, instruction revision B), browser targets, runner, telemetry check and evaluator bridge. Only the inference endpoint differs.

| Path | Purpose |
|---|---|
| `p03codex/allowlist.py` | Rebuilds the candidate's two messages from typed parts and forwards only byte-identical bodies |
| `p03codex/relay.py` | Trusted provider process: loopback endpoint, budget, halt on first failure, sanitized ledger, official `OpenAICodexModel` |
| `p03codex/pilot.py` | Smoke, one shop defect, one booking defect; one relay per phase; curated evidence |
| `configs/codex-b.json` | #85 `direct-b` with the hosted model name |
| `evidence/` | Curated pilot evidence |

## Boundaries

- The candidate is sandboxed as in #85: empty workspace, scrubbed environment, file reads of the repository and run directories denied, network denied except the relay's loopback port.
- The relay is the only process with outbound network. It forwards only what the allowlist rebuilds: the public synthetic task and the observation history in the v2 fact vocabulary. It sends no tools and no sampling settings, with SDK retries 0, output retries 0 and one request per proposal.
- The provider loads the standard Codex CLI login by itself. This code never opens, prints, copies or passes it. Token refresh is refused, so the CLI's stored login is not made stale. The relay's sandbox denies writes to the login directory.
- Budgets: smoke 1, shop 9, booking 10 hosted requests. The ledger caps the total at 20 across relay processes. The first provider failure halts all later phases. There is no retry, fallback provider or API key path.
- The hosted backend requires the macOS sandbox and refuses `--no-sandbox` before any relay starts. The stub backend is portable.
- Evidence is always written. The pilot exits nonzero when execution integrity fails: a skipped phase, a provider halt, a relay refusal, a phase error, a failed trial or evaluator, or a missing or bad case record. Model performance, including claim mismatches, is reported separately and does not affect the exit status.
- The ledger and evidence hold only outcome categories, latency, token counts, the served model name and digests. They contain no message or reply text, headers, account data, error bodies or local paths.

## Commands

Offline checks run in the default environment: `uv run --frozen python -m pytest tests/test_p03_codex.py`. Set `P03_CODEX_PYTHON` to the private interpreter below to include the library test against a mock transport.

The live pilot uses a private directory `$P` outside the repository and nothing global:

```sh
cd experiments/p03-agent
UV_PROJECT_ENVIRONMENT=$P/venv uv sync --frozen
PLAYWRIGHT_BROWSERS_PATH=$P/browsers $P/venv/bin/python -m playwright install chromium-headless-shell
cd ../..
PLAYWRIGHT_BROWSERS_PATH=$P/browsers $P/venv/bin/python -I experiments/p03-codex/p03codex/pilot.py \
  --work $P/work --backend codex --model gpt-5.6-luna --python $P/venv/bin/python \
  --evidence experiments/p03-codex/evidence/pilot-DATE.json
```

It requires an existing Codex CLI login with a subscription and at least 20 GiB free. Remove `$P` afterwards.
