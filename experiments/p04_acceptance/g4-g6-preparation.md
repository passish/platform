# G4 and G6 preparation for protocol p04-acceptance-112-prereg-1

Status: **prepared, not signed.** G1–G8 in [gate-111.md](gate-111.md) are still pending, and no execution is authorized. This record does not change the protocol, cases, verdicts, key or criteria. The registered files keep their checksums. The details are in [g4-g6-preparation.json](g4-g6-preparation.json).

## G4: binding to the frozen #111 API

The binding targets the public #111 contract `p04-replay-1.1` at commit `29ae0b2`. I read only the #111 interface sources. I did not read the #111 tests, evidence, results or #111's own verifier and expectations. The evaluator and the binding are private and pinned by SHA-256. The binding has been byte-compiled and linted. It has never been run.

| Support | Cases | Effect on acceptance |
| --- | ---: | --- |
| Mapped to an observable record of the public API | 53 | Scored by the private evaluator |
| Unsupported: no pause of dependent replays, no intervention record | 4 | Count as failures, as registered |
| Pending: model accessor (6 cases), claims and knowledge binding (8 cases) | 14 | Count as failures until bound and re-pinned before the gate |

Reading the frozen source shows interface risks. These are predictions, not results:

- 3 cases use non-fresh data that #111 admission refuses.
- 2 boundary cases are refused before the target can reject them.
- 2 interrupted runs leave no stored record.
- 3 unseen variants share their release name and relabel with the public #111 scenario. This limits their independence.

The criteria stay unchanged.

The binding makes these choices. Each one needs owner review:

- Every case gets its own isolated session.
- The original failure of a repair is observed on the holdout dataset, because the gate refuses reproductions on the failed run's dataset.
- The verification flags passed to the gate come from the private oracle.
- Tampered candidates are given evidence that is forged to be consistent with them.

## G6: evaluator self-check and validity controls

The self-test uses only invented synthetic exports and run bundles. It imports no repository code.

- All 18 registered validity controls were detected on invented exports, and again on exports derived from the key. They include invented nonexistent, wrong-kind, cross-scope and out-of-range endpoints, a fabricated entity, and wrong links between valid endpoint kinds.
- 12 additional sensitivity checks passed.
- 41 verdict-mapping checks passed, positive and negative, over 14 verdict kinds.
- The evaluator's endpoint table matches the pinned `model.py`, checked by static parsing.

The evaluator records its readings of registered wording. Each reading is the stricter one, and all are listed privately for review.

## Left for the owner

- Review the private mapping, the interpretations and the binding decisions.
- Name the model accessor and approve a claims binding, or accept those 14 cases as failures.
- Re-pin, then sign G1–G8.
