# Design review for prereg-3

P3-G0 needs an answer or an explicit, owned deferral for each question below. Each has a proposed answer, which is the design's default if accepted. None is decided.

## Design questions

### Q1. Retire prereg-2 for acceptance?

Proposed: yes. Prereg-2's gate stays at "G8 stopped under A3" and its records stay unchanged. Alternative: finish prereg-2 with evaluator revision 5 and the binding fixes. Rehearsal 1 showed that route still aborts on the harbor model control (A3) unless the registered control wording changes, which prereg-2 cannot do.

### Q2. Plant model controls on a key-derived reference export when the anchor edge is missing?

Proposed: yes, while the learner's real export is always the only thing scored. Alternative: keep "copy of the learner export" and accept that a missing edge aborts the run. That ties evaluator validity to learner success.

### Q3. Model case forms

Proposed: P3 model cases use the `demonstrated` form with edge witnesses. The `exploration_only` form is covered publicly by H (`P-HB-model-01`, `P-SL-model-01`) and privately by at least one F case per product. Alternative: P3 also exploration-only, which makes P3 fail on any product without #126.

### Q4. Promotion without repair

The frozen gate promotes only locator repairs. Proposed: every promotion-type case runs on a genuine locator repair, and promotion of a newly learned procedure without a repair is out of scope and listed as a limitation. Alternative: require non-repair promotion, which is a product gap today and would make every promotion case fail until it exists. #119's public text decides which reading is correct; this design did not read it.

### Q5. Tamper twins on private F inputs

Proposed: run each F twin on an isolated copy in the single execution, outside the denominator, after stubs and before scoring. This shows the system on private inputs that are not scored. Alternative: twins only on P3, with a static single-dimension check on F. That leaves open whether an F refusal discriminates.

### Q6. Stratum H in the failure criteria

Proposed: F21 as written: an H `product_gap` fails acceptance, and an H `input_defect` is acceptable only if its P3 successor passes. Alternative: report H only, with no acceptance effect.

### Q7. Capability rehearsal before F generation

Proposed: yes, as required. The F author must not read rehearsal output. The case-design specification, which rehearsal may change before P3-G7, is the only channel. Reviewers should confirm that this channel carries no information about the system's behaviour on specific values, only about case shape.

### Q8. Proceed with known product gaps

If P3-G6 lists open product gaps (for example #126, #127 or decision expiry not in the freeze), proposed: **stop** and revise the system rather than commit fresh private inputs to a certain failure. The owner may still record "proceed" at P3-G7.

### Q9. Novelty against the sealed prereg-2 F

Proposed: the private verifier compares F against the prereg-2 F seal, and the F author never sees it. Alternative: release prereg-2 F publicly as historical material first, which would make it public and add it to the public novelty corpus. That changes its visibility and needs owner authority.

### Q10. Intervention case shape

Proposed: each intervention case submits one rejected edit then one accepted edit, rotating the rejection reason (`stale`, `unknown_field`, `wrong_actor`) across products and strata, with `unresolved_dependency` covered in P3. With one case per product in F, not every rejection reason is covered privately. Alternative: add cases, which changes the fixed counts and is not proposed.

### Q11. Refusal reason mapping

Proposed: the closed reason set in [case-design.md](case-design.md#tampered-candidates) must be mappable from the system's own refusal records at P3-G4. If the frozen system refuses without a distinguishable reason, the tamper cases are unsupported and fail. Reviewers should confirm the set before P3-G3, because it constrains the system interface.

### Q12. Schema successors

Proposed: new schema ids `p04-prereg3-case/1` and `p04-prereg3-key/1`, written after P3-G0 by the public case author's reviewer, never edits to the prereg-2 schemas. The precondition grammar and the new metadata fields become required there.

## Unresolved capability gaps

These are what the frozen system at the prereg-2 freeze (`8b0c678`) is reported, by the public prereg-2 records, not to do. They were not re-tested for this design. Each stays a `product_gap` unless a new freeze closes it, and its cases stay in the denominator.

| Gap | Public evidence | Cases affected (F; P3) | Tracked by |
| --- | --- | --- | --- |
| Numeric exploration within visible limits; the learner fills number fields with `1` | rehearsal 1, blocker 1 | `exploration_only` model cases, at least 2 F, plus H model; any case needing an undemonstrated record | #126 |
| Operator input replacement before dispatch; the #121 hook can allow, pause, approve or perform a step but not change an input | G6 note, rehearsal 1 | intervention 2 F, 2 P3; assisted evidence 2 F, 2 P3 | #127 |
| Decision expiry; the decision interface has no expiry | G6 notes | late decision 4 F, 2 P3 | no public issue found by this design; needs one |
| Promotion without a repair proposal | G6 notes | none under Q4's proposed answer; all promotion cases otherwise | owner decision (Q4) |
| Distinguishable refusal reasons for each tamper kind | not established; prereg-2 mapped refusals by stage, and altered assertions only through a postcondition suffix | tampered candidate 18 F, 18 P3 | P3-G4 mapping (Q11) |
| Equal-authority conflict after an approved rule may only queue re-verification and open no question | G6 note, from source reading, untested | conflict cases with that variant | P3-G6 evidence |
| The system's #119 expectations may not cover harbor cancel, harbor register or seed add effects | G6 note, from source reading, untested | promotion cases on those procedures | P3-G6 evidence |
| Subject mapping for the harbor late-decision case | rehearsal 1, unsupported, unclassified | late decision | P3-G4 mapping |

Evaluation-side gaps that this design closes by specification, and that must be implemented and re-pinned before P3-G5: the `field_at_least` precondition and fail-closed unknown rules, the submitted candidate tuple, case-design gaps logged as errors, position-only relabel matching, stubs unsupported on six case shapes, and model controls that are unplantable when the anchor edge is missing. None of these is implemented by this design.
