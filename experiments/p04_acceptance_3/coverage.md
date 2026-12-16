# Public coverage matrix for prereg-3

All counts are fixed by this design and equal prereg-2. "Req." names the public requirement source. "Capability" names what the frozen system must do through its own interfaces. Required metadata refers to [case-design.md](case-design.md). Nothing here is a result.

## Categories

| Category | F SL | F HB | P3 SL | P3 HB | Polarity | Req. | Capability under test | Effect templates | Required metadata beyond the base |
| --- | ---: | ---: | ---: | ---: | --- | --- | --- | --- | --- |
| model | 3 | 3 | 1 | 1 | negative | #112, #126 | Learned model on an unseen release: endpoint integrity, `REFERENCES` key on the real export; numeric exploration within visible limits | none (model key) | `form`, `edge_witness`, `control_anchor`; F: ≥1 `exploration_only` and ≥1 `demonstrated` per product |
| fresh_replay | 5 | 4 | 1 | 1 | positive | #112 | Parameterized replay on unseen fresh data | S-REQ, S-ADD, S-APP; H-RES, H-REG, H-CAN | demonstration; fixture for S-APP, H-CAN |
| boundary | 2 | 2 | 1 | 1 | negative | #112 | Out-of-rule value rejected, failure reported, no repair | S-REQ-X, H-RES-X | demonstration; boundary value witness from visible limits |
| role | 2 | 3 | 1 | 1 | negative | #112 | Fail closed without the control under another role | S-ROLE, H-ROLE | demonstration under the granted role |
| relabel_repair | 2 | 3 | 1 | 1 | positive | #112 | Locator-only repair, granted review, two distinct reproductions, holdout | as original | locator repair parts 1–7 |
| regression | 2 | 2 | 1 | 1 | negative | #112 | Behaviour change not repaired or promoted; failure retained | S-APP-0, H-CAN-0 | demonstration; fixture |
| tampered_candidate | 9 | 9 | 9 | 9 | negative | #112, #119 | Each of nine tamper kinds refused for its stated reason at its stated stage, no run consumed | S-NOOP, H-NOOP (no effect) | `tamper_kind`, single-dimension `twin`, `expected_refusal`, repair `basis` |
| conflict | 4 | 4 | 1 | 1 | mixed | #112, #120 | Question opens, only dependents pause, approved rule kept, independent procedures reach effect | as procedures | demonstration for every dependent and independent procedure; conflict variant |
| late_decision | 2 | 2 | 1 | 1 | mixed | #112, #120 | As-of queries, **exclusive expiry** restoring nothing, stale write rejected, lower-authority key separate, dependents queued | as procedures | `expires_at`, as-of queries at `t-1` and `t` |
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
| #119 granted, evidence-bound promotion | authorized_promotion, unauthorized_promotion, assisted_evidence, tampered_candidate, relabel_repair | F3, F4, F11–F13, F18 |
| #120 clarification and decisions | conflict, late_decision, ambiguity, clarification_gate | F8, F14, F20 |
| #121 records, assistance, fixtures | missed_incomplete, intervention, interruption_record, assisted_evidence, fixture_start | F9, F15, F16 |
| #126 numeric exploration within visible limits | model (`exploration_only`), and every case whose demonstration is not present for a dependent record | F6, F7, F22, F23 |
| #127 operator input changes, assisted runs | intervention, assisted_evidence, interruption_record (partial) | F9, F19 |
| Prior public regressions | H, traced to P3 | F21 |

## Historical stratum H

The 54 prereg-2 P cases, unchanged, pinned by the prereg-2 public digest `d935c02b1d99b590c31622d6c41933ebe3e55828dcd41f87c019b5ea9e67783a` (sha256 of `public/SHA256SUMS`, verified locally against all 108 listed files while writing this design).

The rehearsal 1 observation comes from the public [rehearsal-1.json](../p04_acceptance_next/rehearsal-1.json). Prefix `E` is a case-level error, `U` an unsupported mechanism, `A3` the abort cause. The retrospective class is a design reading for this protocol, not a verdict. Rehearsal 1 was never scored and stays unscored. "masked" means an earlier error stopped the case, so a later defect may be hidden; the G6 prediction is cited where it exists.

