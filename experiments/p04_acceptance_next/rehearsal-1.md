# Public rehearsal 1: diagnosis of the A3 abort

Protocol `p04-acceptance-112-prereg-2`, stratum P only. The rehearsal ran at tree `b970bf5` with evaluator revision 4 (`d310340b…f16a`) and aborted under A3 before scoring. Its sealed record and diagnostics were verified against the seal `e101c06f8b841f8425014edd6e7b2df08a4b668748189915282bf565cac7ed72` and then read for this note. The aggregate is in [rehearsal-1.json](rehearsal-1.json).

This note records no gate. G8 is not recorded. The analysis did not:

- run, rerun or score anything;
- read F material or earlier private trials;
- change any sealed artifact, the protocol, a case, a key or an expectation.

Its inputs were the rehearsal record and diagnostics, the public P cases and keys, the revision-4 evaluator and the frozen public sources. Failed controls are reported apart from unscored system outputs.

The earlier prereg-1 trial-2 result of 54 passes out of 71 belongs to a different protocol. It stays as recorded and is not comparable with this rehearsal, which has no score.

## Outcome

| Item | Result |
| --- | --- |
| Preconditions | all held |
| Stubs on P | 0 violations. 48 cases failed by all three stubs, 6 unsupported for all three |
| Freshness, harbor | 2 offers, both refused, no target writes |
| Freshness, seed library | error before any offer (`KeyError` on the `field_at_least` precondition form) |
| Model controls, seed library | SELF and 8 of 8 mutations detected. Extra control detected |
| Model controls, harbor | SELF and 6 of 8 mutations detected. Swapped and dropped required edge not plantable. Extra control detected |
| Abort | A3, before scoring |

## Blocker 1: HB-R1 absent from the harbor export

The harbor model case explores `empty` and two fresh datasets under variant V0, which enforces `minimum_nights` 2. It declares no demonstration. HB-R1 (reservation berth to berth code) is the first required edge in the key.

The learned export holds one `references` edge, from the reserve form's vessel field to vessels, which corresponds to HB-R3. It holds no reservation concept, so HB-R1 and HB-R2 are both absent. The only Book berth action observed has the effect `reject`.

**Cause, from the frozen public source:**

- Without a demonstrated value, the frozen learner fills every number field with `1`.
- The harbor target accepts a booking only when `minimum_nights <= nights <= 14` and the vessel is known.
- Every exploratory booking is therefore rejected, so no reservation, reservation detail screen or reservation attribute ever exists to discover.
- Seed library has no such gap: its loan rule accepts `1`, which is why both seed required edges were present.

The swapped and dropped controls are planted on the first required edge. They were therefore not plantable, and v3 deliberately treats that as a failure, not a silent pass.

**Not a binding error.** The binding passed exactly the declared datasets, roles and variant. The learner explored to completion. The export is a faithful copy.

**No legitimate binding-only or evaluator-only fix exists under this protocol.** Each available route is excluded:

- A different anchor edge, such as HB-R3, would select a different edge than registered.
- Reordering the key, adding a demonstration, exploring `sample` (which already holds a reservation) or changing `minimum_nights` would alter the registered cases or expectations.
- Rewriting the learner's inputs inside the binding would tamper with the system under test.

The case keeps its declared expectation. If scored, its export would lack HB-R1 and HB-R2.

## Blocker 2: seed freshness `KeyError`

Ten seed cases declare the precondition `{"collection": "varieties", "field_at_least": {"stock": "$packets"}, "where": {"name": "$variety"}}` beside an `exactly: 1` rule. These are all the public seed cases that use this form, including the fresh-replay case that the freshness control uses.

- This is a registered public input form. The case schema allows any precondition array, and it encodes the S-REQ rule `n <= stock` from [effects.md](effects.md).
- The evaluator's `preconditions.unmet` reads `rule["exactly"]` unconditionally and raises. The defect is in evaluator code, not in the binding.

The same error stopped dataset choice in all ten cases during the system run. Their replays never ran, so further defects in those cases may still be hidden.

**Fix:** an evaluator revision.

- Support `field_at_least`: every item matching `where` has an integer field value at least the resolved argument, and the companion `exactly` rule still gives existence.
- Report any unknown rule shape as an unmet precondition with its reason, never as an exception.

This needs a new G6 pin and a repeated G7, but no protocol change. The `field_at_least` reading should be confirmed at G6 review, because the schema does not define it.

## Audit of all 54 public observations

