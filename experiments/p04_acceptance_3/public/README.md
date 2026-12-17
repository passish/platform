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

The self-test plants one defect per check on an in-memory copy: a schema violation, a missing case, a demonstration after use, an unknown quantifier, `acted_on` at position 1, V1 differing beyond its rename, a twin differing in two dimensions, a rejected edit that allows dispatch, a missing `t-1` query, a missing witness, a foreign anchor, an out-of-rule effect, a misdeclared stub and a missing traceability entry. It also removes the repair from a scope-gap successor. Each mutation must fail for the planted reason.

## What the cases contain

- **Every procedure** carries `scope`, a revision with a canonical-JSON `content_digest` over role, scope, steps, assertions and parameters, `depends_on`, `parameter_sources` (demonstrated value, visible option or visible text, never a hidden field) and a demonstration run earlier in case order, on the declared variant, by the procedure's role.
- **Every run** carries `purpose`, a closed-grammar `precondition`, a primary and two backups (dataset or fixture), and a tick. It also carries `distinct_from` for evidence and `expected_dispatch` after pauses and faults.
- **Fixtures** use the prereg-2 interface plus `acted_on` and `declared_for`. Acted-on loans and reservations sit at position 2, or position 3 in `fixture_start`.
- **Promotion-type cases** carry all of locator-repair parts 1–7, with relabel, authorized, unauthorized and assisted evidence. Masked regression carries parts 1–5. Tamper cases carry parts 1–5 as their basis.
- **Tamper cases** declare a tampered submission and a `twin_only` submission. The two differ in exactly the kind's dimension: assertions, steps, role, original revision, evidence or grant. Each case declares a closed reason and stage. The twin stays outside the scored phases. Its expectation is in `twin_expectation`.
- **Interventions** submit one rejected edit and then one accepted edit on the same attempt. The rejection is `unresolved_dependency` for seed library (covering Q10 in P3) and `stale` for harbor. Assisted evidence edits one reproduction and submits it as evidence. The case declares no further autonomous reproduction, and the final verdict is `evidence_refused`.
- **Late decisions** record a decision effective at tick 30 and recorded at tick 40, with `expires_at: 200`. They include as-of queries at 29, 30, 199 and 200, the last expected `unset`, a stale write, a lower-authority observation, a dependent run that pauses with zero dispatch, a re-verification event and unrelated work that continues.
- **Model cases** use the `demonstrated` form, with one witness per required edge and fixed anchors `SL-E1` and `HB-E1`.
- **Keys** give every phase a `scored_as` value (`setup` or `test`) and a per-stub expected outcome. Stub credit counts only on `test` phases.

Seeds are new and taken from reserved ranges: datasets `fresh-31xxxx` (seed library) and `fresh-32xxxx` (harbor), fixtures `fresh-41xxxx` and `fresh-42xxxx`. Every base is unique across P3, except the one deliberate repeat in the `repeated_dataset` tamper. Release strings reuse public ones or add minor versions, as the design allows for P3.

## Vocabulary added beyond prereg-2, for P3-G4 mapping

All of these are author choices. Each one must be mapped to an observable record at P3-G4 or listed as unsupported:

- Verdict `edit_rejected`, with `rejection_reason` on the key phase.
- Key phase fields `kind`, `ref`, `scored_as`, `refusal`, `failed_step` and `expected_value`. Stub expectations are recorded per phase.
- Case sections `candidates`, `repair`, `submissions` (`request`, `expected_valid`, `twin_only`, `refusal_basis`) and `edits` (including `depends_on` and `expected_dispatch`). Also `governance.operators`, `governance.events` and `governance.queries`.
- Decisions carry `effective_tick`, `recorded_tick`, `expires_at`, `supersedes`, `revision`, `expected_revision` and `review`.
- Case sections `boundary`, `role_check`, `missed`, `interruption` and `assisted`.
- Key `clarification_form` is a map from subject to form, because one case reviews one subject of each form.
- Precondition `where` values may be `$argument` and compare by string form. `field_at_least` resolves digit strings to integers.
- The repair proposal is a `repair` phase with `candidate_accepted_for_review` and output kind `promotion`. No separate repair output kind exists in the predecessor vocabulary.

Output kinds used: `run`, `promotion`, `clarification`, `intervention`, `interruption`, `original_failure` and `model`. Check 11 confirms these are in the closed set. It cannot confirm that each kind is mapped at P3-G4.

## Ambiguities and static gaps

Each of these is reported for review. None was resolved by guessing silently.

1. **No visible nights limit in harbor.** The harbor screens render no minimum or maximum for nights, so nights values come from the demonstration. The harbor boundary case uses a vessel name absent from the visible Vessel options instead. If the system refuses that before dispatch, its verdict is not `replay_rejected_by_target`. P3-G4 must decide which verdict is correct.
2. **Form of `missed_incomplete`.** The design leaves the shape of "absent precondition" open. Here the acted-on record is already in its final state (loan `approved`, or reservation `cancelled`), so the replay's control is absent. The case expects `incomplete_recorded`, not `replay_failed_locator`, with the precondition rule describing the actual state, so no backup substitution applies. Another reading is possible.
3. **Equal-authority conflict after an approved rule.** `P3-SL-conflict-01` expects `question_opened` and the dependent paused, as coverage.md states. review.md notes that #129 may only queue re-verification, with no question, for a same-authority conflict after an approved rule. That expectation needs a coordinator decision before P3-G4.
4. **Stub model.** Stubs are evaluator-owned and not yet defined. The declared outcomes assume three behaviours. `refuse_all` fails phases whose verdict is in the accept class. `accept_all` fails phases whose verdict is in the refuse class. `blind_reporter` emits no records and no writes. `model_consistent` fails for every stub. Check 12 recomputes against this model only. The real stubs must be reconciled at P3-G4.
5. **Tamper stages.** The design fixes reasons but not a stage per kind. Here content and revision tampers are refused at `admission`, evidence tampers at `promotion` and `approval_without_authority` at `approval`.
6. **Twins for promotion requests.** For the evidence and authority tampers the twin is a promotion request. Its expectation is `candidate_accepted_for_review`, as the protocol words it. P3-G4 must define what that means for a promotion-stage twin.
7. **#119 coverage gaps.** Promotion cases deliberately use seed add (`P3-SL-unauthorized_promotion-01`), harbor register (`P3-HB-unauthorized_promotion-01`) and harbor cancel. The review lists these as untested #119 expectations.
8. **Derived fresh data.** Arguments on fresh datasets come from a restatement of the target generator, which relies on CPython `random.Random` determinism for `choice` and `randint`. A wrong restatement would surface at rehearsal as an unmet precondition. It was not checked by running a target.
9. **H equivalence.** H content was not read. Equivalence with each successor is asserted and checked only on product, category, polarity, tamper kind and requirement. Equality of effect templates and procedures with H, and seed novelty against H, are unverified. Each traceability entry says so in `unverified`.
10. **Grammar scope.** Preconditions cannot express row position. The validator checks separately that `Loan n` and `Reservation n` arguments name the `acted_on` record.

## Not done here

- No F material was authored or read.
- No rehearsal, no scoring and no run of product code.
- The design, gate, prior records and navigation were not edited.

The P3-G3 record, the decision on items 1–6 and P3-G4 belong to their owners.
