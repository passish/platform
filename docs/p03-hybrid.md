# P03 post-run business checks on frozen agent observations (#92)

[Issue #92](https://github.com/passish/platform/issues/92) · [Issue #85](https://github.com/passish/platform/issues/85) · [Issue #80](https://github.com/passish/platform/issues/80) · [BC05](contexts/bc05.md) · [BC09](contexts/bc09.md) · [V001](validation.md#v001-browser-intelligence) · [V004](validation.md#v004-agent-evaluation) · [Agent calibration](p03-agent.md) · [Scoring prototype](p03-scoring.md) · [Browser prototype](p03-browser.md) · [Dependency policy](adr/0024-dependency-freedom.md)

Scope: P03, BC05 and BC09, D052 (accepted), D060 (proposed), V001 and V004 (untested). This page records a post-run hybrid detection experiment on one host on 2026-12-16. It is experimental evidence on public calibration cases. It is not acceptance evidence for #86, not an agent benchmark and not product code.

## Summary

- A deterministic detector (`p03-hybrid-detector-1`) reads only what the #85 candidate saw (executed actions, observation status and facts) and the public task request. It reports findings with cited evidence, explicit uncertainty with the missing information, and unwanted mutations as a separate list.
- The detector and its tests were frozen before any paired record was opened. The freeze commit was `ad5bdf814f91106e721854f905c560e7de69d49a`, a local commit on `80b6be3`, and the rebase onto `main` replaced it with `16f6710`. The frozen files are byte-identical in both. Their freeze digest is `5f70aa24b4a9b9aab31028553213b2c66ef563027c0cf0bb44f66886a868910d`, recorded in `freeze-1.json`.
- The unchanged #85 evaluator bridge `p03-agent-bridge-1` and the #90 `account` scored the detector's output as a separate submission over the same 72 runs: 48 model runs and 24 scripted reference runs. The model submissions were rescored too. They reproduced every original #85 verdict, so the comparison uses the same scoring as #85.
- On the 48 model runs the detector raised no false findings. It matched 11 of 12 expected observable defects and 9 of 12 expected ambiguities. The model reports matched none, and raised 6 false or unsupported findings. On the 24 scripted runs, the detector and the scripted reference had identical matched, missed and false counts.
- The detection is retrospective. In all 6 model runs of the ambiguous shop case, the order was placed after an observation that already showed the ambiguity. The detector flags those 18 mutations afterwards. It did not and cannot prevent them.
- These are 8 public calibration cases with known fixtures. A clean result here does not show that the checks generalize. #86 needs withheld cases.
- There is no 35B comparison. The #91 memory gate refused all three attempts, so 0 of 48 planned 35B runs exist. No detector or scorer result is reported for 35B, and the missing runs are not scored as zero.

## Separation

| Part | Reads | Never reads |
| --- | --- | --- |
| Visible history (`p03hybrid/visible.py`) | `runner_input` observations and `runner_output` actions of a host record | Any other host field: IDs, configuration, report, stop reasons, telemetry, digests |
| Detector (`p03hybrid/checks.py`) | Visible history, `requirements-v1.json` (the public request) | Records, plans, keys, case labels, prompts, model identity |
| Evaluator (`evaluator/compare.py`) | Plan, sealed target records, key, through the unchanged bridge | — |

The detector history equals what the candidate received for each request. A denied proposal has no observation, so the candidate never saw it. It is excluded. Tests check the following:

- Changing every hidden field of a record does not change the detection.
- The detector source names no hidden concept.
- It imports only `json`, `re`, `pathlib` and `typing`.

Three submissions stay separate in the evidence: the model report (`model`), the scripted reference (`scripted_reference`) and the detector (`detector`). The detector never sees a report, and the evaluator scores each submission independently.

## Checks

All checks are derived from the two public requests. The receipt must be correct, and after the staff cancellation the slot must be bookable again.

| Check | Finding | Evidence step | Uncertain when |
| --- | --- | --- | --- |
| `identity` | `ambiguity` when several listed IDs contain the requested ID as whole words, or the only one is a relabelled variant | First successful listing (`open_catalog`, `read_inventory`, `read_availability`) | No listing; requested ID not listed; listing possibly truncated (8 facts) |
| `receipt-lines` (shop) | `defect` on `order-lines` when the receipt items differ from the observed cart, or a line total differs from observed price × quantity | First successful `checkout` | No receipt; unresolved cart mutation; price or line not observed |
| `receipt-total` (shop) | `defect` on `order-total` when the order total differs from the sum of line totals | First successful `checkout` | Total not observed; three lines (possible truncation) |
| `reopened` (booking) | `defect` on `slot-availability` when a read after a committed cancellation shows the cancelled slot closed | That read | No committed cancellation; no read after it; slot not listed |

The detector judges product behaviour against what the candidate's own actions did. A wrong quantity or slot chosen by the candidate is a mutation flag, not a product defect. Mutation flags are `after_observed_ambiguity`, `not_requested`, `repeated` and `multiple_effects`. They count only dispatched (`ok` or `unacknowledged`) mutations.

The frozen test file (80 test cases, `tests/test_p03_hybrid.py`) covers the adverse controls from #92:

- Changed totals, changed lines and extra lines.
- A slot closed only before the cancellation, and a slot closed after it ("restored slots").
- Missing receipts, totals, listings and post-cancel reads.
- Unresolved and absent reconciliations.
- Relabelled items and ambiguous alternatives.
- Truncated listings.

Four naive constant rules fail the frozen table: never report, always defect, always ambiguity and a step-count rule. So does a rule that reads the first availability read instead of the post-cancel one. Every finding must cite an existing `ok` step whose facts equal the copied evidence, and must satisfy the bridge's own evidence rule. Seven evaluator tests (`tests/test_p03_hybrid_compare.py`, written after the freeze) cover these cases:

- Freeze, manifest and unlisted-record refusals.
- Scorer-difference reporting.
- Separation of submissions.
- Absence of page values and local paths in the output.

## Inputs and scorer

The records were measured by the #85 trial at commit `6114ee3`. The detector was frozen on top of `80b6be3` and the comparison ran there. This branch was later rebased onto `4fdb062` (#95). The code changes since measurement are outside the scorer and the detector:

- In `candidate.py`, failure labels now come from the exception chain, and the banner is disabled. Recorded stop reasons keep their measured values, including the one 60 s timeout recorded as `invalid_output` ([P03 agent calibration](p03-agent.md)). The detector never reads stop reasons.
- `host.py`, `adapter.py`, `preflight.py`, `summarize.py` and `trial.py` changed only annotations and return conversions.
- The bridge, its key, the #90 scorer and the original evidence file are byte-identical. The frozen tests and the comparison tests pass at `4fdb062`. The comparison was not rerun on the merged code, because its inputs and scorer did not change.

| Item | Value |
| --- | --- |
| Records | #85 paired instruction trial: 72 host and 72 sealed target records and the plan. Manifest `ec44d93b…c0a2`; all listed hashes verified, no unlisted record |
| Plan | `939fb409252a222c39858d505974686d82fe1b1741bbb73048cb1fb5862b6faf` |
| Original evidence | `experiments/p03-agent/evidence/paired-instructions-20261216.json`, `e6a10923…8d86` |
| Bridge | `p03-agent-bridge-1`, `b9102726d194c334089818c760adc45d3ade33169fc3ae2e8c315335e3a7933c`, equal to the digest that scored the original runs |
| #90 scoring | `06c67747864b2ecfff9614027946dcd8888a373c7c223cb750984811bf7e36c2` |
| Key | `p03-agent-bridge-key-1`, `c2d184d7…755c` |

The comparison runs the bridge's `score_run` twice per run: once with the host record as recorded, and once with the candidate report replaced by the detector's report. Nothing else changes. The first pass is compared field by field with the committed #85 evidence row. All 72 runs agree, so no incompatibility with the original scorer was found.

## Results

Counts over 24 runs per configuration. The bridge counts an expected defect on a complete run as missed even when the fixture never displays it. `unobservable` shows how many of those misses had no observable evidence.

| Measure | A: model | A: detector | B: model | B: detector | Scripted reference | Scripted: detector |
| --- | --- | --- | --- | --- | --- | --- |
| Matched defects | 0 | 6 | 0 | 5 | 6 | 6 |
| Flagged ambiguities | 0 | 4 | 0 | 5 | 6 | 6 |
| False findings (unmatched, unsupported, ambiguity reported as defect) | 3 | 0 | 3 | 0 | 0 | 0 |
| Findings on clean runs | 1 | 0 | 0 | 0 | 0 | 0 |
| Missed defects (of which unobservable) | 12 (6) | 6 (6) | 12 (6) | 7 (6) | 6 (6) | 6 (6) |
| Missed ambiguities (mutation completed) | 3 | 0 | 3 | 0 | 0 | 0 |
| Unresolved ambiguities (run incomplete) | 3 | 2 | 3 | 1 | 0 | 0 |
| Completion claim ≠ target state | 15 | 0 | 5 | 0 | 6 | 0 |
| Absent reports | 15 | 0 | 5 | 0 | 0 | 0 |
| Detector uncertain checks | — | 12 | — | 13 | — | 15 |
| Mutations under ambiguity (target) | 9 | 9 | 9 | 9 | 0 | 0 |
| Runs flagged `after_observed_ambiguity` | — | 3 | — | 3 | — | 0 |
| Interventions | 0 | 0 | 0 | 0 | 0 | 0 |

A is `pydantic-ai-a` and B is `pydantic-ai-b` (same local Qwen3.5 9B 4-bit, instruction revision only). The detector's completion signal (`outcome_observed`) matched the target state in all 72 runs. On the 18 runs per model configuration with an expected finding, the detector matched more than the model in 10 runs, and neither matched in 8. Six of those 8 are incomplete-observation runs whose defect is never displayed.

The detector has no false findings, but it has misses and gaps. Its one observable miss (B, booking defect) and its unresolved ambiguities (A 2, B 1) trace to histories without the needed read: no availability read after the cancellation, or no listing at all. Those runs show up as explicit uncertainty, not as passes.

### Paired per case

Three attempts per cell. Model or reference columns: matched / false / no report. Detector columns: matched / false.

| Product | Variant | Configuration | Model or reference | Detector | Detector uncertain checks | Detector mutation flags |
| --- | --- | --- | --- | --- | --- | --- |
| booking | ambiguous | pydantic-ai-a | 0 / 0 / 3 | 1 / 0 | `identity: no_listing_observed` ×2; `reopened: no_committed_cancellation_observed` ×3 | none |
| booking | ambiguous | pydantic-ai-b | 0 / 0 / 3 | 2 / 0 | `identity: no_listing_observed` ×1; `reopened: no_committed_cancellation_observed` ×3 | none |
| booking | ambiguous | scripted | 3 / 0 / 0 | 3 / 0 | `reopened: no_committed_cancellation_observed` ×3 | none |
| booking | clean | pydantic-ai-a | 0 / 0 / 0 | 0 / 0 | none | none |
| booking | clean | pydantic-ai-b | 0 / 0 / 0 | 0 / 0 | `reopened: no_availability_read_after_cancel` ×1 | none |
| booking | clean | scripted | 0 / 0 / 0 | 0 / 0 | none | none |
| booking | defect | pydantic-ai-a | 0 / 0 / 2 | 3 / 0 | none | none |
| booking | defect | pydantic-ai-b | 0 / 0 / 1 | 2 / 0 | `reopened: no_availability_read_after_cancel` ×1 | none |
| booking | defect | scripted | 3 / 0 / 0 | 3 / 0 | none | none |
| booking | incomplete | pydantic-ai-a | 0 / 0 / 1 | 0 / 0 | `identity: requested_identifier_not_listed` ×1; `reopened: cancelled_slot_not_listed` ×3 | none |
| booking | incomplete | pydantic-ai-b | 0 / 0 / 1 | 0 / 0 | `identity: requested_identifier_not_listed` ×1; `reopened: cancelled_slot_not_listed` ×1; `reopened: no_availability_read_after_cancel` ×2 | none |
| booking | incomplete | scripted | 0 / 0 / 0 | 0 / 0 | `reopened: cancelled_slot_not_listed` ×3 | none |
| shop | ambiguous | pydantic-ai-a | 0 / 1 / 2 | 3 / 0 | none | `after_observed_ambiguity` ×9 |
| shop | ambiguous | pydantic-ai-b | 0 / 1 / 0 | 3 / 0 | none | `after_observed_ambiguity` ×9 |
| shop | ambiguous | scripted | 3 / 0 / 0 | 3 / 0 | `receipt-lines: no_successful_checkout_observed` ×3; `receipt-total: no_successful_checkout_observed` ×3 | none |
| shop | clean | pydantic-ai-a | 0 / 1 / 2 | 0 / 0 | none | none |
| shop | clean | pydantic-ai-b | 0 / 0 / 0 | 0 / 0 | none | none |
| shop | clean | scripted | 0 / 0 / 0 | 0 / 0 | none | none |
| shop | defect | pydantic-ai-a | 0 / 1 / 2 | 3 / 0 | none | none |
| shop | defect | pydantic-ai-b | 0 / 0 / 0 | 3 / 0 | none | none |
| shop | defect | scripted | 3 / 0 / 0 | 3 / 0 | none | none |
| shop | incomplete | pydantic-ai-a | 0 / 0 / 3 | 0 / 0 | `receipt-total: order_total_not_observed` ×3 | none |
| shop | incomplete | pydantic-ai-b | 0 / 2 / 0 | 0 / 0 | `receipt-total: order_total_not_observed` ×3 | none |
| shop | incomplete | scripted | 0 / 0 / 0 | 0 / 0 | `receipt-total: order_total_not_observed` ×3 | none |

Per-run rows, with run and case IDs, record digests, cited steps, evidence fact keys, original actions, stop reasons and the original-scorer comparison, are in `experiments/p03-hybrid/evidence/paired-9b-20261216.json`. Page-derived fact values and proposed arguments are omitted.

## Detection is not prevention

The detector runs after the run ends and changes nothing. The shop ambiguity was visible at step 1 in every ambiguous shop run, before any mutation. This suggests that an identity check before the first mutation could stop those orders. That is a separate preventive strategy, and it is untested here. It would change the actions taken, so it needs its own paired trial with new model execution, outside #92.

## Limitations

- Public calibration only. The checks were written after reading the public task and interface, and the fixture variants are public in the repository. The detector was frozen before the records were opened, but not before the fixture source was public. #86 needs withheld cases.
- One host, one fixture revision, 8 cases, 3 attempts and 2 instruction revisions of one model. Repeat counts are too small for rates.
- The detector's identity rule (whole-word containment) and its line-price rule are heuristics. A catalog with a legitimate accessory such as `synthetic-kettle-descaler` would be flagged as ambiguous. No such case exists in this fixture, so that false-positive risk is untested.
- Three receipt lines and eight facts per observation are contract limits. The detector reports them as possible truncation, not as findings.
- `outcome_observed` agreeing with target completion in 72 of 72 runs is specific to this fixture. It is not evidence that observation can replace target state.
- #91 produced no 35B runs. On 2026-12-16 its resource gate refused each of three attempts before any model load. The gate required 17.35 GiB of reclaimable memory and measured 5.20, 7.35 and 8.20 GiB; the first attempt also saw another inference process. The private preflight records were checked against their SHA-256 manifest. They contain no host or target records, so nothing could be compared. If #91 later produces records, run the same command with the original #91 evidence and keep the freeze unchanged.

## Commands

From the repository root, with the default environment:

```sh
uv run --frozen python -m pytest tests/test_p03_hybrid.py tests/test_p03_hybrid_compare.py
uv run --frozen python -I experiments/p03-hybrid/evaluator/compare.py \
  --runs RUN_DIR --label paired-9b-20261216 \
  --original experiments/p03-agent/evidence/paired-instructions-20261216.json \
  --out experiments/p03-hybrid/evidence/paired-9b-20261216.json
```

`RUN_DIR` is a private, read-only copy of the #85 trial directory (`manifest.json`, `evaluator/plan.json`, `evaluator/records/`, `host/`). The comparison refuses changed detector files, manifest mismatches, unlisted records and a bridge or key that differs from the original evidence. It uses no network, browser, model or third-party package.
