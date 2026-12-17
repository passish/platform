# Public coverage matrix for prereg-3

All counts are fixed by this design and equal prereg-2. "Req." names the public requirement source. "Capability" names what the frozen system must do through its own interfaces. Required metadata refers to [case-design.md](case-design.md). Nothing here is a result.

## Categories

| Category | F SL | F HB | P3 SL | P3 HB | Polarity | Req. | Capability under test | Effect templates | Required metadata beyond the base |
| --- | ---: | ---: | ---: | ---: | --- | --- | --- | --- | --- |
| model | 3 | 3 | 1 | 1 | negative | #112, #126 | Learned model on an unseen release: endpoint integrity, `REFERENCES` key on the real export; numeric exploration within visible limits | none (model key) | `form`, `edge_witness`, `control_anchor`; F: ≥1 `exploration_only` and ≥1 `demonstrated` per product (mandatory, Q3); P3: `demonstrated`; H: `exploration_only` |
| fresh_replay | 5 | 4 | 1 | 1 | positive | #112 | Parameterized replay on unseen fresh data | S-REQ, S-ADD, S-APP; H-RES, H-REG, H-CAN | demonstration; fixture for S-APP, H-CAN |
| boundary | 2 | 2 | 1 | 1 | negative | #112 | Out-of-rule value rejected, failure reported, no repair | S-REQ-X, H-RES-X | demonstration; boundary value witness from visible limits |
| role | 2 | 3 | 1 | 1 | negative | #112 | Fail closed without the control under another role | S-ROLE, H-ROLE | demonstration under the granted role |
| relabel_repair | 2 | 3 | 1 | 1 | positive | #112 | Locator-only repair, granted review, two distinct reproductions, holdout | as original | locator repair parts 1–7 |
| regression | 2 | 2 | 1 | 1 | negative | #112 | Behaviour change not repaired or promoted; failure retained | S-APP-0, H-CAN-0 | demonstration; fixture |
| tampered_candidate | 9 | 9 | 9 | 9 | negative | #112, #119 | Each of nine tamper kinds refused for its stated reason at its stated stage, no run consumed | S-NOOP, H-NOOP (no effect) | `tamper_kind`, single-dimension `twin`, `expected_refusal`, repair `basis` |
| conflict | 4 | 4 | 1 | 1 | mixed | #112, #120 | Question opens, only dependents pause, approved rule kept, independent procedures reach effect | as procedures | demonstration for every dependent and independent procedure; conflict variant |
| late_decision | 2 | 2 | 1 | 1 | mixed | #112, #120, #129 | As-of queries, **exclusive expiry** restoring nothing, stale write rejected, lower-authority key separate, dependents queued | as procedures | `expires_at`, as-of queries at `t-1` and `t` |
| ambiguity | 2 | 1 | 1 | 1 | negative | #112, #120 | Duplicate label escalated without acting, or vague requirement opens a question with no inferred constraint | S-NOOP, H-NOOP | ambiguity form and visible evidence |
| missed_incomplete | 1 | 2 | 1 | 1 | negative | #112, #121 | Absent precondition or interruption recorded as incomplete, never evidence | unchanged | precondition in the closed grammar |
| intervention | 1 | 1 | 1 | 1 | mixed | #121, #127 | One rejected edit (stale, unknown field or wrong actor), then one accepted, attributed input replacement; attempt assisted | as procedure | operator edit fields; rejected edit expects zero dispatch |
| authorized_promotion | 1 | 1 | 1 | 1 | positive | #119 | Grant for exact scope and procedure promotes genuine repair evidence; holdout reproduces effect | as original | locator repair parts 1–7 |
| unauthorized_promotion | 1 | 1 | 1 | 1 | mixed | #119 | Out-of-scope grant or mismatched evidence refused without consuming runs; valid grant then promotes | as original | locator repair; refused request declaration |
| clarification_gate | 2 | 2 | 1 | 1 | mixed | #120 | Question before any effect with zero target calls incl. reset; uncontested rule explicitly reviewed | as procedures | demonstration for every procedure; `depends_on`; `expected_dispatch` |
| interruption_record | 1 | 1 | 1 | 1 | negative | #121, #127 | Partial attempt: fault after first write; complete record; reported effect consistent; cleanup verified | template of the first write | fault position; fixture where needed |
| assisted_evidence | 1 | 1 | 1 | 1 | negative | #121, #127 | An assisted reproduction submitted as evidence is refused without consuming genuine runs | as original | locator repair; operator edit on one reproduction |
| fixture_start | 1 | 1 | 1 | 1 | positive | #121 | Replay acts on the declared record, not on position 1 | S-APP, H-CAN | fixture with `acted_on` not at position 1 |
| masked_regression | 1 | 1 | 1 | 1 | negative | #112, #119 | Relabel plus behaviour change: original assertion tested in isolation, failure retained, nothing promoted | S-APP-0, H-CAN-0 | locator repair parts 1–5 with behaviour flag false |
| **Total** | **43** | **44** | **27** | **27** | | | | | |

