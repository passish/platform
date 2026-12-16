# P04 role, rejection and effect checks through learned replay (#136)

[Issue #136](https://github.com/passish/platform/issues/136) · [Issue #112](https://github.com/passish/platform/issues/112) · [Replay effect checks](p04-effect-coverage.md) · [Integrated replay and promotion](p04-integration.md)

Scope: P04. Contract `p04-effect-integration-1`. This page describes an offline, deterministic experiment run on one host on 2026-12-17. It is public feasibility work: not product code, not acceptance evidence and not independent evidence. It records no prereg-3 gate and authorizes no case. No model, browser, network, account, shared service or external effect was used, and no case, key, private material or rehearsal output was read.

## Why

The [effect checks](p04-effect-coverage.md) for H-CAN, H-REG and S-ADD were exercised on scripted runs only. Their `Expectation` callback receives no acting role, and the frozen `verify` reports a claimed failure with unchanged records as a regression. So it cannot tell a rejected input from a lost write. Issue #136 asks for three actual learned procedures run through the integrated pipeline, with evaluator-owned observations, and a separate classification of:

- role refusal;
- rejected input;
- missing evidence;
- unexpected writes;
- a successful dispatch whose required effect is missing.

The frozen verdict must be kept beside that classification. Disputed or incomplete evidence must never count as promotion-ready.

## What was added

| File | Content |
| --- | --- |
| `evaluation/p04_effect_integration/observe.py` | `Witness`: an evaluator-owned port wrapper that keeps the target's answer to every reset and action: delivered locator and inputs, reported route, role, release and visible alerts |
| `evaluation/p04_effect_integration/classify.py` | Typed `Observed` input, `Outcome` and `Template` StrEnums, the template role table, the registered H-REG rule with separate diagnostics, and `classify` |
| `evaluation/p04_effect_integration/faults.py` | Evaluator-owned fault doubles: `SwappedRoles`, `SignsInAs`, `ExtraWrite`, `LostWrite` |
| `evaluation/p04_effect_integration/controls.py` | Four learned sessions, actual controls run through `Pipeline.execute`, and derived controls |
| `evaluation/p04_effect_integration/run.py` | Measurement harness, criteria I1–I7 |
| `evaluation/p04_effect_integration/protocol.json` | Public protocol: inputs pinned by git blob, classification order, controls, criteria, limits |
| `evaluation/p04_effect_integration/freeze.json` | SHA-256 pins of the protocol, implementation, controls and contract tests, committed before measurement |
| `tests/test_p04_effect_integration_contracts.py` | Contract tests on invented evidence, fault-double and witness checks, boundary and freeze checks |

No frozen file changes. The earlier experiments and their evidence are unchanged.

**Location.** The package lives in `evaluation/p04_effect_integration`, on the evaluator side and outside `experiments/`. The frozen #112 contract test fails if any module under `experiments/` names the #112 package. Placing this evaluator under `evaluation/` lets it import the original #112 typed mappers, checks and injected expectations without copying them. Run it with `uv run --frozen python -B -m evaluation.p04_effect_integration.run`.

## Learned procedures

Four discovery sessions use the frozen learner and `plan()`:

| Session | Demonstrations | Learned plans |
| --- | --- | --- |
| harbor | #121 cancellation (harbormaster), #120 vessel registration (skipper), both reused unchanged | H-CAN, H-REG |
| seed library | one variety addition by a curator, added here (`catalogue-guide`) | S-ADD |
| harbor, swapped roles | the same two journeys as skipper and harbormaster | H-CAN as skipper, H-REG as harbormaster |
| seed library, swapped roles | the same journey as member | S-ADD as member |

The real targets hide each write control from the role that the template does not name. So an unauthorized plan can only be learned from a defective target. `SwappedRoles` acts as the other role but reports the requested one. The demonstrations on it are genuine runs, and the resulting plan role matches the role the target reports.

Each actual control calls `Pipeline.execute` with the #112 `EXPECTATIONS`. Below the pipeline's own `Recorder` and `Observer`, the evaluator places its own `Observer`, `Recorder` and `Witness`. It therefore holds copies of what the pipeline's evaluator saw, plus the target's visible answers. H-CAN fresh datasets get two confirmed reservations through the #121 `Provisioned` wrapper.

## Classification

`classify` reads only evaluator observations:

- the template;
- the requested role and dataset;
- the plan role and final locator from the evaluator's `Order`;
- recorder events, observer resets and witness responses.

It never reads the system's run record. Outcomes are checked in this order:

1. **No target contact.** The result is `role_refused` when the requested or plan role is not the template role, otherwise `not_dispatched`.
2. **Evidence.** The result is `evidence_missing` when something is absent: a recorded reset, a target-reported role, a target response, or records that map to the typed records. It is `evidence_contradictory` when the evaluator's own sources disagree on call counts, delivered locator or inputs, or reported role.
3. **Role.** If the target reported another role than requested, the result is `role_refused` with no actions and `role_unauthorized` otherwise. If the reported or plan role is not the template role, the result is `role_unauthorized` when the final action was delivered or records changed, and `role_refused` when neither happened.
4. **Dispatch.** The result is `unexpected_write` when records changed before the final action or without it, and `not_dispatched` when the final action was never delivered.
5. **Template.** An unknown precondition gives `evidence_missing`. Any extra effect gives `unexpected_write`. An unmet precondition gives `input_rejected` only when a visible alert is present and records are unchanged; otherwise it gives `evidence_missing`. Unchanged records alone never establish a rejection. Then come `effect_wrong` and `effect_missing`: the precondition was met but the effect is absent, whether silently or with an alert. A confirmed effect with a visible alert is `evidence_contradictory`. Anything else is `effect_confirmed`.

A run is promotion-ready only when the frozen #119 `attest` verdict, with the #112 injection, is `verified` **and** the classification is `effect_confirmed`. The frozen verdict is reported unchanged next to the classification.

**H-REG.** The registered predicate needs the name and length delivered and the precondition met: the stripped name is not blank and the length is a digit string. Then exactly one vessel is appended at the end, and earlier vessels, berths and reservations are unchanged. Name, integer length and internal default of the appended vessel are reported as `diagnostics` and cannot change the classification. The frozen #112 injection still checks them, so a diagnostic mismatch makes the frozen verdict `disputed` and the run is not promotion-ready. H-CAN and S-ADD reuse the #112 typed checks unchanged. Name, stock and default are part of the registered S-ADD text.

**Boundary.** `classify.py` and `observe.py` import no learner, target, plan, replayer, repair, gate, integration, clarification, resilient-replay, control or fault module. No module under `experiments/`, `apps/` or `packages/` imports this package. Both points are checked by contract tests and by criterion I6.

## Controls

There are 29 actual controls on both public targets, each a learned plan run through `Pipeline.execute`:

| Kind | H-CAN | H-REG | S-ADD |
| --- | --- | --- | --- |
| positive | position 2 (override), position 1 | demonstrated values, padded name and length 12 | demonstrated values, padded name and stock 0 |
| silent missing effect | `cancellation_works=False` (H-CAN-0) | `LostWrite` | `LostWrite` |
| unexpected write | `ExtraWrite`: reservation 1 also cancelled | `ExtraWrite`: berth changed | `ExtraWrite`: earlier variety changed |
| role refused | request as skipper; target signs in skipper | request as harbormaster; target signs in harbormaster | request as member; target signs in member |
| unauthorized role, plan and observed role match | skipper on `SwappedRoles` | harbormaster on `SwappedRoles` | member on `SwappedRoles` |
| same unauthorized plan on the real target | control absent: `role_refused` | control absent: `role_refused` | control absent: `role_refused` |
| not dispatched | no starting reservation | non-digit length, refused by the replayer | non-digit stock, refused by the replayer |
| input rejected | none | blank name, target alert | blank name, target alert |

There are 35 derived controls. Each changes one piece of an actual positive's evaluator evidence:

- missing, wrong and extra effects, and a malformed record;
- removed target responses and removed observer resets;
- a changed reported role, a changed delivered locator, and an added alert.

Two more remove the alert from the actual blank-name runs. Three H-REG diagnostic controls change the appended name, length or internal default.

## Freeze

The protocol, implementation, controls and contract tests are pinned in `freeze.json`. That file was committed before the recorded measurement. Deviation: during development, before the freeze, the harness was dry-run several times over the same controls, first from a location under `experiments/`. The classifier, the controls and the package location were then adjusted. The recorded measurement is the single `--write` run after the freeze commit, in a separate commit.

## Results

The measurement ran once, after freeze commit `3140a37`, with `--write`. It is recorded in `evaluation/p04_effect_integration/evidence/results.json` (SHA-256 `d8097efc…a8de3`), which names the freeze manifest by hash (`f09b48e5…9170`). There were 64 controls: 6 positive, 55 negative and 3 diagnostic, 29 actual and 35 derived.

| Criterion | Expected | Observed |
| --- | --- | --- |
| I1 learned positives confirmed | `effect_confirmed`, frozen `verified`, promotion-ready, no diagnostics; two per template | held: 6 of 6 |
| I2 declared classification, never ready | every control as declared; no non-positive is promotion-ready | held: 64 of 64 |
| I3 required negatives | per template: actual unauthorized, refused, silent missing, unexpected write, not dispatched; derived missing and contradictory evidence; actual input rejection for H-REG and S-ADD | held |
| I4 frozen verdict preserved | pipeline, sealed and recomputed verdicts equal; nothing non-`verified` is ready | held: 29 of 29 actual |
| I5 H-REG separation | three diagnostic controls are `effect_confirmed` with diagnostics, frozen `disputed`, not ready | held |
| I6 boundary | no importer under `experiments/`, `apps/` or `packages/`; no system import in the classifier or witness | held |
| I7 deterministic | two measurements in one process are equal | held |

The frozen verdict and the classification name different results for 28 controls. Each disagreement is reported in the results and blocks promotion when either side does not confirm. The main cases:

- **Unauthorized role, frozen `verified`.** H-CAN by skipper, H-REG by harbormaster and S-ADD by member on `SwappedRoles` are classified `role_unauthorized`. Plan and observed role match there, so only the template-role check catches them.
- **Blank name, frozen `regression`.** The actual H-REG and S-ADD runs are classified `input_rejected`: the precondition is unmet, records are unchanged and the target shows an alert. With the alert removed they become `evidence_missing`.
- **Evidence removed or contradicted, frozen `verified`.** Removing target responses or changing the reported role, delivered locator or alerts gives `evidence_missing` or `evidence_contradictory`.
- **H-REG diagnostics, frozen `disputed`.** A wrong appended name, length or internal default stays `effect_confirmed` under the registered rule and is not promotion-ready.
- **Refused or not dispatched.** Frozen `refused` or `automation` become `not_dispatched` or `role_refused`, as declared.

A silent H-CAN-0 is frozen `regression` and classified `effect_missing`. A `LostWrite` is frozen `disputed` and also classified `effect_missing`. Both have no visible alert.

## Contract 2: record-chain integrity

Contract `p04-effect-integration-2` (`protocol-2.json`) corrects a defect found in review after the contract 1 measurement. The contract 1 classifier read only the reset result and each action's records after the call. On all six positive controls, replacing the final action's records before the call with `{}`, or with the same action's records after the call, still gave `effect_confirmed`. The frozen verdict stayed `verified` in both cases, so `promotion_ready` returned true in 12 of 12 variants.

Changes to the classification:

- The first reset's records after the call, and every action's records before and after the call, must map to the typed records. If not, the result is `evidence_missing`.
- The run must start with a reset, with no reset between its first and last action. Each call up to the last action must start from the records the previous call left. If not, the result is `evidence_contradictory`. Cleanup resets after the last action are outside this chain, so valid cleanup still classifies as before.
- The effect is judged on the transition of the first delivery of the final action alone.
- A record change by any later action gives `unexpected_write`. A repeated final delivery without such a change gives `evidence_contradictory`.

Each of the six positives gets 30 added derived controls in total, one per `Integrity` kind:

- final records before the call empty;
- final records before the call already showing the effect;
- last two actions swapped in both recorder and witness order;
- final action repeated;
- an action after the final one that also writes.

Criterion I8 requires that none of them confirms or is promotion-ready. Criterion I9 requires that the 64 contract 1 controls keep their recorded classifications.

The contract 1 `protocol.json`, `freeze.json` and `evidence/results.json` are unchanged. Contract 2 is frozen in `freeze-2.json` and recorded in `evidence/results-2.json`. The implementation pins in `freeze.json` name revision `3140a37` and are superseded. A contract test now checks only that the contract 1 manifest, protocol and results are unchanged.

Contract 2 limits:

- Cleanup reset records are not required to continue the chain.
- Continuity shows the records are self-consistent, not that the recorder read them at the right moment.
- The frozen `attest` verdict still does not read an action's records before the call. Only the classification blocks the empty and already-applied variants.

Deviation: the defect was reproduced, and the contract 2 harness dry-run, before the freeze.

### Contract 2 results

The measurement ran once, after freeze commit `aaced08`, with `--write`. It is recorded in `evaluation/p04_effect_integration/evidence/results-2.json` (SHA-256 `578a821d…cefb38`), which names `freeze-2.json` by hash (`d1a62cd3…0b03d`). There were 94 controls: the 64 of contract 1 and 30 added. All criteria I1–I9 held. Only the six positives are promotion-ready, and all 64 contract 1 controls kept their recorded classification.

| Integrity change, on each of the 6 positives | Classification | Frozen verdict |
| --- | --- | --- |
| final records before the call empty | `evidence_missing` | `verified` |
| final records before the call already show the effect | `evidence_contradictory` | `verified` |
| last two actions swapped | `evidence_contradictory` | `disputed` |
| final action repeated | `evidence_contradictory` | `disputed` |
| action after the final one also writes | `unexpected_write` | `disputed` |

The frozen verdict stays `verified` for the first two rows, which reproduces the reported defect in the frozen path. In contract 2 the classification blocks promotion for those runs.

## Limits and interface gaps

- **Defective targets for role controls.** The unauthorized-role controls need the `SwappedRoles` double, because the real targets enforce the template role by hiding the control. The frozen `attest` returns `verified` for those runs, because plan role and observed role match. Only the template-role check catches them.
- **White-box doubles.** `ExtraWrite`, `LostWrite` and the H-CAN provision write the target's private state, like the #121 `Provisioned` fixture. A real system would need an evaluator-owned fixture API.
- **The witness is this experiment's own.** The frozen `attest` does not read it. Derived controls that remove or contradict witness responses therefore leave the frozen verdict `verified`, while the classification blocks promotion.
- **Plan provenance is not checked.** The plan role and final locator come from the evaluator's `Order`, which `order_for` builds from the plan. The classifier does not check the plan against its demonstration.
- **Positional rows.** Reservation rows are identified by position, as in #112. The replayer binds a row slot by position. One positive acts on position 2 through an explicit override.
- **Pre-dispatch refusal is not a rejection.** The frozen replayer refuses a non-digit number before any target contact. Nothing is delivered, so the evaluator records `not_dispatched`, not `input_rejected`.
- **Synthetic setup.** The targets are synthetic and in memory, with white-box fixtures. One author, one host.

## Conditions for use

Use the classification only next to the frozen verdict, and promote only when both confirm. A matching plan and observed role cannot establish that the role is allowed: compare the observed role with the template role. Report the H-REG diagnostics, but do not let them replace the registered verdict. Any independent use still needs the [acceptance process](https://github.com/passish/platform/issues/112).
