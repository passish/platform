# P03 holdout (#102), offline stage

This directory holds the frozen #94 inline guard integrated with the #86 isolation, gates, telemetry, independent scoring, evidence and resource monitor. It runs four prompt B arms: local Qwen3.5 9B and optional hosted `codex-b`, each with the guard off (`observe`) and enforcing. See [docs/p03-holdout.md](../../docs/p03-holdout.md).

The offline stage runs no model, browser, hosted provider or fresh case.

```sh
# Public controls (fixed proposals, stdlib HTTP, fresh targets)
uv run --frozen python -I experiments/p03-holdout/p03holdout/controls.py --out OUT.json
# Offline checks
uv run --frozen pytest tests/test_p03_holdout.py tests/test_p03_holdout_booking.py
# Freeze
cd experiments/p03-holdout && python3 -m p03holdout.freeze verify
```

| File | Role |
| --- | --- |
| `p03holdout/arms.py` | Four arms, providers, guard modes, request cap |
| `p03holdout/fixture.py`, `targetproc.py` | Corrected booking page, request ledger, transport controls |
| `p03holdout/case.py` | One run: #85 case path with the frozen guard, `Capped` and `Attesting` |
| `p03holdout/driver.py` | Holdout gates, #86 preflight, staging, watchdog, relay per hosted journey |
| `p03holdout/hosted.py` | Relay with attested history and case vocabulary on top of #93 |
| `p03holdout/vocabulary.py` | Evaluator side: reviewed synthetic names per case |
| `p03holdout/audit.py`, `evaluator.py` | Effect, reservation, wrong-effect, support and prevention audits; bridge-1 untouched |
| `p03holdout/controls.py` | Disposable public controls |
| `p03holdout/freeze.py`, `freeze-1.json` | Freeze `p03-holdout-freeze-1` |

A change to anything the freeze binds needs a new freeze label and a new run.
