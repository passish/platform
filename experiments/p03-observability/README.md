# #84 V005 trial: local OpenTelemetry sink and reference correlation

Refs [#84](https://github.com/passish/platform/issues/84) and [#80](https://github.com/passish/platform/issues/80). Results, limits and the Langfuse prerequisite review are in `docs/p03-observability.md`. This directory is an isolated experiment. It is not part of the default build, CI or deployment, and nothing in `apps/` or `packages/` imports it.

## What it runs

| File | Purpose |
|---|---|
| `correlation.py` | Standard library only. Synthetic missions as instruction streams with versioned envelopes, the attribute allowlist with fixed-reason rejection counters, closed metric labels, the marker scan, the write-ahead reference log with `compare`, and `convert_runner` from the #81 draft `p03.runner.v1` envelopes to telemetry spans |
| `otel_sink.py` | OpenTelemetry SDK spans and metrics into in-memory exporters, in an `allowlisted` mode and a deliberately careless `naive` control |
| `run.py` | Runs every case for both modes and products, the cardinality and overhead measurements and two SDK-default controls, then prints sanitized JSON |
| `tests/test_otel_sink.py` | Offline tests in this environment |
| `evidence/` | Recorded runs. `r20261216.json` was recorded at `80ef02176f29`; a test checks that the current code reproduces its deterministic results |

Cases: `success`, `retry` (transient failure before any side effect, then attempt 2), `timeout` (provider timeout, mission blocked, no automatic rerun) and `lost_span` (the target commits, the worker is lost before acknowledging, attempt 2 reconciles). Each step payload carries synthetic markers for a credential, a prompt, a tenant payload and a target payload. `run.py` also sets an operator-environment marker in `OTEL_RESOURCE_ATTRIBUTES`.

The root tests `tests/test_p03_telemetry_correlation.py` (reference, allowlist and comparison), `tests/test_p03_telemetry_runner.py` (runner-layer conversion) and `tests/test_p03_telemetry_evidence.py` (invariants of committed evidence and isolation from the default build) run in the ordinary `make check` without the SDK.

## Safety bounds

- No exporter package is installed. Spans and metrics stay in process memory and are discarded at exit.
- `run.py` replaces `socket.connect`, `socket.create_connection` and `socket.getaddrinfo` with a guard that refuses and counts every attempt, and sets `OTEL_*_EXPORTER=otlp` with an endpoint on a reserved documentation address. A test checks that the guard does catch a connection attempt.
- Providers are built with an explicit sampler, resource and span limits and are never registered globally.
- Evidence holds counts and labels only. `run.py` refuses to print evidence that contains a marker.

## Environment

| Item | Version |
|---|---|
| Python | 3.15.3 (CPython) |
| `opentelemetry-api`, `opentelemetry-sdk` | 1.46.1, Apache-2.0, uploaded 2026-12-04 |
| `opentelemetry-semantic-conventions` | 0.67b1, pinned exactly by the SDK |
| `pytest` (tests only) | 9.2.0 |

`uv.lock` is hash-locked with a seven-day `exclude-newer` cooldown. Compatibility exception: upstream versions the semantic conventions package as `0.NNbN` for every release, including those shipped with stable SDKs. It is accepted only because the stable SDK pins it exactly.

## Commands

```sh
cd experiments/p03-observability
uv run --frozen pytest
uv run --frozen python run.py --revision "$(git rev-parse --short=12 HEAD)" > evidence/rYYYYMMDD.json
```

`--missions` (default 400) and `--rounds` (default 7) size the cardinality and overhead runs. The first `uv run` creates a local `.venv` from the uv cache or the package index. After that, runs need no network access.
