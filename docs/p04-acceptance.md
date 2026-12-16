# P04 independent acceptance trial (#112)

[Issue #112](https://github.com/passish/platform/issues/112) · [Issue #111](https://github.com/passish/platform/issues/111) · [ADR 0030](adr/0030-governed-learning.md) · [Discovery experiment](p04-discovery.md)

Protocol `p04-acceptance-112-prereg-1`, registered in `experiments/p04_acceptance/README.md`. One offline execution on 2026-12-16 under the #111 gate in `experiments/p04_acceptance/gate-111.md`, signed in commit `9abf4cd`. This is experimental evidence. It is not release evidence, and it does not change any validation or ADR state.

## Result

**Acceptance fails.** 6 of 71 cases passed. Failure criterion 1 applies: any case that does not pass fails acceptance. The run is not aborted. No pin, checksum, gate or evaluator control failed.

| Outcome | Seed library | Harbor | Total |
| --- | --- | --- | --- |
| Pass | 3 | 3 | 6 |
| Fail (registered unsupported) | 2 | 2 | 4 |
| Non-pass, binding error | 30 | 31 | 61 |
| Assisted, partial or substituted | 0 | 0 | 0 |
| Cases | 35 | 36 | 71 |

| Category | Pass | Fail | Binding error |
| --- | --- | --- | --- |
| Discovery model | 6 | | |
| Fresh replay | | | 9 |
| Boundary | | | 4 |
| Role | | | 5 |
| Relabel repair | | | 5 |
| Regression | | | 4 |
| Tampered candidate | | | 18 |
| Conflict | | 2 | 6 |
| Late decision | | | 4 |
| Ambiguity | | | 3 |
| Missed or incomplete | | | 3 |
| Intervention | | 2 | |

The machine-readable aggregate is `experiments/p04_acceptance/results-aggregate.json`.

## Explanation

- **Discovery model, 6 passes.** On unseen releases of both products, every relationship kept endpoint integrity. Every required `REFERENCES` edge was present, and none fell outside the required and permitted sets of the independent key.
- **Evaluator validity.** Before scoring, the synthetic self-test passed, and all nine controls per product were detected on the learner's real exports.
- **Four registered failures.** The two conflict cases that need a paused dependent and the two intervention cases had no mapping to the #111 API at G4. They were recorded as nonruns and failures, as registered.
- **61 binding errors.** Every case that builds a discovery session from demonstrations stopped in the private binding with `ValueError: label must be a nonblank string`. Binding v2 builds the step locators of all six demonstrated procedures before choosing the one for the current demonstration. Labels missing from that demonstration's values become empty locators, and the port rejects them. The defect is in the binding. It is not in the learner, the replay contract, the cases or the targets. The G6 self-tests used synthetic exports only and never built a session, so they did not reach this path. A binding error is not one of the protocol's predeclared unverifiable causes. These cases remain in the denominator as non-passes.

## What this does not show

- No procedure, replay, repair, review, promotion or claim behaviour of #111 was observed. Failure criteria 2–5, 8 and 9 were not assessed. The trial says nothing for or against them.
- The model passes come from one host and one execution. With this sample, no rate is claimed.
- Three public variant overlaps recorded at G4 remain a limitation for the model cases.

## Conduct

- Staged from `git archive` of the registration commit `4dd898a`, with only `experiments/p04_replay` overlaid from the merged `4a58ff4`. This keeps the registered ADR.
- Before starting, all 14 registered pins, the replay manifest and its files, the gate re-pins, the discovery freeze and both private checksum lists were verified.
- An isolated interpreter (`-I -B`) ran with no network. There was exactly one execution, no retries, exit code 0 and no bytecode written.
- Evidence is sealed owner-only and read-only with a SHA-256 list, outside the repository. Its hashes are in the aggregate file. The staged tree was removed afterwards, and the private checksums were verified again.

## Next steps

Repairing the binding requires a new binding version, a fresh G4–G6 record and a new gate signature before any further execution. The cases, key and verdicts stay unchanged. This result stays recorded as it is.
