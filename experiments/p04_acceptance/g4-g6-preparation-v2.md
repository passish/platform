# G4 and G6 preparation, binding v2

Status: **prepared, not signed.** G1–G8 in [gate-111.md](gate-111.md) remain pending, and no execution is authorized. This record supersedes the binding in [g4-g6-preparation.md](g4-g6-preparation.md). The v1 artifacts, the registered protocol, the cases, the key and the evaluator are unchanged. Details and checksums are in [g4-g6-preparation-v2.json](g4-g6-preparation-v2.json).

## G4: binding

Binding v2 targets `p04-replay-1.1` at `29ae0b2`. With the owner's read-only authorization, I inspected the discovery learner, knowledge and model, the #9 claims journal and the frozen #111 replay files. Their hashes equal the pins.

- **67 of 71 cases are bound through public APIs.** The 14 cases that v1 left pending are now bound: 6 model cases through `Session.model`, and 8 claims cases through `Session.knowledge` and its journal.
- **The 4 unsupported cases stay recorded nonruns and score as failures.** They are the dependent-replay pause cases and the intervention cases.
- **Approvals.** The registered demonstrations carry no statements, and the learner admits an approval only for competing statements. So an approval is supplied only where a registered case names an approved rule or a policy history, with values taken from the registered fixtures.
  - 6 cases use authentic `Knowledge.answer` approvals by a granted actor.
  - 2 bitemporal fixtures use simulated journal approvals, labelled as such, because `Knowledge` cannot express their effective and recorded ticks.
  - Every approval is recorded in the case evidence.
- **Failure data.** Original failures of relabel repairs, and the tamper controls built on them, use 2 dedicated, collision-checked failure datasets. The holdout stays unseen until the promoted replay.
- **Evidence kept.** Every case keeps its replayer ledger, the stop reasons, port errors, reset and cleanup observations, the nonruns and the binding errors.

Interface risks found by reading the source; these are predictions, not results:

| Risk | Cases |
| --- | ---: |
| Non-fresh data refused at admission | 3 |
| An interrupted run leaves no record | 2 |
| No question mechanism for a non-numeric requirement | 2 |
| Observations do not queue re-verification | 1 |
| Unseen variants share their release name and relabel with the public #111 scenario | 3 |

All criteria are unchanged.

## G6: synthetic self-tests

I repeated the registered self-test in the new directory. It used only invented exports, bundles and fakes.

- **Registered validity controls:** all 18 detected on invented exports, and all 18 again on exports derived from the key.
- **Additional sensitivity checks:** 12 of 12 passed.
- **Verdict-mapping checks:** 41 of 41 passed.
- **Driver checks:** 22 of 22 passed. They cover reset capture, cleanup detection, stop reasons, refusals, interruption nonruns, dedicated failure data, substitution, binding errors and claims pass-through.
- **Determinism:** the report is byte-identical to the v1 report.
- **Static checks:** ruff is clean. ty finds no unresolved attribute or call errors against the `29ae0b2` sources.

The binding itself has not been run against any learner, candidate, demonstration, case, replay or target.

## Left for the owner

Review the approval rule, the translation of claim keys, the failure datasets and the interface risks. Then sign G1–G8, or return them.