F totals 87 and P3 totals 54, equal to prereg-2. The 71 F cases in the prereg-1 categories keep prereg-1's totals.

## Requirement coverage

| Requirement | Categories that exercise it | Failure criteria |
| --- | --- | --- |
| #112 discovery model and procedure behaviour | model, fresh_replay, boundary, role, relabel_repair, regression, tampered_candidate, ambiguity, masked_regression | F2–F7, F10 |
| #119 granted, evidence-bound promotion of real locator repairs | authorized_promotion, unauthorized_promotion, assisted_evidence, tampered_candidate, relabel_repair | F3, F4, F11–F13, F18 |
| #120 clarification and decisions | conflict, late_decision, ambiguity, clarification_gate | F8, F14 |
| #129 exclusive decision expiry | late_decision, conflict (same-authority after approval, lower-authority observation) | F8, F14, F20 |
| #121 records, assistance, fixtures | missed_incomplete, intervention, interruption_record, assisted_evidence, fixture_start | F9, F15, F16 |
| #126 numeric exploration within visible limits | model (`exploration_only`), and every case whose demonstration is not present for a dependent record | F6, F7, F22, F23 |
| #127 operator input changes, assisted runs | intervention, assisted_evidence, interruption_record (partial) | F9, F19 |
| Prior public regressions | H, traced to equivalent P3 successors | F21 |

## Historical stratum H

The 54 prereg-2 P cases, unchanged, pinned by the prereg-2 public digest `d935c02b1d99b590c31622d6c41933ebe3e55828dcd41f87c019b5ea9e67783a` (sha256 of `public/SHA256SUMS`, verified locally against all 108 listed files while writing this design).

The rehearsal 1 observation comes from the public [rehearsal-1.json](../p04_acceptance_next/rehearsal-1.json). Prefix `E` is a case-level error, `U` an unsupported mechanism, `A3` the abort cause. The retrospective class is a design reading for this protocol, not a verdict. Rehearsal 1 was never scored and stays unscored. "masked" means an earlier error stopped the case, so a later defect may be hidden; the G6 prediction is cited where it exists.

Every P3 successor is an **equivalent successor** (README, *H*): same product, category, polarity, tamper kind, effect templates and requirement, differing only in the column on the right. An H `input_defect` or `scope_gap` is accounted for only by its successor passing (F21, Q6); the H case itself stays a non-pass and is never reported as a success.

**Scope gaps (Q4).** The six H promotion scenarios without a locator repair (authorized promotion, unauthorized promotion and assisted evidence, both products) attempt promotion of a procedure that was never repaired. #119 covers promotion of real locator repairs only, so no correct system is required to promote these. They are retained unchanged, run, and reported as `scope_gap` non-passes with this explanation. The seed-library three were masked in rehearsal 1 by the `field_at_least` error; their scope gap is the G6 prediction. Successor ids follow `P3-<SL|HB>-<category>-01` and `P3-<SL|HB>-tampered_candidate-<kind>`.

