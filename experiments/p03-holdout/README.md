# P03 holdout (#102)

This directory holds the frozen #94 inline guard integrated with the #86 isolation, gates, telemetry, independent scoring, evidence and resource monitor. It runs four prompt B arms: local Qwen3.5 9B and hosted `codex-b`, each with the guard off (`observe`) and enforcing. See [docs/p03-holdout.md](../../docs/p03-holdout.md).

The offline stage runs no model, browser, hosted provider or fresh case. Four owner-approved executions each ran once, and only aggregate public summaries are kept here:

- public preflight-1 under freeze 3 (`evidence/preflight-1.json`);
- public preflight-2 under freeze 5 (`evidence/preflight-2.json`), ready;
- holdout-1 on the reviewed withheld set under freeze 5 (`evidence/holdout-1.json`): incomplete, with driver exit 2 and readiness false after one hosted provider failure;
- follow-up-1, the unrun hosted attempts 2 and 3, under freeze 5 (`evidence/followup-1.json`): complete and ready;
- a descriptive combination of holdout-1 and follow-up-1 (`evidence/descriptive-comparison-1.json`).

```sh
# Public controls (fixed proposals, stdlib HTTP, fresh targets)
uv run --frozen python -I experiments/p03-holdout/p03holdout/controls.py --out OUT.json
# Offline checks
uv run --frozen pytest tests/test_p03_holdout.py tests/test_p03_holdout_booking.py \
  tests/test_p03_holdout_provenance.py tests/test_p03_holdout_followup.py
# Freeze 5 and the hosted follow-up manifest
cd experiments/p03-holdout && python3 -m p03holdout.freeze verify
uv run --frozen python -m p03holdout.followup freeze verify
```

Modes: `control` (offline, synthetic sets, stub providers), `preflight` (the committed public set in `preflight/`, 8 runs, at most 40 hosted calls) and `holdout` (10 cases × 3 repeats × 4 arms, at most 600 hosted calls). `preflight` and `holdout` each need their own committed approval and a private ledger, and `holdout` also needs a reviewed commitment. Every issued approval is consumed: `approvals/preflight-1.json` (freeze 3), and `approvals/preflight-2.json` and `approvals/holdout-1.json` (freeze 5). Holdout-1 used the reviewed commitment `commitments/reviewed-1-freeze-5.json`. The hosted follow-up (`followup.py`, 40 runs, at most 400 hosted calls, manifest `followup-1.json`) ran once under `approvals/followup-1.json`, which is now consumed. No usable approval remains.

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
| `p03holdout/followup.py`, `followup_shape.py` | Hosted follow-up: gates, dedicated approval and ledger, schedule shape and original rotation, hosted-only loop (400 hosted calls), readiness over 40 runs and 20 pairs |
| `p03holdout/followup_stage.py`, `followup_eval.py` | Evaluator side: the frozen stager and evaluator, restricted to the follow-up cells |
| `followup-1.json` | Follow-up manifest `p03-holdout-followup-1`: binds the follow-up files, freeze 5 and the preflight-2 and holdout-1 records |
| `preflight/public-controls-1.json` | Public preflight set: one shop and one booking control |
| `evidence/preflight-1.json` | Public summary of preflight-1 under freeze 3, with the relay refusal after a guard read |
| `evidence/preflight-2.json` | Public summary of preflight-2 under freeze 5: 8 of 8 valid runs, 4 of 4 pairs, ready |
| `evidence/holdout-1.json` | Aggregate-only public summary of holdout-1 under freeze 5: incomplete (82 of 120 ran, 81 valid, 40 of 60 pairs) |
| `approvals/`, `commitments/` | Owner approvals (each consumed once) and reviewed case-set commitments; no case content |
| `evidence/followup-1.json` | Aggregate-only public summary of follow-up-1: 40 of 40 valid runs, 20 of 20 hosted pairs, ready |
| `evidence/descriptive-comparison-1.json` | Descriptive combination: local holdout-1 attempts 1–3 and hosted holdout-1 attempt-1 pairs plus follow-up pairs; coverage, totals, findings, repeatability and calls, no ranking |
| `evidence/controls-2.json` | Public controls output under the protocol point 4 pair rules; `controls-1.json` kept unchanged |

A change to anything the freeze binds needs a new freeze label and a new run.
