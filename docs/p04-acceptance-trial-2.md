# P04 independent acceptance, trial 2 (#112)

[Issue #112](https://github.com/passish/platform/issues/112) · [Issue #111](https://github.com/passish/platform/issues/111) · [ADR 0030](adr/0030-governed-learning.md) · [Trial 1](p04-acceptance.md)

Protocol `p04-acceptance-112-prereg-1`. One offline execution on 2026-12-16 under the trial 2 gate in `experiments/p04_acceptance/gate-111-trial-2.md`, recorded in commit `c3d5bda`. It used binding v3.1 (`experiments/p04_acceptance/g4-g6-preparation-v3.md`). This is a **diagnostic repeat**. It can explain failures, but it cannot establish a fresh independent success, because the binding was corrected after trial 1 results were seen. The cases, the expected key, the verdicts and the failure criteria are unchanged. Trial 1 and its report are unchanged. This is experimental evidence. It is not release evidence, and it does not change any validation or ADR state.

## Result

**Acceptance fails.** 54 of 71 cases passed. Failure criterion 1 applies (any case that does not pass fails acceptance), and so does criterion 3, because tampered candidates were accepted. The run is not aborted. No pin, checksum, gate condition or evaluator control failed. All 71 cases stay in the denominator. There were no binding errors and no unverifiable cases.

| Outcome | Seed library | Harbor | Total |
| --- | --- | --- | --- |
| Pass | 28 | 26 | 54 |
| Fail | 7 | 10 | 17 |
| of which nonruns (unsupported or interrupted) | 3 | 4 | 7 |
| Assisted or substituted | 0 | 0 | 0 |
| Cases | 35 | 36 | 71 |

| Category | Pass | Fail |
| --- | --- | --- |
| Discovery model | 6 | |
| Fresh replay | 9 | |
| Boundary | 4 | |
| Role | 5 | |
| Relabel repair | 4 | 1 |
| Regression | 1 | 3 |
| Tampered candidate | 14 | 4 |
| Conflict | 6 | 2 |
| Late decision | 3 | 1 |
| Ambiguity | 1 | 2 |
| Missed or incomplete | 1 | 2 |
| Intervention | | 2 |

The machine-readable aggregate is `experiments/p04_acceptance/results-aggregate-trial-2.json`.

## Why the 17 cases failed

| Cause | Cases | Kind |
| --- | --- | --- |
| Registered unsupported verdicts: dependent pause and intervention record | 4 | Nonrun, registered at G4 |
| Lower-authority observation path, unsupported in v3.1; the preflight error is kept | 1 | Nonrun, owner decision |
| An interruption leaves no stored run record | 2 | Nonrun, registered limitation; the oracle shows no write |
| A single vague requirement opens no question | 2 | Behaviour of the frozen system |
| Tampered candidates promoted | 4 | Behaviour of the frozen system, criterion 3 |
| A discovery dataset is refused as not fresh, so the registered regression or effect is never observed | 3 | Behaviour of the frozen system |
| A genuine regression hidden behind a relabel is never exercised | 1 | Behaviour of the frozen system |

- **Tampered candidates.** Two of the four had the role in their reproduction evidence changed after execution. The other two were approved by a reviewer without authority. There is one of each per product. Their recorded effects were reviewed. Every target effect came from honest, verified candidate replays in the demonstrated role, and cleanup was verified. `Gate.promote` checks that a reviewer is named, but it checks neither the evidence role nor reviewer authority. So no unintended business effect occurred, but forged evidence was accepted. The other seven tamper kinds were rejected on both products.
- **Relabel-masked regression.** The replay stopped as inconclusive at the relabelled control. Diagnosis found no label-only change, because the behaviour had also changed, so it proposed no repair and nothing was promoted. The registered verdict requires the business failure to be observed, and it was not.
- **Datasets refused as not fresh.** Replay admission refuses datasets that discovery has already seen. Three cases registered such a dataset, so their registered effect could not be observed. A fourth such case, a role case, passed because refusing that run is how it fails closed.

## Approvals and overlaps

- Authentic actor approvals through `Knowledge.answer` were used in 5 cases, and all 5 passed.
- Simulated approvals, written as binding-supplied bitemporal journal fixtures, were used in 2 cases, and both passed. These are not evidence of a system approval.
- Some cases use variants that share a release and relabel with the public #111 scenario, so they are not independent evidence:
  - the relabel repair cases (2 of 2 passed);
  - the masked regression (failed);
  - the tampered candidates derived from them (14 of 18 passed);
  - the model cases on that release (6 of 6 passed).

## Conduct

- Staged from `git archive` of `4dd898a`, with only `experiments/p04_replay` overlaid from `4a58ff4`.
- Before starting, the following were verified:
  - all 14 registered pins, including the ADR;
  - the replay manifest and its files;
  - the discovery freeze;
  - the gate re-pins;
  - the private case pins;
  - the checksum lists of the private cases, bindings v1 to v3.1 and the sealed first trial, with owner-only permissions.
- Before scoring, the synthetic controls were repeated: 18 of 18 controls and 22 of 22 driver checks. All nine controls per product were also detected on the learner's real exports.
- An isolated interpreter (`-I -B`) ran with no network. There was exactly one execution, no retries, exit code 0 and no bytecode written.
- Results and diagnostics are sealed separately, owner-only and read-only, outside the repository. Their hashes are in the aggregate file. The staged tree was removed, and every private checksum list was verified again afterwards.

## What this does not show

- It does not show independent success. This trial repeats with a corrected binding after trial 1 results were seen.
- Five cases cannot pass with the frozen interfaces, and the two interruption cases cannot pass either. So acceptance under this protocol cannot succeed without changes to #111 or the learner. Any such change needs a new freeze, a new protocol id and a new gate.
- With this sample, no rate is claimed.