There were no runner exceptions. 17 cases carry case-level errors, which G8 would count as binding errors. 8 cases carry unsupported mechanisms, 3 cases have both, and 32 have neither.

| Finding | Cases | Owner and route |
| --- | --- | --- |
| `KeyError` on `field_at_least` | 10 seed cases | evaluator revision, G6 re-pin and G7 repeat |
| `'tuple' object has no attribute 'scope'` | tampered mixed outcomes and repeated dataset, both products (4) | binding-only, see below |
| Reviewed case-design gap (no demonstration for a granted procedure) logged as a case error | harbor clarification gate, conflict and late decision (3) | binding-only, see below |
| Removed-step candidate unsupported | seed tampered removed step (1) | binding-only, see below |
| Unsupported mechanisms already listed at G6 | input-change intervention (2), promotion without a repair proposal (3), no demonstration (3), decision expiry (1), subject mapping (1) | count as failures. The missing attempt record of the harbor intervention case follows from its unexecuted intervention run |

**Binding defects:**

1. **Submitted candidate passed as a tuple.** `_plan_for_run` passes the `(candidate, difference)` pair from `_submitted_candidate()` into `Plan.with_procedure`. That method is an unvalidated `dataclasses.replace`. The failure surfaces in `clarifications.decide`, which runs outside the run-level try in `replay`, so it ends the whole case.
   - Fix: unpack the candidate.
   - Fix: move `decide` inside the run-level guard, so that any later error stays a run-level binding error.
2. **Case-design gap logged as an error.** The decide-grant mapping writes a reviewed case-design gap into the case errors instead of recording it as unsupported, as decision 1 requires. Fix: record it on a grant observation as unsupported.
3. **Relabel matched by position.** Relabelled candidate steps are matched by position only. After a removed step, the positions shift. Fix: resolve relabels through the case's own declared variant label map before falling back to position.

**Test-design observations:**

- The harbor model case is not achievable by the frozen learner from its declared inputs (blocker 1).
- 6 cases meet the at-least-one-stub rule only because every stub is unsupported there, not through discrimination.
- F material was not read, so whether F's harbor model cases share blocker 1 is unknown.

## Decision evidence

**No binding-only fix addresses both blockers.**

| Item | Binding only (pin at G8) | Evaluator revision (G6 re-pin, G7 repeat) | Successor protocol or learner revision |
| --- | --- | --- | --- |
| Harbor A3, HB-R1 unplantable | no | no | yes |
| Seed freshness `KeyError` | no | yes | no |
| Tuple candidate (4 cases) | yes | no | no |
| Case-design gap as error (3 cases) | yes | no | no |
| Removed-step relabel (1 case) | yes | no | no |

## Proposed minimal scoped work

**Under this protocol:**

1. **Evaluator revision 5:** change only `evaluator/preconditions.py` for `field_at_least` and fail-closed unknown shapes.
   - Re-pin G6, then repeat G7.
   - Public test: synthetic snapshots for a satisfied rule, an unsatisfied rule, a non-integer value and an unknown shape, plus the public seed fresh-replay preconditions on their declared datasets as input-only checks.
2. **Binding revision:** a new sealed sibling with the three binding fixes, pinned at G8.
   - Public tests:
     - a planned submitted candidate holds a procedure object;
     - a decide-grant case-design gap is recorded as unsupported;
     - a removed-step candidate with a declared relabel maps to the demonstrated step.
3. **Rehearsal 2** to a new record directory. Rehearsal 1 stays sealed as recorded.

**Harbor blocker, which needs one of these with a recorded deviation; the earlier results stay as recorded:**

- **Successor protocol, control rule (the smallest change):** plant the swapped and dropped controls on the matched required edge in a copy of the key-derived reference export when the learner export lacks it. The learner export is still scored unchanged and fails on the missing edges. This departs from the registered wording "a copy of the serialized learner export", so it cannot be adopted here.
- **Successor protocol, case design:** a harbor model case with a declared reservation demonstration, or a variant whose minimum the learner's exploration can meet. Either changes registered case inputs.
- **Learner revision:** exploration that chooses number values within limits it has seen, or retries a rejected form with another value. This needs a new freeze and repeats G1 onward.

  Public test: a synthetic harbor target check that a booking with `1` night is rejected under a minimum of 2, plus a discovery test on the public harbor target showing a reservation concept without `sample`.

None of this work was started. Which route to take for the harbor blocker is a decision for the protocol owner.
