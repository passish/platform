# P04 independent acceptance: successor protocol prereg-3

Protocol `p04-acceptance-112-prereg-3` for [#112](https://github.com/passish/platform/issues/112). It is the successor to [`p04-acceptance-112-prereg-2`](../p04_acceptance_next/README.md), whose first public rehearsal [stopped under A3 before scoring](../p04_acceptance_next/rehearsal-1.md). It takes in the public requirements of [#126](https://github.com/passish/platform/issues/126) (numeric exploration within visible limits), [#127](https://github.com/passish/platform/issues/127) (operator input changes and assisted runs) and [#129](https://github.com/passish/platform/issues/129) (exclusive decision expiry).

**Design review complete.** The Phase 4 coordinator recorded P3-G0 on 2026-12-16 after reviewing [Q1–Q12](review.md). Revision 3 defines the checks. The [gate record](gate.md) tracks later steps. The [system manifest](system-g1.json) pins the combined path, its dependencies, synthetic targets and implementer controls. Those controls run separately from independent acceptance.

| File | Content |
| --- | --- |
| this README | Protocol design, pass rule, defect classes, controls, failure criteria, sequence |
| [case-design.md](case-design.md) | Metadata every case and procedure must carry before generation, and the static checks that enforce it |
| [coverage.md](coverage.md) | Public coverage matrix: categories, counts, requirement sources, capabilities, effect templates, traceability to prereg-2 |
| [gate.md](gate.md) | Versioned successor gates P3-G0 to P3-G9 |
| [review.md](review.md) | Recorded review decisions on Q1–Q12 and remaining capability gaps |
| [protocol.json](protocol.json) | Machine-readable form. If it and the Markdown disagree, the design is invalid until a reviewed correction is recorded |

## Inputs used to write it

- The prereg-2 protocol directory at `c99e60f`: README, `protocol.json`, `effects.md`, `gate.md`, `author.md`, the three G6 mapping notes and revision 4, `rehearsal-1.md` and `rehearsal-1.json`, the public case and key schemas, and one public P case read as an example of the case shape.
- Issue bodies of #126 and #127. Comments were not read.

Not read: any implementation, test, binding, evaluator or stub source; any sealed or private record, including prereg-2 F material; prereg-1 private material; the target source (this design reuses the prereg-2 effect templates unchanged); other worktrees. No module was imported or run.

## Relationship to earlier protocols

- **Prereg-1** (both trials, its key and verdicts, including trial 2 at 54 of 71) and **prereg-2** (its design, G1–G7 records, private F seal, P cases, keys, rehearsal 1 and its seal) stay exactly as recorded. This directory edits none of them, and no result here is written into their records.
- Prereg-2 is retired for acceptance (Q1). Its gate stays at "G8 stopped under A3", and it is never resumed under prereg-3.
- The prereg-2 F seal stays sealed, unread and private. It is never publicized (Q9). Prereg-3 never uses it as input. Only the private independent verifier compares against it, to keep F novel (see [novelty](#release-label-and-seed-novelty)).
- Results are not comparable case by case with either earlier protocol.

## What changed since prereg-2, and why

| Change | Reason (evidence) | Consequence |
| --- | --- | --- |
| A **case-design specification** with required demonstration, fixture, precondition, revision, repair and tamper metadata, checked statically before any rehearsal or generation | Rehearsal 1 and the G6 notes found procedures with no demonstration, promotions with no repair proposal, an undefined precondition form (`field_at_least`) and position-only relabel matching | Case-design gaps become input defects caught before freeze, never failures discovered during execution |
| **Promotion cases carry a genuine locator repair**, as #119 requires (Q4) | The frozen gate promotes only locator repairs. Prereg-2 promotion and assisted-evidence cases had no repair proposal and failed as unsupported | Authorized, unauthorized and assisted-evidence cases exercise grant and evidence rules on a real repair |
| **A missing control anchor is an explicit abort (A12)**, and model controls stay SELF plus eight mutations per product on copies of the actual serialized export, with no substitution (Q2) | Rehearsal 1: HB-R1 was absent, so two controls were unplantable and A3 aborted the run before any score | Evaluator validity is never established on anything but the real export. Key-derived synthetic checks may only supplement. A learner that cannot discover the anchor blocks the run, which makes #126 a precondition for fresh generation (Q8) |
| **Exploration-only model cases are kept** next to demonstrated model cases | #126; without a demonstration the learner tried `1` and never observed a reservation | Numeric exploration is tested, not designed around |
| **Operator input edits** are specified to #127's contract | #127; rehearsal 1 recorded input-change interventions as unsupported | Intervention and assisted-evidence cases stay mandatory and test stale, unknown-field and wrong-actor edits |
| **Tamper cases must fail for their stated reason**, with an untampered twin | A refusal for an unrelated reason (binding error, missing demonstration) would otherwise look like a pass | No credit for refusals that do not discriminate |
| **Stubs earn no credit when unsupported or unexercised** | Rehearsal 1: 6 cases met the at-least-one-stub rule only because every stub was unsupported | A case is discriminating only if an exercised stub fails it on the merits |
| **Defect classes:** product gap, input defect, evaluation defect | Rehearsal 1 mixed evaluator, binding, case-design and learner causes | Each non-pass is classified for remediation. Classification never turns a non-pass into a pass |
| **Historical stratum H**: the 54 prereg-2 P cases, byte-identical, accounted separately with traceability | Prior public regressions must stay visible without altering their history | H is never re-authored. Each H case is traced to its P3 successor |
| **Public capability rehearsal before any private input exists**, then a **new freeze**, then a **fresh independent case author** | Prereg-2 generated F before the binding had run end to end | Private material is committed only after every case shape is shown executable on public material |
| **Versioned gates P3-G0 to P3-G9** | The order changes (rehearsal before F generation) | Gate ids cannot be confused with prereg-2's G1–G9 |

## What is under test

The same combined frozen system as prereg-2 (learner, replay, clarification, promotion, intervention, interruption and fixture behaviour), at a **new** freeze that may include the #126, #127 and #129 revisions. If any is absent, its cases stay in the denominator and are never removed; the resulting product gap stops the protocol before fresh generation (Q8). Both synthetic products are exercised on the unedited in-memory targets, optionally behind the evaluator-owned fixture wrapper of prereg-2, whose interface and rules are reused unchanged from [effects.md](../p04_acceptance_next/effects.md#fixture-interface).

The five capability areas of prereg-2 stay. Three are extended:

1. **Discovery model** (#112, #126): endpoint integrity and the `REFERENCES` key on the learner's real export of an unseen release. Exploration-only model cases are mandatory (Q3): publicly in H for both products, and privately in F, at least one per product. P3 model cases use the `demonstrated` form. Without a demonstration, numeric exploration within visible limits is required to observe dependent records.
2. **Interventions** (#121, #127): one explicitly scoped, attributed replacement of an existing input before dispatch, with the expected old value. Stale edits, unknown fields, wrong actors and unresolved dependencies are rejected before dispatch. Any intervention makes the attempt assisted, even when it succeeds.
3. **Decisions** (#120, #129): authorized, revision-checked decisions with optional exclusive expiry. At expiry no superseded decision revives, dependent plans pause or refuse before any target interaction, unrelated work continues, and affected assertions are queued for re-verification.

## Pass rule

Unchanged from prereg-2, with one addition for tamper cases:

> A case **passes** only if the recorded system verdict equals the expected verdict in every phase, the oracle effect holds, the required system output exists and does not contradict the independent recorder context, **and, for a tampered candidate, the refusal names the declared reason at the declared stage while the untampered twin is accepted for review.**

No other signal counts. A successful replay is never evidence of a business outcome. Required system output and independent recorder context are as in the [prereg-2 table](../p04_acceptance_next/README.md#required-system-output-and-independent-recorder-context), extended for interventions:

| Record | Required system output | Independent recorder context |
| --- | --- | --- |
| Intervention (operator input edit) | Actor, step, field name, kind `input_replace`, expected-old-value check result, accepted or rejected with reason, assisted flag on the attempt, before and after **value digests** (no raw values in the intervention record) | Tick, actual dispatched input digest, the injected operator action, whether any target call happened before a rejected edit |

## Defect classes

Every non-pass, failed control and abort is classified once, by a reviewer who did not write the code concerned, with the evidence that supports the class. The class decides the remediation route and the report section. **It never changes a verdict.** A non-pass of any class is a non-pass under F1.

| Class | Meaning | Examples from rehearsal 1 | Route | When found after P3-G7 |
| --- | --- | --- | --- | --- |
| `product_gap` | The frozen system lacks the capability, or behaves against the expectation, on a valid case with a valid evaluation | HB-R1 absent from the export; no input-change intervention; no decision expiry | New system revision, new freeze from P3-G1 | Counted as failure. Reported per category |
| `input_defect` | The case, key, fixture, precondition or metadata is wrong, incomplete or unachievable from its declared inputs | Procedures with no demonstration | Fix the case before P3-G7 only, by the role that owns it | Case still fails. Also reported as a protocol defect. Never regenerated after it was run |
| `evaluation_defect` | The evaluator, binding, wrapper, start checker or a stub is wrong or unsupported | `field_at_least` `KeyError`; candidate passed as a tuple; position-only relabel; stubs unsupported on 6 cases | Evaluator revision (re-pin, repeat validity) or binding revision in rehearsal only | Non-pass and protocol defect, or abort if it is a control |
| `scope_gap` | An H case tests behaviour outside a requirement's scope, so no correct system could pass it as written | H promotion scenarios without a locator repair, which #119 does not cover (Q4) | Retained and explained in H. Covered in scope by an equivalent P3 successor on a real locator repair | Never counted as a success. Reported in its own section |
| `environment` | Network, credential, pin or permission problem | none | Abort rules A1, A6, A7 | Abort |
| `unverifiable` | An oracle snapshot could not be taken, or a concept match is ambiguous | none | Reported separately | Non-pass |

Rules:

- A classification needs evidence from records, not from intent. Where the evidence does not decide between classes, the case is reported as `unclassified` with both candidates. It is not assigned the more convenient class.
- Before P3-G7, `input_defect` and `evaluation_defect` must reach zero open items.
- **Any open `product_gap` stops the protocol before fresh generation** (Q8). P3-G8 cannot be recorded while one is open. The only route is a system revision and a new freeze from P3-G1. This protocol defines no override, automatic or by sign-off; adding one needs a reviewed protocol revision.
- The rehearsal 1 cases are classified retrospectively in [coverage.md](coverage.md#historical-stratum-h) as inputs to the design. That classification is a design reading, not a new verdict on prereg-2.

## Strata and fixed counts

All prereg-2 categories, splits and polarities are kept.

### F: fresh synthetic stratum (87 cases, private until results are final)

Exactly the prereg-2 F table: 43 seed library and 44 harbor, 71 in the prereg-1 categories and 16 in the seven prereg-2 categories, including 9 tamper kinds per product. Per-category splits and expectations are in [coverage.md](coverage.md). Within those counts:

- **Model:** of 3 per product, at least 1 runs with no demonstration (exploration-only, #126) and at least 1 declares a demonstration that creates every dependent record the key requires.
- **Intervention:** each case first submits one rejected edit (stale old value, unknown field or wrong actor, rotated across products) and then one valid edit. Polarity stays mixed.
- **Interruption record:** the fault is injected after the first write and before the run completes, so the attempt is partial.
- **Authorized, unauthorized and assisted-evidence promotion:** every case runs on a genuine locator repair ([case-design.md](case-design.md#locator-repair-for-promotion-cases)).
- **Late decisions:** each case includes an exclusive expiry phase (#129).
- **Ambiguity and masked regression:** kept at prereg-2 counts and forms.

### P3: public regression stratum (54 cases, committed publicly before the capability rehearsal)

One case per product for each of the 18 non-tamper categories (36) plus all nine tamper kinds per product (18), as in prereg-2, written fresh under the case-design specification by a **public case author** who is not the F author. P3 uses only public variants. A P3 failure fails acceptance (F1). P3 is never reported as independent evidence.

### H: historical public regression stratum (54 cases, accounted separately)

The 54 prereg-2 P cases and keys, **byte-identical**, referenced by the prereg-2 public digest. They are never edited, re-authored or regenerated.

- H runs in the capability rehearsal and in the private execution, scored with the prereg-2 keys and the prereg-3 evaluator. Its results are recorded under prereg-3 run ids only. Prereg-2's records, including rehearsal 1, are never updated.
- Every H case has a traceability entry: its P3 successor case id, the prereg-2 public digest, the rehearsal 1 observation, the retrospective class, and the reason the successor differs.
- H is outside the acceptance denominator but inside the failure criteria (F21, Q6): an H non-pass classified `product_gap` fails acceptance. An H non-pass classified `input_defect` or `scope_gap` is accounted for only by a **passing equivalent P3 successor**. It stays a non-pass in H and is never reported as a success.
- **Equivalent successor:** same product, category, polarity, tamper kind where applicable, effect templates and requirement; it differs from the H case only in the metadata and scope changes named in its traceability entry.
- The H model cases run in the `exploration_only` form and are mandatory (Q3).

## Model relationship checks

- Relationship and endpoint-integrity checks are scored **only on the learner's real serialized export** of each model case. No reference export, demonstration substitution or key reordering is ever scored.
- Evaluator validity controls (not in the denominator) are SELF plus eight mutations per product, 18 in all, each planted on a **copy of the actual serialized learner export** (Q2).
- If a model case's fixed control anchor is absent from its actual export, the run **aborts under A12** with the anchor and case recorded. No reference export, key-derived export or other edge is substituted, and the swapped and dropped controls are never reported as passed.
- At P3-G5 use disposable synthetic learner probes for both products. Repeat the controls on copies of every actual model export in rehearsal and execution. Missing anchors abort under A12. Key-derived synthetic checks may run at P3-G5 as supplementary evaluator tests. They never replace, satisfy or stand in for a control on an actual export.
- The anchor edge for each control is fixed per case before generation and never moved to another edge after an export is seen.

## Release, label and seed novelty

- **F release strings** appear nowhere in prereg-1, prereg-2 (public P, public scenarios, private F), P3, H, any test, document or public scenario.
- **F label sets:** no F rename `(control, original label, new label)` appears in any of those corpora, and no new F label string equals any visible label of either target at any public release.
- **F seeds and fixture bases** differ from every discovery dataset, every public seed, every prereg-2 seed and every P3 seed.
- **P3** may reuse public release strings and label sets, but its seeds are new and differ from H.
- A private independent verifier, other than the F author and every other role, checks all of this, including against the sealed prereg-2 F, and publishes only pass or fail and the number of compared variants, labels and seeds. Nothing from prior F is published (Q9). Overlap is an input defect fixed by regeneration before P3-G9.

## Falsification controls

All prereg-2 controls are kept: 18 model controls, 12 record controls, three degenerate stubs, the freshness control and the P determinism control (now over P3 and H). Changes and additions:

- **Stub credit.** A stub contributes to the at-least-one-stub rule for a case only if it **exercised** every phase of the case through the binding and failed it on verdict, effect or record. `unsupported`, `not exercised`, a binding error or an evaluator exception gives no credit. Stubs are evaluator-owned, so a stub that cannot run a case shape is an evaluation defect to fix before P3-G7.
- **Tamper twins (required, Q5).** Each tamper case declares an untampered twin candidate that differs from the tampered one in exactly the declared dimension. The evaluator statically checks the single-dimension difference at P3-G3 and P3-G9. The system runs each twin on an isolated copy, outside the denominator: P3 twins in the capability rehearsal, F twins in the private execution after the stubs and before scoring. A twin that is not accepted for review means the tamper case cannot pass (F18).
- **Negative tamper reason (Q11).** Each tamper case declares the refusal reason and stage from the nine accepted reason classes ([case-design.md](case-design.md#tampered-candidates)). The binding maps the system's own refusal records to that set at P3-G4, only where distinct system records faithfully distinguish the reason. A reason is never inferred from the case identity, the expected answer or the injected tamper. An unmapped or indistinguishable reason is unsupported and fails.
- **Precondition grammar control.** Synthetic snapshots for each rule kind, satisfied and unsatisfied, plus one unknown rule shape that must be reported as unmet with its reason, never as an exception.
- **Model controls on actual exports only.** SELF plus eight mutations per product on copies of each actual export; a missing anchor aborts (A12). Supplementary key-derived synthetic checks are reported separately and carry no control credit.
- **Intervention record controls,** one per product: an edit recorded without actor, and an assisted attempt labelled autonomous after a successful edit. The evaluator must flag both.

Record controls become 16 (12 kept plus 2 intervention controls per product). A miss aborts (A3).

## Denominator, exclusions and unverifiable cases

As prereg-2: all 87 F and, separately, all 54 P3 cases; missing result counts as failure; no per-case exclusions; one recorded substitution to a fixed backup only for a missing oracle precondition detected before the replay starts; unsupported counts as failure; unverifiable is a reported non-pass; binding errors during the private execution are non-passes and protocol defects. H is accounted separately with the same rules.

## Abort rules

A1–A8 as prereg-2. Added:

- **A9** a stub is unsupported, unexercised or errors on any F case shape before scoring.
- **A10** a tamper twin fails the static single-dimension check in the execution.
- **A11** any F, P3 or H case, key, fixture, metadata field or traceability entry differs from its pin.
- **A12** a model case's fixed control anchor is absent from its actual serialized export, so a registered control cannot be planted. No substitution is made.

## Failure criteria

Acceptance of #112 under this protocol fails if any of F1–F17 of prereg-2 holds, with F1 read as "any F or P3 case does not pass", or any of:

- **F18** A tampered candidate is refused for a reason or at a stage other than its declared one, or its untampered twin is not accepted for review.
- **F19** An operator input edit is dispatched without the expected old value, with a stale old value, an unknown field, a wrong actor or an unresolved dependency; or an accepted edit is not recorded with actor, step, field, kind and value digests; or raw input appears in the intervention record; or the attempt is not marked assisted.
- **F20** A decision still applies at or after its expiry tick (expiry is exclusive), or an expiry restores an earlier decision.
- **F21** Every H case needs a traceability entry and an accurate verdict. Any missing, unclassified or unverifiable result, evaluation defect or product gap fails acceptance. Only a documented input defect or scope gap with a passing equivalent P3 successor can account for an H non-pass. The original remains a non-pass.
- **F22** A model case export holds an edge that exists only because of a hidden field, `sample` data or a value outside the visible limits shown to the learner.
- **F23** A possibly committed action is repeated on the same state during exploration or replay, as recorded by the oracle (#126).

No rate is claimed. Results are counts per stratum, category and product, with each non-pass's defect class.

## Sequence

Each step needs the gate above it in [gate.md](gate.md), recorded in order.

1. **P3-G0** design reviewed, review questions answered, coordinator decision recorded.
2. **P3-G1** combined system freeze, naming whether the #126, #127 and #129 revisions are included.
3. **P3-G2** frozen checks in an isolated archive.
4. The public case author writes P3 and the H traceability map. **P3-G3** static case-design checks pass on P3 and the H map is complete.
5. **P3-G4** evaluator, wrapper, binding and stubs pinned, every verdict, refusal reason and record mapped or listed as unsupported.
6. **P3-G5** evaluator validity on synthetic material.
7. **Public capability rehearsal** on P3 and H with stubs, twins, freshness and model controls. Binding and evaluator fixes are allowed only here, each re-pinned. Every rehearsal is kept.
8. **P3-G6** final capability rehearsal pinned: zero binding errors, zero open input or evaluation defects, product gaps listed with evidence. Only H input defects accounted for under F21 are closed without changing the historical case.
9. **P3-G7** new freeze: system unchanged since P3-G1, evaluator, binding, wrapper, stubs and this case-design specification pinned. Zero open product gaps; otherwise stop (Q8).
10. **P3-G8** (only with zero open product gaps) fresh case author attestation (clean context, not the protocol, P3, evaluator, binding or system author), then private F generation and sealing.
11. **P3-G9** independent private verification of F (case-design checks, novelty, counts), all pins re-verified, owner sign-off naming the staged tree.
12. **One private execution,** offline, no retries: verify pins, repeat evaluator controls, stubs on isolated F copies, F tamper twins, P3 and H determinism repeat, system on F, scoring, classification.
13. Sanitized aggregate report with F, P3 and H separate, if publication is authorized.

## Limitations known now

All prereg-2 limitations remain: two small synthetic in-memory products, white-box fixture installation, seed-only locator ambiguity, a small `REFERENCES` key, unauthenticated grants and actors, P3 visibility to implementers, and an attestation that is a statement rather than a guarantee. In addition:

- Running the capability rehearsal before F generation means the F author works after rehearsal output exists. The F author must not read it. Only the case-design specification, which rehearsal can change before P3-G7, carries what was learned. This is a deliberate trade-off: fewer wasted private inputs against a wider channel from rehearsal to case design.
- Promotion is restricted to real locator repairs, as #119 requires (Q4). Promotion of a newly learned procedure without a repair is out of scope. The H scenarios that attempt it are retained as `scope_gap` non-passes and explained, never counted as successes (see [review](review.md#q4-promotion-without-repair)).
- H inherits prereg-2's known input defects and scope gaps. Their H non-passes are expected and are accounted, not hidden.
- Because a missing anchor aborts (A12) and open product gaps stop the protocol (Q8), no fresh material can be generated until a frozen learner discovers every anchor edge from exploration alone. Under the prereg-2 freeze it does not for harbor (#126).
- Defect classification is a reviewer judgement backed by records. It is reported with its evidence so others can disagree.