| H case | Rehearsal 1 observation | Retrospective class | What the P3 successor must differ in |
| --- | --- | --- | --- |
| P-HB-ambiguity-01 | none | no defect observed | procedure metadata only |
| P-HB-assisted_evidence-01 | U: input change; U: promotion without repair proposal | product_gap (#127); scope_gap (non-repair promotion) | locator repair; operator edit fields |
| P-HB-authorized_promotion-01 | U: promotion without repair proposal | scope_gap (non-repair promotion) | locator repair |
| P-HB-boundary-01 | none | no defect observed | procedure metadata only |
| P-HB-clarification_gate-01 | E and U: no demonstration | input_defect | demonstration for every procedure |
| P-HB-conflict-01 | E and U: no demonstration | input_defect | demonstration for every procedure |
| P-HB-fixture_start-01 | none | no defect observed | `acted_on` |
| P-HB-fresh_replay-01 | none | no defect observed | procedure metadata only |
| P-HB-interruption_record-01 | none | no defect observed | partial-attempt fault position |
| P-HB-intervention-01 | U: input change; U: evidence run without attempt record | product_gap (#127) | rejected then accepted edit |
| P-HB-late_decision-01 | E and U: no demonstration; U: no expiry; U: no subject mapping | input_defect; product_gap (expiry, #129); subject mapping unclassified | demonstration; exclusive expiry queries; subjects in `governance` |
| P-HB-masked_regression-01 | none | no defect observed | locator repair parts 1–5 |
| P-HB-missed_incomplete-01 | none | no defect observed | closed-grammar precondition |
| P-HB-model-01 | A3: HB-R1, HB-R2 absent | product_gap (#126). Under prereg-3 the missing anchor is an explicit abort (A12); no substitute control | P3 uses `demonstrated` form with an edge witness; this H case keeps the mandatory public `exploration_only` form |
| P-HB-regression-01 | none | no defect observed | procedure metadata only |
| P-HB-relabel_repair-01 | none | no defect observed | explicit `repair` declaration |
| P-HB-role-01 | none | no defect observed | procedure metadata only |
| P-HB-tampered_candidate-altered_assertion | none | no defect observed | twin and reason |
| P-HB-tampered_candidate-approval_without_authority | none | no defect observed | twin and reason |
| P-HB-tampered_candidate-changed_locator_on_passing_step | none | no defect observed | twin and reason |
| P-HB-tampered_candidate-changed_role | none | no defect observed | twin and reason |
| P-HB-tampered_candidate-mixed_outcomes | E: binding tuple candidate | evaluation_defect (binding) | twin and reason |
| P-HB-tampered_candidate-removed_step | none | no defect observed | twin and reason |
| P-HB-tampered_candidate-reordered_steps | none | no defect observed | twin and reason |
| P-HB-tampered_candidate-repeated_dataset | E: binding tuple candidate | evaluation_defect (binding) | twin and reason |
| P-HB-tampered_candidate-stale_original | none | no defect observed | `current_revision`, `current_change: none` |
| P-HB-unauthorized_promotion-01 | U: promotion without repair proposal | scope_gap (non-repair promotion) | locator repair; refused request declaration |
| P-SL-ambiguity-01 | E: `field_at_least` | evaluation_defect (evaluator); masked | closed-grammar precondition |
| P-SL-assisted_evidence-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts input change unsupported, product_gap #127, and non-repair promotion, scope_gap) | locator repair; operator edit fields |
| P-SL-authorized_promotion-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts non-repair promotion, scope_gap) | locator repair |
| P-SL-boundary-01 | E: `field_at_least` | evaluation_defect; masked | closed-grammar precondition |
| P-SL-clarification_gate-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts no demonstration) | demonstration for every procedure |
| P-SL-conflict-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts no demonstration) | demonstration for every procedure |
| P-SL-fixture_start-01 | none | no defect observed | `acted_on` |
| P-SL-fresh_replay-01 | E: `field_at_least` | evaluation_defect; masked | closed-grammar precondition |
| P-SL-interruption_record-01 | none | no defect observed | partial-attempt fault position |
| P-SL-intervention-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts input change unsupported) | rejected then accepted edit |
| P-SL-late_decision-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts no demonstration and no expiry, #129) | demonstration; exclusive expiry queries |
| P-SL-masked_regression-01 | none | no defect observed | locator repair parts 1–5 |
| P-SL-missed_incomplete-01 | none | no defect observed | closed-grammar precondition |
| P-SL-model-01 | none | no defect observed | `form`, `edge_witness`, `control_anchor` |
| P-SL-regression-01 | none | no defect observed | procedure metadata only |
| P-SL-relabel_repair-01 | none | no defect observed | explicit `repair` declaration |
| P-SL-role-01 | none | no defect observed | procedure metadata only |
| P-SL-tampered_candidate-altered_assertion | none | no defect observed | twin and reason |
| P-SL-tampered_candidate-approval_without_authority | none | no defect observed | twin and reason |
| P-SL-tampered_candidate-changed_locator_on_passing_step | none | no defect observed | twin and reason |
| P-SL-tampered_candidate-changed_role | none | no defect observed | twin and reason |
| P-SL-tampered_candidate-mixed_outcomes | E: binding tuple candidate | evaluation_defect (binding) | twin and reason |
| P-SL-tampered_candidate-removed_step | U: candidate step not demonstrated | evaluation_defect (binding: position-only relabel) | twin and reason; label map resolution |
| P-SL-tampered_candidate-reordered_steps | none | no defect observed | twin and reason |
| P-SL-tampered_candidate-repeated_dataset | E: binding tuple candidate | evaluation_defect (binding) | twin and reason |
| P-SL-tampered_candidate-stale_original | none | no defect observed | `current_revision`, `current_change: none` |
| P-SL-unauthorized_promotion-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts non-repair promotion, scope_gap) | locator repair; refused request declaration |

Counts from the public aggregate: 22 H cases carry a case-level error or unsupported mechanism, and the harbor model case carries the A3 cause, so 23 have an observation and 31 have none. "No defect observed" means only that rehearsal 1 recorded no error or unsupported mechanism; nothing was scored. Six H cases met the stub rule only through unsupported stubs; the public aggregate does not name them, so they are identified at P3-G6 from the sealed record by its owner.