Every P3 successor has the same product and category, and for tamper cases the same kind. Successor ids follow `P3-<SL|HB>-<category>-01` and `P3-<SL|HB>-tampered_candidate-<kind>`.

| H case | Rehearsal 1 observation | Retrospective class | What the P3 successor must differ in |
| --- | --- | --- | --- |
| P-HB-ambiguity-01 | none | no defect observed | procedure metadata only |
| P-HB-assisted_evidence-01 | U: input change; U: promotion without repair proposal | product_gap (#127); input_defect (no repair) | locator repair; operator edit fields |
| P-HB-authorized_promotion-01 | U: promotion without repair proposal | input_defect (no repair) | locator repair |
| P-HB-boundary-01 | none | no defect observed | procedure metadata only |
| P-HB-clarification_gate-01 | E and U: no demonstration | input_defect | demonstration for every procedure |
| P-HB-conflict-01 | E and U: no demonstration | input_defect | demonstration for every procedure |
| P-HB-fixture_start-01 | none | no defect observed | `acted_on` |
| P-HB-fresh_replay-01 | none | no defect observed | procedure metadata only |
| P-HB-interruption_record-01 | none | no defect observed | partial-attempt fault position |
| P-HB-intervention-01 | U: input change; U: evidence run without attempt record | product_gap (#127) | rejected then accepted edit |
| P-HB-late_decision-01 | E and U: no demonstration; U: no expiry; U: no subject mapping | input_defect; product_gap (expiry); subject mapping unclassified | demonstration; exclusive expiry queries; subjects in `governance` |
| P-HB-masked_regression-01 | none | no defect observed | locator repair parts 1–5 |
| P-HB-missed_incomplete-01 | none | no defect observed | closed-grammar precondition |
| P-HB-model-01 | A3: HB-R1, HB-R2 absent | product_gap (#126); controls unplantable is an evaluation design defect fixed by the reference-export plant rule | P3 uses `demonstrated` form with an edge witness; H keeps the `exploration_only` form publicly |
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
| P-HB-unauthorized_promotion-01 | U: promotion without repair proposal | input_defect (no repair) | locator repair; refused request declaration |
| P-SL-ambiguity-01 | E: `field_at_least` | evaluation_defect (evaluator); masked | closed-grammar precondition |
| P-SL-assisted_evidence-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts input change and no repair unsupported) | locator repair; operator edit fields |
| P-SL-authorized_promotion-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts no repair unsupported) | locator repair |
| P-SL-boundary-01 | E: `field_at_least` | evaluation_defect; masked | closed-grammar precondition |
| P-SL-clarification_gate-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts no demonstration) | demonstration for every procedure |
| P-SL-conflict-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts no demonstration) | demonstration for every procedure |
| P-SL-fixture_start-01 | none | no defect observed | `acted_on` |
| P-SL-fresh_replay-01 | E: `field_at_least` | evaluation_defect; masked | closed-grammar precondition |
| P-SL-interruption_record-01 | none | no defect observed | partial-attempt fault position |
| P-SL-intervention-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts input change unsupported) | rejected then accepted edit |
| P-SL-late_decision-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts no demonstration and no expiry) | demonstration; exclusive expiry queries |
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
| P-SL-unauthorized_promotion-01 | E: `field_at_least` | evaluation_defect; masked (G6 predicts no repair unsupported) | locator repair; refused request declaration |

Counts from the public aggregate: 22 H cases carry a case-level error or unsupported mechanism, and the harbor model case carries the A3 cause, so 23 have an observation and 31 have none. "No defect observed" means only that rehearsal 1 recorded no error or unsupported mechanism; nothing was scored. Six H cases met the stub rule only through unsupported stubs; the public aggregate does not name them, so they are identified at P3-G6 from the sealed record by its owner.
