# Design review for prereg-3

Coordinator review decisions on Q1–Q12 are recorded below. The Phase 4 coordinator completed the design review on 2026-12-16. Revision 3 records P3-G0 only. Each decision is carried into the README, [case-design.md](case-design.md), [coverage.md](coverage.md), [gate.md](gate.md) and [protocol.json](protocol.json).

## Recorded decisions

### Q1. Retire prereg-2 for acceptance?

**Decision: yes.** Prereg-2 is retired for acceptance. Its gate stays at "G8 stopped under A3" and all its records stay unchanged. It is never resumed under prereg-3.

### Q2. Model controls when the anchor edge is missing

**Decision: no substitution.** Model controls stay SELF plus eight mutations per product (18), each planted on a copy of the **actual serialized export**. A missing anchor is an explicit abort (A12). It is never replaced with a key-derived or reference-export control. Key-derived synthetic checks may only supplement evaluator validity at P3-G5, are reported separately, and earn no control credit.

Consequence: a learner that cannot find the anchor edge blocks the run rather than producing a scored F7 failure. With Q8, that makes #126 a precondition for fresh generation.

### Q3. Model case forms

**Decision: accepted.** P3 model cases use the `demonstrated` form with edge witnesses. Exploration-only model cases are mandatory: publicly through both H model cases, and privately with at least one F case per product.

### Q4. Promotion without repair

**Decision: restrict to real locator repairs, as #119 requires.** Every promotion-type case runs on a genuine locator repair. The six H promotion scenarios without a repair (authorized promotion, unauthorized promotion and assisted evidence, both products) are retained unchanged, explained, and classified as `scope_gap`. They are distinct scope gaps, never counted as successes, and are accounted for only through their equivalent P3 successors.

### Q5. Tamper twins on private F inputs

**Decision: required.** Each F twin runs on an isolated private copy in the single execution, outside the denominator, after the stubs and before scoring. P3 twins run in the capability rehearsal.

### Q6. Stratum H in the failure criteria

**Decision: keep F21.** An H `product_gap` fails acceptance. H `input_defect` and `scope_gap` non-passes are explicitly accounted for by a passing equivalent P3 successor. They stay non-passes in H.

### Q7. Capability rehearsal before F generation

**Decision: yes.** The F author must not read rehearsal output. The case-design specification, pinned at P3-G7, is the only channel from rehearsal to F, and it may carry case shape only, never system behaviour on specific values.

### Q8. Known product gaps

**Decision: stop before fresh generation, with no automatic override.** Any open `product_gap` at P3-G7 blocks P3-G8. The only route is a system revision and a new freeze from P3-G1. The protocol defines no override; adding one needs a reviewed protocol revision.

### Q9. Novelty against the sealed prereg-2 F

**Decision: private independent verifier; prior F is never publicized.** The verifier holds no other role. Only pass or fail and compared counts are published.

### Q10. Intervention case shape

**Decision: yes.** Each intervention case submits one rejected edit, then one accepted edit. Rejection reasons rotate across products and strata, with `unresolved_dependency` covered in P3. Not every reason is covered privately; counts are not changed.

### Q11. Refusal reason mapping

**Decision: accept the nine proposed reason classes.** The binding may map faithfully from distinct system records. It must never infer a reason from case identity, the expected answer or the injected tamper. An indistinguishable reason is unsupported and fails.

### Q12. Schema successors

**Decision: yes.** New schema ids `p04-prereg3-case/1` and `p04-prereg3-key/1`. The prereg-2 schemas are never edited and keep validating H.

## Remaining capability gaps

These come from the public prereg-2 records about the prereg-2 freeze (`8b0c678`). They were not re-tested for this design. Under Q8, **each one blocks fresh generation** until a new freeze closes it, or until P3-G6 evidence shows it is not a gap.

| Gap | Public evidence | Cases affected (F; P3; H) | Tracked by |
| --- | --- | --- | --- |
| Numeric exploration within visible limits; the learner fills number fields with `1`. With Q2 a missing anchor aborts | rehearsal 1, blocker 1 | `exploration_only` model cases (≥2 F; 2 H) and any case needing an undemonstrated record | #126 |
| Operator input replacement before dispatch; the #121 hook can allow, pause, approve or perform a step but not change an input | G6 note, rehearsal 1 | intervention 2 F, 2 P3, 2 H; assisted evidence 2 F, 2 P3, 2 H | #127 |
| Exclusive decision expiry; the reviewed clarification interface does not expose the journal's expiry | G6 notes, #129 | late decision 4 F, 2 P3, 2 H | #129 |
| Distinguishable refusal records for each of the nine reason classes | not established; prereg-2 mapped refusals by stage, and altered assertions only through a postcondition suffix | tampered candidate 18 F, 18 P3, 18 H | P3-G4 mapping (Q11); a system gap if records do not distinguish |
| Same-authority conflict after an approved rule may only queue re-verification and open no question | G6 note, from source reading, untested | conflict cases with that variant | #129 asks for this test; P3-G6 evidence |
| The system's #119 expectations may not cover harbor cancel, harbor register or seed add effects | G6 note, from source reading, untested | promotion cases on those procedures | P3-G6 evidence; no public issue found |
| Subject mapping for the harbor late-decision case | rehearsal 1, unsupported, unclassified | late decision (H) | P3-G4 mapping |

**Scope gap, not a capability gap:** promotion without a locator repair is outside #119 (Q4). It is not required of the system and does not block generation. Its six H scenarios are reported as `scope_gap` non-passes.

**Evaluation-side items** this design closes by specification only. They must be implemented and re-pinned before P3-G5, and none is implemented here: the `field_at_least` precondition and fail-closed unknown rules, the submitted candidate tuple, case-design gaps logged as errors, position-only relabel matching, stubs unsupported on six case shapes, the explicit A12 abort, and the pinned refusal-reason mapping table.