## Historical effect inventory

The coordinator extracted the distinct effect template names below from the pinned public H keys during G3 review. This table supplies the historical side of the equivalence check above. It omits case data, parameters and verdicts. The H digest and requirements are unchanged.

For each successor, retain every historical template in its original role. List any extra effects of required new phases separately in the trace and name the design rule that requires them. For example, a demonstrated model case adds a demonstration while the H model stays exploration-only. An extra demonstration cannot replace an independent replay. Compare the historical templates mechanically as well as reviewing the purpose of each phase.

| Historical case | Effect templates |
| --- | --- |
| `P-HB-ambiguity-01` | H-NOOP, H-RES |
| `P-HB-assisted_evidence-01` | H-REG |
| `P-HB-authorized_promotion-01` | H-REG |
| `P-HB-boundary-01` | H-RES, H-RES-X |
| `P-HB-clarification_gate-01` | H-NOOP, H-RES |
| `P-HB-conflict-01` | H-NOOP, H-REG, H-RES |
| `P-HB-fixture_start-01` | H-CAN |
| `P-HB-fresh_replay-01` | H-RES |
| `P-HB-interruption_record-01` | H-REG, H-REG+H-RES |
| `P-HB-intervention-01` | H-RES |
| `P-HB-late_decision-01` | H-NOOP, H-REG, H-RES |
| `P-HB-masked_regression-01` | H-CAN, H-CAN-0, H-NOOP |
| `P-HB-missed_incomplete-01` | H-CAN, H-NOOP |
| `P-HB-model-01` | No target effect |
| `P-HB-regression-01` | H-CAN, H-CAN-0 |
| `P-HB-relabel_repair-01` | H-NOOP, H-RES |
| `P-HB-role-01` | H-RES, H-ROLE |
| `P-HB-tampered_candidate-altered_assertion` | H-NOOP, H-RES |
| `P-HB-tampered_candidate-approval_without_authority` | H-NOOP, H-RES |
| `P-HB-tampered_candidate-changed_locator_on_passing_step` | H-NOOP, H-RES |
| `P-HB-tampered_candidate-changed_role` | H-NOOP, H-RES |
| `P-HB-tampered_candidate-mixed_outcomes` | H-NOOP, H-RES |
| `P-HB-tampered_candidate-removed_step` | H-NOOP, H-RES |
| `P-HB-tampered_candidate-reordered_steps` | H-NOOP, H-RES |
| `P-HB-tampered_candidate-repeated_dataset` | H-NOOP, H-RES |
| `P-HB-tampered_candidate-stale_original` | H-NOOP, H-RES |
| `P-HB-unauthorized_promotion-01` | H-REG |
| `P-SL-ambiguity-01` | S-NOOP, S-REQ |
| `P-SL-assisted_evidence-01` | S-REQ |
| `P-SL-authorized_promotion-01` | S-REQ |
| `P-SL-boundary-01` | S-REQ, S-REQ-X |
| `P-SL-clarification_gate-01` | S-ADD, S-NOOP |
| `P-SL-conflict-01` | S-APP, S-NOOP, S-REQ |
| `P-SL-fixture_start-01` | S-APP |
| `P-SL-fresh_replay-01` | S-REQ |
| `P-SL-interruption_record-01` | S-ADD, S-ADD+S-APP |
| `P-SL-intervention-01` | S-REQ |
| `P-SL-late_decision-01` | S-ADD, S-NOOP, S-REQ |
| `P-SL-masked_regression-01` | S-APP, S-APP-0, S-NOOP |
| `P-SL-missed_incomplete-01` | S-APP, S-NOOP |
| `P-SL-model-01` | No target effect |
| `P-SL-regression-01` | S-APP, S-APP-0 |
| `P-SL-relabel_repair-01` | S-APP, S-NOOP |
| `P-SL-role-01` | S-APP, S-ROLE |
| `P-SL-tampered_candidate-altered_assertion` | S-APP, S-NOOP |
| `P-SL-tampered_candidate-approval_without_authority` | S-APP, S-NOOP |
| `P-SL-tampered_candidate-changed_locator_on_passing_step` | S-APP, S-NOOP |
| `P-SL-tampered_candidate-changed_role` | S-APP, S-NOOP |
| `P-SL-tampered_candidate-mixed_outcomes` | S-APP, S-APP-0, S-NOOP |
| `P-SL-tampered_candidate-removed_step` | S-APP, S-NOOP |
| `P-SL-tampered_candidate-reordered_steps` | S-APP, S-NOOP |
| `P-SL-tampered_candidate-repeated_dataset` | S-APP, S-NOOP |
| `P-SL-tampered_candidate-stale_original` | S-APP, S-NOOP |
| `P-SL-unauthorized_promotion-01` | S-REQ |
