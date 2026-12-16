# P04 effect checks for harbor cancel, harbor register and seed add (#112)

[Issue #112](https://github.com/passish/platform/issues/112) · [Issue #119](https://github.com/passish/platform/issues/119) · [Verified repair promotion](p04-promotion.md) · [Integrated replay and promotion](p04-integration.md)

Scope: P04. Contract `p04-effect-coverage-1`. This page describes an offline, deterministic experiment run on one host on 2026-12-16. It is public feasibility work: not product code, not acceptance evidence and not independent evidence. It records no prereg-3 gate and authorizes no case. No model, browser, network, account, shared service or external effect was used, and no case, key, private material or rehearsal output was read.

## Why

The prereg-3 capability audit found that the frozen #111 evaluator expectations cover only seed request, seed approve and harbor book. A correct harbor cancel, harbor register or seed add run is therefore `disputed` and can never support a promotion. Coordinator decision 3 recorded in that audit asks for evaluator-owned expectations for the H-CAN, H-REG and S-ADD templates, added through the existing injection point. Each must be verified against target records with positive and negative controls.

## What was added

| File | Content |
| --- | --- |
| `experiments/p04_effect_coverage/effects.py` | Typed records with strict mappers, plus three template checks. `EXPECTATIONS` holds the frozen #111 entries as the same objects, plus the three new entries |
| `experiments/p04_effect_coverage/controls.py` | Actual target runs and derived negative controls |
| `experiments/p04_effect_coverage/run.py` | Measurement harness, criteria E1–E6 |
| `experiments/p04_effect_coverage/protocol.json` | Public protocol: inputs pinned by git blob, predicates, interpretations, controls, criteria, limits |
| `experiments/p04_effect_coverage/freeze.json` | SHA-256 pins of the protocol, implementation, controls and contract tests, committed before measurement |
| `tests/test_p04_effect_coverage_contracts.py` | Contract tests on invented snapshots, key and default pins, boundary and freeze checks |

**Injection path.** Pass `effects.EXPECTATIONS` as `attest(..., expectations)` or as `Pipeline(expectations=...)`. No frozen file changes. The new entries are keyed by the final semantic action in the frozen discovery key grammar:

- `…/reservations/{id}|button|update|…` for H-CAN;
- `…/vessels/new|button|create|…` for H-REG;
- `…/varieties/new|button|create|…` for S-ADD.

**Typed checks.** Each check first maps both oracle snapshots to frozen dataclasses (`Berth`, `Vessel`, `Reservation`, `Variety`, `Loan`). The mappers require the exact field sets, including internal fields, exact `int` and `str` types, and exactly the target's collections. A snapshot that does not map gives a `malformed_records` problem, never an exception. Delivered row labels and inputs come from the recorder, never from the system's run record. Every problem carries one of these codes: `malformed_records`, `selection_not_delivered`, `input_not_delivered`, `precondition_unmet`, `missing_effect`, `wrong_effect`, `extra_effect`.

**Predicates.** Each check follows its row of the public template table in `experiments/p04_acceptance_next/effects.md`, checked over the full typed records:

- **H-CAN:** the one delivered `Reservation <n>` row was confirmed before the run and only its status became `cancelled`. Nothing else changed.
- **H-REG:** exactly one vessel was appended, equal to the delivered stripped name, the integer length and the target's internal default. Nothing else changed.
- **S-ADD:** exactly one variety was appended, equal to the delivered stripped name, the integer stock and the target's internal default. Loans and earlier varieties are unchanged.

If the precondition is unmet, nothing may change.

## Interpretation for independent evaluation

- The registered H-REG predicate requires one append at the end and unchanged earlier records and other collections. Version 1 also checks the trimmed name, integer length and internal default. Those stricter checks are useful diagnostics for the synthetic target. Report them separately from the registered verdict before using this experiment for independent scoring. A diagnostic alone cannot change that verdict.
- Rows labelled `Reservation <n>` are identified by position. The target never reorders them, and the controls act on position 2.
- The internal defaults are evaluator constants. A contract test pins them to the target source, so the checks import no target module.

**Boundary.** `effects.py` imports only the #111 evaluation expectations and recorder types. No system package imports `p04_effect_coverage`. Both are checked by test and by criterion E5.

## Controls

Actual runs drive the real synthetic targets through the #111 `Recorder` and the #119 `Observer`. Each run follows a script of visible actions on a fresh dataset. No learner, replayer, plan or system decision is involved. Fresh harbor datasets have no reservations, so H-CAN uses the public #121 `Provisioned` wrapper, which seeds two confirmed reservations from the dataset's own berths and vessels. Each template has:

- 2 actual positive controls;
- derived negative controls for a missing, a wrong and an extra effect, plus a malformed record. Each changes only the last action's resulting snapshot of an actual positive run;
- actual negative controls: a non-working cancellation (H-CAN-0) for H-CAN, and a blank name or a non-digit number for H-REG and S-ADD.

Every negative declares the exact set of problem codes it must produce. Its claim is `passed`, so `verify` must return `disputed`.

## Freeze

The protocol, implementation, controls and contract tests are pinned in `freeze.json`. That file was committed before the recorded measurement. Deviation: during development, before the freeze, the contract tests ran over the same controls. The recorded measurement is the single `--write` run after the freeze commit, in a separate commit.

## Results

The measurement ran once, after freeze commit `76ec3a8`, with `--write`. It is recorded in `experiments/p04_effect_coverage/evidence/results.json` (SHA-256 `1e831aa1…d074`), which names the freeze manifest by hash (`ca3af132…a971`). There were 35 controls: 6 positive and 29 negative, 11 from actual runs and 24 derived.

| Criterion | Expected | Observed |
| --- | --- | --- |
| E1 positives accepted | no problem, `verify` with injection returns `verified`, all three templates covered | held: 6 of 6 |
| E2 negatives rejected | exactly the declared codes, `verify` returns `disputed`; missing, wrong and extra negatives per template | held: 29 of 29 |
| E3 baseline gap and frozen entries kept | the frozen default mapping disputes every positive; the frozen #111 entries are the same objects | held |
| E4 `attest` injection path | `verified` with injection, `disputed` without, for every positive | held: 6 of 6 |
| E5 boundary | no system importer; no system import in `effects.py` | held |
| E6 deterministic | two measurements in one process are equal | held |

| Template | Positives | Negatives and observed codes |
| --- | --- | --- |
| H-CAN | 2 actual | `missing_effect` (derived, and the actual H-CAN-0 run); `wrong_effect` (status, field); `extra_effect` plus `missing_effect` (wrong record); `extra_effect` (another reservation, a berth, an added reservation); `malformed_records` |
| H-REG | 2 actual, one with a padded name | `missing_effect`; `wrong_effect` (name, length, internal field); `extra_effect` (two vessels, an existing vessel, a berth); `malformed_records`; `precondition_unmet` (actual blank name, actual non-digit length) |
| S-ADD | 2 actual, one with a padded name and stock `0` | `missing_effect`; `wrong_effect` (name, stock, internal field); `extra_effect` (two varieties, an existing variety, a loan); `malformed_records`; `precondition_unmet` (actual blank name, actual non-digit stock) |

Reference only: the #121 cancel expectation agreed with the polarity of all 11 H-CAN controls.

## Limits and interface gaps

- **Role is not checked by these expectations.** The `Expectation` interface passes only the delivered values and the two snapshots, so "by a harbormaster", "by a skipper" and "by a curator" cannot be checked there. `attest` checks the observed role against the plan role, not against the template role.
- **No rejected-run semantics.** One predicate per action cannot express a rejection template. `verify` would report a claimed `failed` run with an unmet precondition and no change as a regression, not as a rejection. The checks name `precondition_unmet` but cannot change that verdict.
- **H-CAN-0** is a negative control of H-CAN only. One action key carries one expectation.
- **Not exercised end to end.** `Pipeline.execute` needs a learned plan, so it was not run. `attest`, which `Pipeline.execute` calls with its `expectations` field, was exercised directly. `Bench.execute` in the #119 harness passes no expectations and keeps the frozen default.
- **Correction to the audit.** The prereg-3 audit said that no cancel expectation existed. #121 already defines one in `p04_resilient_replay/evaluation/expectations.py`, used only by the #121 harness and not by the `Pipeline` default. It is evaluated here on the H-CAN controls as a reference only. The audit now distinguishes the two mappings.
- **Synthetic setup.** The targets are synthetic and in memory, with white-box fixtures. One author, one host.

## Conditions for use

Require a target-observed role that matches the action template. A matching plan and observed role alone cannot establish that the role is allowed. Check rejection against the declared starting state, delivered inputs, visible response and final state. A valid cancellation that silently has no effect remains a regression. Missing evidence cannot establish a rejection or a successful write.

Exercise these checks through learned plans in the integrated pipeline before relying on them for [independent acceptance](https://github.com/passish/platform/issues/112).
