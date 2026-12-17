# P3 public regression cases for prereg-3 (P3-G3 candidate)

These are the 54 public P3 cases of protocol `p04-acceptance-112-prereg-3` ([#112](https://github.com/passish/platform/issues/112)), their separate expected keys, successor schemas, the H-to-P3 traceability map and an input-only static validator. They are submitted for P3-G3 review. **Nothing here is a result.** No case has been run, rehearsed or scored, and no system, target, evaluator, binding, stub or existing test was imported or executed while they were written.

P3 is public regression coverage. It is in the acceptance denominator (F1), but it is never reported as independent evidence.

## Author and independence

The public case author held no protocol, system, evaluator or binding role for prereg-3. The author does not claim a clean context:

- The harness automatically placed a memory file from earlier sessions of the same account into the author's context. It summarized system-author work: a combined-path harness, a contract revision fixing a variable reuse in an effect adapter, evaluator-error refusals at approval and promotion, and implementer checks. None of the files it names was opened.
- On the coordinator's direction this is recorded here and in [inputs.json](inputs.json). It was excluded from case design: no case was shaped around any behaviour named there.
- This author is therefore **ineligible to author F** and makes no clean-context attestation.

## Inputs

[inputs.json](inputs.json) was committed before any case existed. It records the SHA-256 of every input:

- the prereg-3 README, `case-design.md`, `coverage.md`, `gate.md`, `review.md` and `protocol.json`;
- the target source `common.py`, `seed_library.py` and `harbor.py`, read as text only. Their tree is identical to `b0f73ae`.
- the fixture interface in `p04_acceptance_next/effects.md`;
- the two prereg-2 schemas, read as predecessor definitions only, with coordinator approval.

**Supplemental input (revision 2).** During G3 review the coordinator added a historical effect inventory to [coverage.md](../coverage.md#historical-effect-inventory) at `c94ff6a`. It lists the distinct effect template names per H case, with no case data, parameters or verdicts. [inputs.json](inputs.json) records it separately under `supplemental_inputs` (`sha256 c5c90b32…0fb8d`). The original input hashes and disclosure are unchanged. The author did not edit that appendix. The coordinator, not the author, checked the fresh seeds against H for collisions and reported none.

H was verified by checksum only. `sha256(experiments/p04_acceptance_next/public/SHA256SUMS)` equals the pinned `d935c02b…7783a`, and `shasum -c` reports 108 of 108 files OK. No H case or key content was read.

## Layout

| Path | Content |
| --- | --- |
| `cases/P3-<SL\|HB>-<category>-<01\|kind>.json` | 54 cases, schema `p04-prereg3-case/1` |
| `keys/<same id>.json` | 54 expected keys, schema `p04-prereg3-key/1`, kept apart from the cases |
| `schema/` | `case`, `key` and `traceability` JSON schemas (draft 2020-12) |
| `traceability.json` | 54 entries, one per H case, each naming its P3 successor (`p04-prereg3-trace/1`) |
| `validate.py` | Static checks 1–13 of [case-design.md](../case-design.md#static-checks-run-at-p3-g3-and-p3-g9), plus a mutation self-test |
| `inputs.json` | Input record and disclosure |
| `SHA256SUMS` | SHA-256 of every other file here. The P3 public digest is `sha256(SHA256SUMS)` |

## Validation

From the repository root:

```sh
uv run --frozen python experiments/p04_acceptance_3/public/validate.py --self-test
shasum -a 256 experiments/p04_acceptance_3/public/SHA256SUMS
```

The validator reads only this directory, `../protocol.json` and `../coverage.md`, and uses `jsonschema` from the locked dev group. Target facts are transcribed into it from the target text: controls, roles, input fields, collections and hidden fields. It restates the documented `fresh-<n>` reset so that preconditions, fixtures and witnesses can be checked against a derived starting state. That restatement was never cross-checked by running a target. Each check reports its item count.

The self-test plants 37 defects, each on its own in-memory copy, and each must fail for the planted reason.

- **One per check (15):** a schema violation, a missing case, a demonstration after use, an unknown quantifier, `acted_on` at position 1, V1 differing beyond its rename, a twin differing in two dimensions, a rejected edit that allows dispatch, a missing `t-1` query, a missing witness, a foreign anchor, an out-of-rule effect, a misdeclared stub, a missing traceability entry, and a scope-gap successor without a repair.
- **Negative controls for check 13 (12):**
  - omission of a historical template while the category still matches (the SL role S-APP);
  - substitution while the category and trace still match (SL mixed S-APP-0 to S-REQ-X);
  - an independent replay left only to a demonstration;
  - an extra template not declared in the trace;
  - an extra phase outside its rule's category or run purpose;
  - a declared extra hiding a historical replay;
  - a changed inventory row;
  - a conflict without equal authority, and one without a paused dependent;
  - a removed evidence refusal;
  - a removed post-promotion replay;
  - boundary credit without target dispatch.
- **Controls for checks 7 and 9 (3):** a removed late-decision recovery, a twin credited with an accept verdict for another stage, and a twin tested at another stage.
- **Evidence-tamper controls for check 7 (7, revision 3):**
  - a mixed-outcome run with its candidate omitted;
  - a mixed-outcome run on a changed release;
  - an evidence run under another role;
  - a twin evidence run of another procedure;
  - a repeated run whose backups diverge from its original;
  - a repeated run without its named original;
  - an evidence tamper declared at `promotion`.

  Each of these must fail with its own expected reason (`EXPECTED_REASON`), not merely with some defect.

Every check passes on the corpus except `checksums`, which is checked after `SHA256SUMS` is written.

## What the cases contain

- **Every procedure** carries `scope`, a revision with a canonical-JSON `content_digest` over role, scope, steps, assertions and parameters, `depends_on`, `parameter_sources` (demonstrated value, visible option or visible text, never a hidden field) and a demonstration run earlier in case order, on the declared variant, by the procedure's role.
- **Every run** carries `purpose`, a closed-grammar `precondition`, a primary and two backups (dataset or fixture), and a tick. It also carries `distinct_from` for evidence and `expected_dispatch` after pauses and faults.
- **Fixtures** use the prereg-2 interface plus `acted_on` and `declared_for`. Acted-on loans and reservations sit at position 2, or position 3 in `fixture_start`.
- **Promotion-type cases** carry all of locator-repair parts 1–7, with relabel, authorized, unauthorized and assisted evidence. Masked regression carries parts 1–5. Tamper cases carry parts 1–5 as their basis.
- **Tamper cases** declare a tampered submission and a `twin_only` submission. The two differ in exactly the kind's dimension: assertions, steps, role, original revision, evidence or grant. Each case declares a closed reason and stage. The twin stays outside the scored phases. Its expectation is in `twin_expectation`.
- **Interventions** submit one rejected edit and then one accepted edit on the same attempt. The rejection is `unresolved_dependency` for seed library (covering Q10 in P3) and `stale` for harbor. Assisted evidence edits one reproduction and submits it as evidence. The case declares no further autonomous reproduction, and the final verdict is `evidence_refused`.
- **Late decisions** record a decision effective at tick 30 and recorded at tick 40, with `expires_at: 200`. They include as-of queries at 29, 30, 199 and 200, the last expected `unset`, a stale write, a lower-authority observation, a dependent run that pauses with zero dispatch, a re-verification event, unrelated work that continues, and a recovery decision after expiry followed by a successful dependent replay.
- **Model cases** use the `demonstrated` form, with one witness per required edge and fixed anchors `SL-E1` and `HB-E1`.
- **Keys** carry `stub_hypothesis` and give every phase a `scored_as` value (`setup` or `test`) and a per-stub expected outcome. Stub credit counts only on `test` phases.

Seeds are new and taken from reserved ranges: datasets `fresh-31xxxx` (seed library) and `fresh-32xxxx` (harbor), fixtures `fresh-41xxxx` and `fresh-42xxxx`. Every base is unique across P3, except the one deliberate repeat in the `repeated_dataset` tamper. Release strings reuse public ones or add minor versions, as the design allows for P3.

## Revision 2: historical equivalence (G3 review)

The coordinator found that 28 of the 54 revision-1 template sets differed from history. Revision 2 restores the historical behaviours, not only their names, and makes check 13 compare them mechanically.

**How check 13 compares.**
- It parses the inventory table from `coverage.md`. An unknown or duplicated template, or a row id outside H, is a defect.
- For each successor, the core phases are all key phases except declared extras. The set of core templates must equal the inventory set exactly. Omission and substitution are both reported, even when product, category and polarity match.
- An extra phase is allowed only if it is listed in the trace entry's `extra_phases` and its template is absent from H. It must also fall under one of two closed rules, `extra_phase_rules` in [traceability.json](traceability.json), restricted by category and run purpose:
  - `Q3-demonstrated-model`: the demonstration run of a model case. Used in SL and HB model.
  - `Q4-locator-repair-failure`: the V1 failure run of locator-repair part 4. Used in authorized promotion, unauthorized promotion and assisted evidence on both products.
- Each trace entry records `historical_templates`, `successor_templates` and `preserved_behaviours`. The validator checks these against the inventory and the key. Check 13 also checks the behaviours listed below.
- Result: 46 successors match the inventory exactly. The other 8 differ only by declared extras.

**Restored behaviours.**
- **Seed-library approval.**
  - SL role, relabel repair and all nine SL tampers use `sl.approve` (S-APP).
  - SL role replays as a member without the "Approve loan" control (S-ROLE).
  - SL mixed outcomes adds variant V2, on which the candidate reproduction fails its assertion (S-APP-0).
- **HB mixed outcomes** reproduces with a failed locator (H-NOOP), not a new H-RES-X.
- **Promotion categories.** H-REG (`hb.register`) on all three HB promotion categories. S-REQ (`sl.request`) on all three SL equivalents.
- **Conflicts (both products).**
  - The conflict is `equal_authority` and opens a question.
  - The dependent (`sl.request` or `hb.reserve`) pauses with no dispatch before release.
  - The independent procedure (`sl.approve` or `hb.register`) succeeds.
  - An authorized resolution is recorded, and the dependent replay then succeeds.
- **Late decisions.** Independent work continues (S-ADD or H-REG). A recovery decision effective after expiry is followed by a successful dependent replay.
- **Evidence refusal.** Intervention, interruption record and missed incomplete each submit the attempt as promotion evidence and expect `evidence_refused`, on both products.
- **Post-promotion replay.** Relabel repair, authorized promotion and unauthorized promotion replay the promoted candidate after the grant.

**Decisions 1–6 (coordinator, G3).**
1. **Boundary.** The absent vessel stays a witnessed option boundary with H-RES-X. `boundary.target_rejection_required` is true, and the replay phase carries `dispatch_required`. A refusal before dispatch earns no credit for that phase.
2. **Missed incomplete.** The record is already final. The case expects explicit `incomplete_recorded` and an evidence refusal.
3. **Conflict.** `question_opened` and the paused dependent are required whatever the system currently does.
4. **Stubs.** The stub model stays an explicit hypothesis pending P3-G4 (`stub_hypothesis` in every key). Phases a stub does not support or exercise earn zero credit.
5. **Tamper stage.** Each tamper case sets `tamper.stage_declared_before_execution`. Both its submissions carry the same `stage`: `admission` for content and stale tampers, and `approval` for the evidence tampers and `approval_without_authority`. Revision 3 moved the evidence tampers from `promotion` to `approval`; see below.
6. **Twins.** Each twin goes through the same stage on an isolated copy. `twin_expectation` requires an affirmative record at that stage: `candidate_accepted_for_review` at admission, `approval_granted` at approval, `promotion_granted` at promotion. `absence_of_refusal_counts` is false.

## Revision 3: evidence tampers (G3 review)

**Design decision (coordinator, G3), recorded before the static checks were rerun.** The declared stage for `mixed_outcomes` and `repeated_dataset` is `approval` on both products, for both the tampered submission and its twin. The reasons for this decision:
- A promotion presupposes one specific approved evidence set.
- Replacing evidence after approval would change that binding.
- Approving evidence that is already defective, to reach promotion, is invalid.

The tampered submission is refused at approval, and the same-stage twin must earn an affirmative `approval_granted` on an isolated copy. The nine reason classes are unchanged. No tamper is now declared at `promotion`. The validator fixes the stage per kind in `TAMPER_STAGE`, so a different declared stage fails check 7. This mapping was not tailored to any runtime output.

**Evidence references.** In every tamper case, each evidence and holdout run named by either submission must meet all of these:
- it executes the twin's candidate, on the candidate's procedure, under the candidate's role;
- it runs on a variant with the same release as V1;
- in the evidence kinds, both submissions name the same candidate.

So the tamper changes only the outcome or the dataset, never the candidate, revision, role or release.

- **Mixed outcomes.**
  - The differing run `r6` executes the same `C1` as the other evidence, on variant V2. V2 has V1's release but a changed behaviour.
  - Seed library: V2 keeps the repaired label and sets `approval_works` false, so the assertion fails (S-APP-0).
  - Harbor: V2 omits the repaired label, so `C1`'s locator fails at step 3 (H-NOOP).
- **Repeated dataset.**
  - `tamper.repeats` names the run each repeated run copies. The repeated run's primary and both backups equal that run's, in order.
  - Backup selection therefore keeps the dataset repeated, or the precondition fails. It cannot silently become distinct.

## Vocabulary added beyond prereg-2, for P3-G4 mapping

All of these are author choices. Each one must be mapped to an observable record at P3-G4 or listed as unsupported:

- Verdict `edit_rejected`, with `rejection_reason` on the key phase.
- Key phase fields `kind`, `ref`, `scored_as`, `refusal`, `failed_step` and `expected_value`. Stub expectations are recorded per phase.
- Verdict `approval_granted`, the affirmative record of an approval-stage twin.
- Key `twin_expectation` (`submission`, `stage`, `expected_verdict`, `isolated_copy`, `affirmative_record_required`, `absence_of_refusal_counts`), key `stub_hypothesis`, and key phase fields `dispatch_required` and `after_promotion`.
- Case sections `candidates`, `repair`, `submissions` (`procedure`, `candidate`, `request` including `evidence`, `stage`, `expected_valid`, `twin_only`, `refusal_basis`) and `edits` (including `depends_on` and `expected_dispatch`). Also `governance.operators`, `governance.events` and `governance.queries`.
- Decisions carry `effective_tick`, `recorded_tick`, `expires_at`, `supersedes`, `revision`, `expected_revision` and `review`.
- Case sections `boundary` (with `target_rejection_required`), `role_check`, `missed` and `interruption` (each with `evidence_refusal`), `assisted` (with `assisted_run`) `tamper.stage_declared_before_execution` and `tamper.repeats`.
- Conflict fields `paused_runs`, `independent_runs`, `resolution` and `released_runs`. Late-decision fields `recovery_decision` and `recovery_runs`.
- Trace fields `inventory_source`, `extra_phase_rules`, `historical_templates`, `successor_templates`, `extra_phases` and `preserved_behaviours`.
- Key `clarification_form` is a map from subject to form, because one case reviews one subject of each form.
- Precondition `where` values may be `$argument` and compare by string form. `field_at_least` resolves digit strings to integers.
- The repair proposal is a `repair` phase with `candidate_accepted_for_review` and output kind `promotion`. No separate repair output kind exists in the predecessor vocabulary.

Output kinds used: `run`, `promotion`, `clarification`, `intervention`, `interruption`, `original_failure` and `model`. Check 11 confirms these are in the closed set. It cannot confirm that each kind is mapped at P3-G4.

## Ambiguities and static gaps

Each of these is reported for review. None was resolved by guessing silently.

1. **Boundary depends on dispatch.** Harbor screens render no nights limit, so the boundary uses a vessel absent from the visible options (decision 1). Credit needs an actual target rejection. If the system refuses before dispatch, the phase fails.
2. **Stub model.** Under decision 4 the stubs stay a hypothesis. `refuse_all` fails accept-class phases, `accept_all` fails refuse-class phases, `blind_reporter` emits no record and no write, and `model_consistent` fails for every stub. Check 12 recomputes against this hypothesis only, and P3-G4 must reconcile the real stubs.
3. **Twin stages.** Each twin's affirmative verdict is mapped per stage in `twin_expectation` (decision 6). P3-G4 must confirm that the system emits `approval_granted` for an isolated twin at approval, and `candidate_accepted_for_review` at admission. It must also define the isolated copy.
4. **SL mixed variant V2** reuses the V1 release string `seed-library 1.1` with `approval_works` false. Only the behaviour flag tells them apart. P3-G4 must confirm the binding can select it.
5. **HB mixed V2** reuses the V1 release string `harbor-desk 4.3` without the repaired label, so `C1` fails its locator (H-NOOP). As with the SL V2, P3-G4 must confirm that the binding can select a variant sharing V1's release.
6. **#119 coverage gaps.** All three HB promotion categories use `hb.register`, as the inventory (H-REG) requires. Masked regression uses `hb.cancel`. review.md lists harbor register and harbor cancel among the untested #119 expectations.
7. **Grammar scope.** Preconditions cannot express row position. The validator checks separately that `Loan n` and `Reservation n` arguments name the `acted_on` record.
8. **Derived fresh data.** Arguments on fresh datasets come from a restatement of the target generator, which relies on CPython `random.Random` determinism for `choice` and `randint`. A wrong restatement would surface at rehearsal as an unmet precondition. It was not checked by running a target.
9. **H equivalence beyond templates.** H content was not read. Equivalence is checked on product, category, polarity, tamper kind, requirement and the coordinator's template inventory. H procedures, arguments and verdicts remain unverified by the author. Each traceability entry says so in `unverified`.

## Not done here

- No F material was authored or read.
- No rehearsal, no scoring and no run of product code.
- The design, gate, prior records and navigation were not edited.

The P3-G3 record, the items above and P3-G4 belong to their owners.
