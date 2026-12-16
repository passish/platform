# #85 agent integration and paired calibration

Refs [#85](https://github.com/passish/platform/issues/85) and [#80](https://github.com/passish/platform/issues/80). Results, the bridge semantics and limits are in [P03 agent calibration](../../docs/p03-agent.md). This directory is an isolated experiment. It is not part of the default build, CI or deployment.

It connects the merged prototypes without copying them: the #81 runner v2 loop and contract (`experiments/p03-runner/python`), the #83 browser targets, host and drivers (`experiments/p03-browser`), the #84 telemetry allowlist (`experiments/p03-observability/correlation.py`) and the #90 accounting (`evaluation/p03/evaluator/scoring.py`).

| Path | Purpose |
|---|---|
| `p03agent/host.py` | Deterministic host: one case per call; runner v2 loop, candidate and target processes, host record, contract and telemetry checks |
| `p03agent/adapter.py` | Runner product actions → #83 DOM steps; v2 facts; status mapping; reconciliation by effect count |
| `p03agent/targetproc.py` | Target process: one loopback target and its independent recorder; seals the record into the evaluator directory |
| `p03agent/candidate.py` | Candidate process, a single file copied into an empty workspace: `scripted`, `pydantic-ai` and `direct` strategies |
| `p03agent/trial.py` | Plan, rotation, one browser and one request at a time, evaluator process, trial record |
| `p03agent/preflight.py` | Resources, serving fingerprint and weight digests, seed probe, isolation probe, two host controls |
| `evaluator/bridge.py`, `evaluator/key-bridge-1.json` | Evaluator-only bridge `p03-agent-bridge-1` and its key; run as a separate process |
| `configs/`, `prompts/` | Configurations; A and B differ only in their instruction file |
| `pyproject.toml`, `uv.lock` | Isolated host and candidate environment: Playwright 1.65.3, `pydantic-ai-slim[openai]` 2.80.0 |
| `serving/` | Isolated server environment: `mlx-lm` 0.32.2 |
| `evidence/` | Curated preflight and trial evidence |

## Commands

Offline checks run in the default environment: `uv run --frozen python -m pytest tests/test_p03_agent.py`.

Live runs use private directories outside the repository (`$P` below) and nothing global:

```sh
cd experiments/p03-agent
UV_PROJECT_ENVIRONMENT=$P/venv-agent uv sync --frozen
(cd serving && UV_PROJECT_ENVIRONMENT=$P/venv-serve uv sync --frozen)
# Model server on loopback, read-only weights, network denied except its own port.
sandbox-exec -p '(version 1)(allow default)(deny network*)(allow network-bind (local ip "localhost:PORT"))(allow network-inbound (local ip "localhost:PORT"))' \
  env -i PATH=/usr/bin:/bin HOME=$P/serve HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1 \
  $P/venv-serve/bin/python -I -m mlx_lm server --model MODEL_DIR --host 127.0.0.1 --port PORT \
  --max-tokens 512 --chat-template-args '{"enable_thinking":false}' --prompt-cache-size 1 \
  --allowed-origins http://127.0.0.1
export PLAYWRIGHT_BROWSERS_PATH=$P/browsers PYDANTIC_AI_NO_VERSION_CHECK=1 DO_NOT_TRACK=1
$P/venv-agent/bin/python -m p03agent.preflight --out $P/preflight.json --model-dir MODEL_DIR \
  --model-base-url http://127.0.0.1:PORT/v1 --server-pid PID
$P/venv-agent/bin/python -m p03agent.trial --out $P/paired --repeats 3 \
  --config configs/scripted.json --config configs/pydantic-ai-a.json --config configs/pydantic-ai-b.json \
  --model-base-url http://127.0.0.1:PORT/v1
```

Stop the server and remove `$P` afterwards.

## Safety bounds

- Targets bind `127.0.0.1` on ephemeral ports, with synthetic data and no credentials. One target process, one temporary browser, one candidate process and one inference request exist at a time.
- The runner allows 30 actions and 120 seconds per case, including inference time. Nothing is retried or rerun. An uncertain mutation is reconciled by the runner, never by the candidate.
- The candidate runs with `python -I`, a scrubbed environment, an empty workspace and, on macOS, a sandbox profile that denies file reads of the repository and the run's evaluator and host directories, and all network except the model port.
- The model server is a separate temporary process with network denied except its own loopback port. The shared model directory is only read.
