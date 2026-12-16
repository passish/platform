# Binding v3 preflight for #112

Status: **prepared, held for review. Not signed and not executed against registered cases.** This addendum follows the first trial recorded in [results-aggregate.json](results-aggregate.json). In that trial, 61 cases stopped on a binding v2 defect. The first trial, the preregistration, the cases, the expected key, the failure criteria, the [#111 gate](gate-111.md), the learner, the evaluator, the replay contract and binding v2 are all unchanged. Hashes and tallies are in [binding-v3-preflight.json](binding-v3-preflight.json).

## The change

Binding v3 changes one function. v2's `demonstrations()` built the step locators of all six demonstrated procedures for every demonstration, then selected one. Values missing from that demonstration became blank labels, and `port.Locator` rejected them during session setup. v3 selects the demonstrated procedure first and builds only its steps. The rest of the binding is byte-identical to v2. So are the evaluator, both self-tests, the self-test report, the mapping and the dedicated failure data. Lint findings under the repository configuration are the same for v2 and v3.

## Checks run

All checks ran offline with `python3 -I -B` against a verified frozen tree: `git archive` of `4dd898a`, with only `experiments/p04_replay` overlaid from `4a58ff4`. They used invented inputs only. No registered case, key entry, fresh dataset or failure dataset was read by the checks. The staged tree was removed afterwards.

1. **Constructor check, all six procedures.** Invented values over the public sample data go through the pinned `Locator`, `Demonstration` and `Statement` constructors.
   - v2 reproduces the trial error on both products.
   - v3 passes all 36 checks. These cover type, locator labels, final inputs, role and dataset, and statement placement for each procedure, and a demonstration missing its own value still fails loudly.
2. **Synthetic dry run, 48 purpose-built fake cases.** It covers every mapped category on both products. Each case passes through `Study` setup, the runner and evaluator scoring.
   - Paths covered: fresh replay of all six procedures, reversed element order, target rejection, role refusal, ambiguity, an unresolved binding, an interruption, and relabel repair with review, two fresh reproductions, promotion and holdout.
   - Also covered: insufficient fresh data, genuine regression, all nine tamper kinds on each product, approval through `Knowledge.answer`, simulated journal approvals, the claims paths, the unsupported verdicts and model export.
   - v2 stops on the same blank-label error in 44 of 48 cases.
   - With v3, all 48 outcomes match what the frozen code should produce. 37 pass, 10 fail and 1 records a binding error.
3. **G6 repeated in the v3 directory.** The evaluator self-test detected all 18 registered controls and reproduced its report byte for byte. All 22 driver checks passed.

| Category | Fake cases | v2 binding errors | v3 pass | v3 fail | v3 binding error |
| --- | --- | --- | --- | --- | --- |
| Fresh replay | 7 | 7 | 6 | 1 (S) | |
| Boundary | 2 | 2 | 2 | | |
| Role | 2 | 2 | 2 | | |
| Relabel repair | 3 | 3 | 3 | | |
| Regression | 2 | 2 | 1 | 1 (S) | |
| Tampered candidate | 18 | 18 | 14 | 4 (S) | |
| Conflict | 4 | 3 | 3 | 1 (U) | |
| Late decision | 3 | 3 | 2 | | 1 (O) |
| Ambiguity | 2 | 2 | 1 | 1 (S) | |
| Missed or incomplete | 2 | 2 | 1 | 1 (L) | |
| Intervention | 1 | 0 | | 1 (U) | |
| Model | 2 | 0 | 2 | | |
| **Total** | **48** | **44** | **37** | **10** | **1** |

S: frozen-system behaviour, recorded faithfully. U: registered unsupported verdict. L: registered limitation (an interruption leaves no run record). O: open integration error, described below.

## Findings for review

**Open integration error (O).** One proposed change is not made in v3. The lower-authority late-decision path re-explores the changed release with a second demonstration that carries a statement on the already-governed subject. The frozen learner proposes a bound assertion per subject and keeps its identity fixed, so this raises `assertion identity is fixed once proposed`. Probes with invented inputs showed the following:

- Re-exploring the changed release without a statement, or with no demonstration, raises nothing. It creates no new observed claim and leaves the queue empty.
- `verify` on the changed release reports the bound assertion as failed, but it writes no claim and queues nothing.
- Writing the approved decision key with an observed claim is refused (`an approved key accepts only approved revisions`).
- A separately keyed observed claim can be written through `Knowledge.claim`.

The options need a decision before any change:

- (a) Record this path as unsupported in the mapping and score it as a failure. This is the recommended option, because it substitutes nothing for a missing learner capability.
- (b) Replace the second demonstration with `explore` and `verify` on the changed release, and add a separately keyed lower-authority observation marked as simulated. This would still not produce the queue entry that the registered verdict requires.

**Frozen-system behaviour that registered cases will meet (S).** These are not binding errors. The binding records the system's own outcome, and the case is scored as registered.

- Replay admission refuses a discovery dataset such as `sample` as not fresh. Four registered cases list such a dataset: two regression cases, one role case and one relabel repair case.
- `Gate.promote` does not compare the role in reproduction evidence with the plan role. It also checks that a reviewer is named and is not the automation identity, but not reviewer authority. The role-changed and unauthorized-approval tampers were therefore accepted in the dry run, on both products.
- A single inferred claim opens no question, so the vague-requirement path records no question.

**Dry-run limitation.** The invented model key lacks the concept ids that the evaluator's model controls plant faults into, so those controls are not meaningful on fake exports. The controls themselves are unchanged. They were verified by G6, and all 18 were detected on real exports in the first trial.

## Before any new trial

A new trial needs:

- the reviewer's decision on the open item;
- a new mapping record if option (a) is chosen;
- a fresh G4–G6 record for v3, with the hashes in the JSON file;
- a new gate signature.

The first trial's result stays as recorded.
