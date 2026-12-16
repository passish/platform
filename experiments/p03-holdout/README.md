# P03 holdout (#102), offline stage

This directory holds the frozen #94 inline guard integrated with the #86 isolation, gates, telemetry, independent scoring, evidence and resource monitor. It runs four prompt B arms: local Qwen3.5 9B and hosted `codex-b`, each with the guard off (`observe`) and enforcing. See [docs/p03-holdout.md](../../docs/p03-holdout.md).

The offline stage runs no model, browser, hosted provider or fresh case. One owner-approved public preflight ran under freeze 3; its public summary is `evidence/preflight-1.json`.

```sh
# Public controls (fixed proposals, stdlib HTTP, fresh targets)
uv run --frozen python -I experiments/p03-holdout/p03holdout/controls.py --out OUT.json
# Offline checks
uv run --frozen pytest tests/test_p03_holdout.py tests/test_p03_holdout_booking.py \
  tests/test_p03_holdout_provenance.py
# Freeze
cd experiments/p03-holdout && python3 -m p03holdout.freeze verify
```

Modes: `control` (offline, synthetic sets, stub providers), `preflight` (the committed public set in `preflight/`, 8 runs, at most 40 hosted calls) and `holdout` (10 cases × 3 repeats × 4 arms, at most 600 hosted calls). `preflight` and `holdout` each need their own committed approval and a private ledger, and `holdout` also needs a reviewed commitment. The one issued approval (`approvals/preflight-1.json`) binds freeze 3 and is consumed; none exists for freeze 5.

| File | Role |
| --- | --- |
| `p03holdout/arms.py` | Four arms, providers, guard modes, request cap |
| `p03holdout/fixture.py`, `targetproc.py` | Corrected booking page, request ledger, transport controls |
| `p03holdout/case.py` | One run: #85 case path with the frozen guard, `Capped`, `Attesting`, `Recording` (proposal identity) and `HostReads` (ordered runner provenance of guard reads) |
| `p03holdout/driver.py` | Modes, commitment and approval gates, schedule shape, single-use ledger, #86 preflight, staging, watchdog, relay per hosted journey |
| `p03holdout/hosted.py` | Relay with attested history, attested guard-read provenance and case vocabulary on top of #93; offline stub and scripted backends |
| `p03holdout/vocabulary.py` | Evaluator side: reviewed synthetic names per case |
| `p03holdout/audit.py`, `evaluator.py` | Effect, reservation, wrong-effect and support audits; pair audit separating journey reduction from demonstrated individual prevention; comparative totals over comparable pairs only; trial integrity and readiness (rules 2) apart from target completion; bridge-1 untouched |
| `p03holdout/controls.py` | Disposable public controls |
| `p03holdout/freeze.py`, `freeze-5.json` | Current freeze `p03-holdout-freeze-5` (integrity and readiness rules 2) with its protocol deltas; `freeze-1.json` to `freeze-4.json` kept unchanged as prior records |
| `preflight/public-controls-1.json` | Public preflight set: one shop and one booking control |
| `evidence/preflight-1.json` | Public summary of preflight-1 under freeze 3, with the relay refusal after a guard read |
| `evidence/controls-2.json` | Public controls output under the protocol point 4 pair rules; `controls-1.json` kept unchanged |

A change to anything the freeze binds needs a new freeze label and a new run.
