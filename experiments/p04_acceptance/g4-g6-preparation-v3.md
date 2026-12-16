# G4–G6 preparation, binding v3.1

Status: **prepared for review, not signed.** No registered case has been executed with binding v3 or v3.1, and this record authorizes no execution. It follows the [v3 preflight](binding-v3-preflight.md) and applies the owner's decision on its open item. Exact checksums are in [g4-g6-preparation-v3.json](g4-g6-preparation-v3.json). The first trial ([results-aggregate.json](results-aggregate.json)), the preregistration, the cases, the expected key, the verdicts, the failure criteria, the [#111 gate](gate-111.md), the learner, the replay, the evaluator and bindings v1–v3 are all unchanged.

## Decision applied

The owner chose option (a) for the lower-authority late-decision path. Its registered verdict needs two things: a lower-authority observation stored under its own key, and a re-verification queue entry. The frozen public learner and knowledge interface emits neither. Binding v3.1 therefore records that path as unsupported and does not execute it. The case scores as a failure and stays in the 71-case denominator. Its bundle keeps the v3 preflight error (`assertion identity is fixed once proposed`) and the explanation. No observation, approval or queue entry is simulated. Every other path is byte-identical to v3.

## G3 inputs, re-verified

- The frozen tree was staged as before: `git archive 4dd898a`, with only `experiments/p04_replay` overlaid from `4a58ff4`.
- All 14 registered pins matched, including the ADR.
- The replay manifest `freeze-1.1.json` matched its pinned SHA-256, and so did every file it lists.
- All five discovery freeze files matched, and so did the gate re-pins for claims and procedures.
- The staged tree was removed afterwards.

## G4: binding and mapping

- The additive mapping record v3.1 sits beside the unchanged v2/v3 mapping. **66 cases are bound and 5 are unsupported**: the 4 registered at G4 plus this path. The denominator stays at 71.
- Authentic and simulated approvals are unchanged for all other cases. They remain separate.

## G5: checksums

- The registered private checksum list verifies and still equals its pin in [digests.json](digests.json).
- The checksum lists of v1, v2, v3, v3.1 and the sealed first trial all verify. All files are owner-only and read-only.
- The SHA-256 of every v3.1 artifact is in the JSON record.

## G6: controls and dry run, repeated

- The evaluator self-test detected all 18 registered controls and reproduced its report byte for byte. All 22 driver checks passed.
- The constructor check with invented inputs passed 36 of 36.
- The synthetic dry run used 48 purpose-built fake cases on both products.
  - With v3.1, all 48 outcomes match the expected outcome: 37 pass and 11 fail, with no binding errors.
  - Compared with v3, only the lower-authority path differs: its binding error becomes an unsupported failure.

## Readiness and limitations

The binding is ready for owner review of this G4–G6 record and a new gate signature. These limitations remain:

- **5 of 71 cases cannot pass by construction.** These are the unsupported paths, so acceptance under this protocol cannot succeed with the frozen interfaces.
- **Interruption cases cannot pass.** An interruption leaves no run record.
- **Frozen-system behaviour found in preflight** may cause further failures. These observations are not score predictions:
  - Replay admission refuses non-fresh discovery datasets.
  - `Gate.promote` checks neither the role of reproduction evidence nor reviewer authority.
  - A single inferred claim opens no question.
- **The dry-run inputs are invented** and test plumbing only. Model controls were verified by G6 and on real exports in the first trial.
- **The three public variant overlaps recorded at G4 remain.**
