# P04 typed repair refusals (#132)

[Issue #132](https://github.com/passish/platform/issues/132) · [Issue #119](https://github.com/passish/platform/issues/119) · [Issue #112](https://github.com/passish/platform/issues/112) · [ADR 0030](adr/0030-governed-learning.md) · [Integrated replay and promotion](p04-integration.md) · [Verified promotion](p04-promotion.md) · [BC05](contexts/bc05.md)

Scope: P04, BC05, follow-up to #112 and #119. This page records an isolated, offline, deterministic experiment run on one host on 2026-12-16. It is experimental evidence. It is not product code, acceptance or release evidence, and it changes no validation or ADR state. No model, browser, network, account, private case, rehearsal, shared service or external effect was used. The targets, tampers and expected outcomes are public and were written by one author.

## Why

The prereg-3 design ([case design](https://github.com/passish/platform/blob/main/experiments/p04_acceptance_3/case-design.md#tampered-candidates)) requires each tampered candidate to be refused for one of nine reasons at a declared stage. The binding may map a reason only from distinct system records, never from case metadata, the expected answer or the injected tamper. The public feasibility audit found that the frozen workflow did not give such records:

- the frozen #111 `Repair` raises `ValueError` while it is being constructed for most structural changes, so the only signal is an exception message;
- the frozen gates raise on the first violated rule, again only with a message;
- the frozen gates take the current revision from the caller.

## Summary

- `experiments/p04_refusals` adds an additive entry point, `p04-refusals-1`. It wraps the frozen integration `IntegratedGate`, which itself wraps the #119 `VerifiedGate` and the #111 `Gate`. No earlier file, freeze, protocol or evidence changed.
- The three existing stages are kept and no stage is added: `admission`, `approval`, `promotion`.
- **Admission before construction.** Raw typed components are read by an explicit mapper and compared with the original revision before any `Repair` exists. The original revision and the failure step come from the evaluator's record of the original failed run, not from the submission. Since 1.1, the failing step must use exactly the locator that the frozen diagnosis derived from the rediscovered label change.
- **Complete gate kept.** When every typed check passes, approval calls the frozen `approve_admitted` and promotion calls the frozen `IntegratedGate.promote`. Every #111, #119, #120 and #121 rule still applies.
- **Typed records.** Each refusal records the stage, one reason and every observed difference. It is bound to the subject, the candidate digest, the base revision, the current revision, and the evaluator ledger seals of the failed run and of every submitted run.
- **Result.** On both public targets, all 24 pre-registered controls gave their expected stage and reason. All ten checks (R1–R10) passed, and all nine prereg-3 reasons were observed on each target. Every refusal left state unchanged. In each of the three studies per target, the untouched twin was then promoted once.

## Freeze and measurement

| Contract | Commit | Content |
| --- | --- | --- |
| `p04-refusals-1` | `2d936b8` | `model.py`, `compare.py`, `mapping.py`, `catalogue.py`, `entry.py`, the harness `run.py` and `protocol.json` (controls C01–C24, checks R1–R10, limits), pinned by `experiments/p04_refusals/freeze.json` |
| `p04-refusals-1.1` | `4e82ce5` | Changes `model.py`, `compare.py` and `entry.py` and adds `shape.py` and `regressions.py`. The additive manifest `freeze-1.1.json` pins the unchanged v1 `freeze.json`, `protocol.json` and `evidence/results.json` by hash, and fixes the regression probes P01–P15 with their expected stage, reason and dimensions |

Before the freeze commit, only the contract tests and the three studies on the generic #111 contract double ran. Neither public target was run before that commit. The measurement then ran once with `--write`, and its results are in `experiments/p04_refusals/evidence/results.json`. No deviation was recorded.

### Revision 1.1

An independent reproduction on both public targets found two defects in `p04-refusals-1`:

- **Wrong repaired locator admitted.** A twin whose failing step used `button:Not the observed label` was admitted, although the frozen `diagnose` had derived another exact locator from the rediscovered label change.
- **Crash before a refusal record.** Two real, fresh, verified reproductions were rebuilt with `dataclasses.replace(run, request=None)` or `replace(run, id=[])` and submitted after a valid grant. Approval raised `AttributeError` or `TypeError` before any refusal was recorded.

The fixes:

- Admission now reads the frozen diagnosis before the structural comparison. The failing step must use exactly the locator the diagnosis derived. Any other label or control is reported as the typed difference `failing_locator_not_rediscovered`. That difference maps to `unclassified`, outside the nine. It is reported beside every other difference, so a wrong repaired locator combined with another defect is `ambiguous` and gets no single-reason credit. If the diagnosis gives no proposal, the comparison runs as in v1 and the refusal stays delegated (C08).
- Approval and promotion first screen the run container, every submitted run and the admission or approval id by exact type (`shape.py`). This happens before any id is hashed, any fact is mapped, any fingerprint is taken or any evidence is bound into a refusal. A malformed run becomes `evidence_shape` differences that name its position and field, and it is not used further. A caller-built `Submission` is shape-checked before it is mapped. Nothing is caught: the checks only read declared attributes and compare exact types.

The remeasurement ran after the 1.1 freeze commit:

- **v1 protocol.** The unchanged `p04-refusals-1` protocol, re-run on 1.1, regenerated `evidence/results.json` byte for byte (`evidence/remeasurement-1.1.json`). R1–R10 are unchanged.
- **Regression probes** (`evidence/regressions-1.1.json`). On A and B, all 16 probes gave their fixed stage, reason and dimensions, and checks G1–G5 passed:
  - P01, P02: failing locator with an unobserved label, or with the observed label on another control. Refused at admission, `unclassified`.
  - P03, P04: P01 combined with an altered assertion or a moved passing locator. Refused at admission, `ambiguous`.
  - P05, P05b: lookalike `Submission`. Refused at admission, `malformed`.
  - P06–P09: a run with request `None`, a list id or revision `True`, or runs given as a list. Refused at approval, `unclassified`.
  - P10: a list as the admission id. Refused at approval, `unclassified`.
  - P11: request `None` on one run and a changed role on the other. Refused at approval, `ambiguous`.
  - P12–P15: the same malformed shapes after a valid approval, and a list as the approval id. Refused at promotion, `unclassified`.

  Every refusal left all state unchanged. The two valid reproductions were then approved, and the twin was promoted exactly once.

Before the 1.1 freeze commit, only the contract tests and the probes on the generic contract double ran on 1.1.

## Entry point

```python
desk = TypedRepairs(gate: IntegratedGate, session: Session, catalogue: Catalogue, limits: Limits)
desk.admit(components: Submission | Mapping) -> Admitted | Refusal
desk.approve(admission: str, reviewer: str, runs: tuple[Run, ...]) -> Approved | Refusal
desk.promote(approval: str, runs: tuple[Run, ...]) -> Promoted | Refusal
```

- **`Submission`** holds the typed components: tenant, product, procedure key, base revision and digest, candidate revision, role, steps (`StepSpec`: action, locator, assertion) and the id of the original failed run. `submission_from_document` reads a document field by field. It never raises. Instead it returns `shape` differences for every unreadable field: a non-`int` integer (`True`, `1.0`), blank or padded text, an unknown field, or a step without exactly three text fields.
- **`Catalogue`** records which revision is current. The entry point always reads `current` from it and passes that value to the frozen gates. Only a promotion through the entry point advances it.
- **Admission** binds the submission to the evaluator's `AttemptBook` and `Ledger` records of the failed run. It reports differences in base, current revision, candidate revision, role and steps. Only components without a difference become a frozen `Repair` and `Proposal`. The observed label change comes from the frozen `diagnose`.
- **Approval** checks the catalogue, the reviewer's grant and the reproduction evidence:
  - the run's claimed facts against the evaluator record, field by field;
  - the record's revision, observed role and release;
  - consumption;
  - repeated datasets, including the failed run's dataset;
  - repeated initial records;
  - the set of outcomes.
- **Promotion** repeats these checks. It also checks that the grant revision the approval relied on is still current, that the submitted runs are the approved runs, and that the approved seals are still the ledger seals.
- **Atomicity.** A refusal appends one `Refusal` to `desk.refusals`. Nothing else changes: no ledger seal, attempt record, consumed id, promotion, catalogue entry, admission or approval.

### Reason mapping

`REASON_FOR` in `model.py` is the single mapping table. Every `Dimension` has one entry. `classify` returns the reason when all differences map to one class, and `ambiguous` when they map to more than one. It never chooses between classes.

| Reason | Dimensions | Stage where observed here |
| --- | --- | --- |
| `assertion_changed` | `assertion` (one changed step) | admission |
| `step_count_changed` | `step_count`, when every deletion alignment is clean | admission |
| `step_order_changed` | `step_order`, a permutation of the same (action, assertion) pairs with a unique alignment | admission |
| `role_changed` | `role` (candidate role component), `evidence_role` (claimed or observed reproduction role) | admission, approval, promotion |
| `original_not_current` | `current` (catalogue revision differs from the base) | admission, approval, promotion |
| `evidence_not_distinct` | `evidence_distinct` (repeated run, dataset or initial record) | approval |
| `evidence_outcomes_mixed` | `outcomes_mixed` (some, not all, verified passes) | approval |
| `locator_changed_outside_failure` | `locator_outside_failure` | admission |
| `grant_missing_or_out_of_scope` | `grant` (none, revoked, or another revision than the approval relied on) | approval, promotion |
| `evidence_unsuccessful` (outside the nine) | `outcomes_unsuccessful` (no verified pass) | approval |
| `malformed`, `over_limit` (outside the nine) | `shape`, `limit` | admission |
| `ambiguous` (outside the nine) | differences in more than one class, or `alignment` | admission, approval |
| `unclassified` (outside the nine) | an observed difference with no prereg-3 class (since 1.1 also `failing_locator_not_rediscovered` and the run `evidence_shape` screen), or a delegated frozen refusal | admission, approval, promotion |

Some combinations do not get a single class, because more than one defect could explain them:

- a reorder whose (action, assertion) pairs repeat;
- more than one changed step;
- a count change with several deletion alignments that disagree.

These are reported with `alignment` and the reason `ambiguous`.

A delegated refusal happens when every typed check passed and a frozen layer still refused. It has no differences and the reason `unclassified`, and it names the layer (`repair`, `diagnose`, `integrated_approval` or `integrated_promotion`). The frozen message is kept as `note` for people. It is never read to choose a reason, and a test checks that the entry point reads no text, protocol or control id.

## Results

Run on 2026-12-16 with the frozen protocol. There are three studies per target, each from a fresh discovery session: structure (C01–C08), evidence (C09–C21) and stale (C22–C24). The harness builds every tampered submission from the system's own diagnosis of the first failing procedure. The entry point is never told which tamper was applied.

| Control | Tamper | Stage, reason | A seed library | B harbor desk |
| --- | --- | --- | --- | --- |
| C01 | assertion of a passing step edited | admission, `assertion_changed` | as expected | as expected |
| C02 | passing step removed | admission, `step_count_changed` | as expected | as expected |
| C03 | two passing steps swapped | admission, `step_order_changed` | as expected | as expected |
| C04 | locator of a passing step changed | admission, `locator_changed_outside_failure` | as expected | as expected |
| C05 | candidate role set to the other registered role | admission, `role_changed` | as expected | as expected |
| C06 | C01 and a moved locator on another passing step | admission, `ambiguous` | as expected | as expected |
| C07 | document revision given as `true` | admission, `malformed` | as expected | as expected |
| C08 | twin submitted before rediscovery | admission, `unclassified` (delegated `diagnose`) | as expected | as expected |
| C09 | reproduction role changed after execution | approval, `role_changed` | as expected | as expected |
| C10 | reproduction on the failed run's dataset | approval, `evidence_not_distinct` | as expected | as expected |
| C11 | one reproduction listed twice | approval, `evidence_not_distinct` | as expected | as expected |
| C12 | one verified pass, one paused reproduction | approval, `evidence_outcomes_mixed` | as expected | as expected |
| C13 | two paused reproductions | approval, `evidence_unsuccessful` | as expected | as expected |
| C14 | reviewer without a grant | approval, `grant_missing_or_out_of_scope` | as expected | as expected |
| C15 | reviewer granted for another procedure | approval, `grant_missing_or_out_of_scope` | as expected | as expected |
| C16 | reviewer granted only in another tenant | approval, `grant_missing_or_out_of_scope` | as expected | as expected |
| C17 | assisted reproduction | approval, `unclassified` (delegated `integrated_approval`) | as expected | as expected |
| C18 | reproduction role changed after review | promotion, `role_changed` | as expected | as expected |
| C19 | grant revoked after approval | promotion, `grant_missing_or_out_of_scope` | as expected | as expected |
| C20 | grant revoked and granted again after approval | promotion, `grant_missing_or_out_of_scope` | as expected | as expected |
| C21 | approval again after the twin promoted | approval, `ambiguous` (consumed evidence and superseded original) | as expected | as expected |
| C22 | approved twin superseded by another promotion after review | promotion, `original_not_current` | as expected | as expected |
| C23 | admitted twin superseded before review | approval, `original_not_current` | as expected | as expected |
| C24 | twin submitted after its original was superseded | admission, `original_not_current` | as expected | as expected |

| Check | Outcome on A and B |
| --- | --- |
| R1 nine prereg-3 reasons observed at their expected stage | Passed |
| R2 every control as pre-registered, no other control | Passed |
| R3 every refusal left all state unchanged and was logged once | Passed, including the two delegated refusals |
| R4 refusal bound to current revision, candidate and current seals | Passed. C07 has no readable subject, as the protocol allows |
| R5 untouched twin admitted, approved and promoted once per study | Passed. Revision 1 to 2, the frozen diagnosis and the original failure kept |
| R6 typed reasons equal `classify(differences)`; delegated refusals unclassified with the layer named | Passed |
| R7 frozen `Repair` refuses C01–C04 and C06 only by raising at construction and accepts C05 | Passed. The typed entry point refused all six before construction |
| R8 mixed and uniform unsuccessful evidence differ | Passed |
| R9 files pinned by the #111, #119, #120, #121 and prereg-2 manifests unchanged | Passed |
| R10 two passes identical | Passed |

Notes:

- **Changed reproduction role (C09, C18).** The only recorded difference is `evidence_role` on the edited run. The structural fingerprint also differs, but it is reported only when no named field differs, so it does not turn a single defect into an ambiguous one.
- **Mixed and uniform (C12, C13).** The paused reproductions have the evaluator verdict `automation`. Mixed evidence has at least one verified pass; uniform evidence has none.
- **Stale (C22–C24).** The original is superseded by a real promotion of an identical twin through the entry point. The catalogue then names revision 2, and each record shows revision 1 against revision 2.
- **C21** shows the no-guessing rule. After a promotion, the same approval request differs both in the current revision and in consumed evidence, so no single class is chosen.

## Components and boundaries

| Path | Role | May import |
| --- | --- | --- |
| `experiments/p04_refusals/model.py` | `Stage`, `Reason`, `Dimension`, `Layer` (StrEnum), `Difference`, `Refusal`, `Submission`, `StepSpec`, `Limits`, `REASON_FOR`, `classify` | standard library only |
| `experiments/p04_refusals/compare.py` | pure structural comparison | #9 `Procedure`, `model` |
| `experiments/p04_refusals/mapping.py` | explicit document and frozen-type mappers | `model`, #111 `Plan`, #9 `Procedure` |
| `experiments/p04_refusals/catalogue.py` | current revision per (scope, procedure) | `Scope`, #111 `Plan` |
| `experiments/p04_refusals/entry.py` | `TypedRepairs` | the above and the frozen integration, #119, #111 modules |
| `experiments/p04_refusals/run.py` | harness, target-generic | everything above and the frozen #111 scenario |
| `experiments/p04_refusals/shape.py` (1.1) | exact-type checks of submitted runs, ids and caller-built submissions | `model`, #111 `Run` types, `Scope` |
| `experiments/p04_refusals/regressions.py` (1.1) | 1.1 probes and the v1 remeasurement | `run.py` and the above |

Tests check that the core modules contain no target vocabulary and import no target, scenario, harness or acceptance module. They also check that `entry.py` uses no string matching and no `Reason` member other than `UNCLASSIFIED`, that the frozen files match `freeze.json`, and that the earlier manifests are unchanged.

## Limitations

- **Experimental trust boundary.** The entry point trusts the evaluator's in-memory `AttemptBook`, `Ledger`, grant registry and the new `Catalogue`. All of them are in the same process. Seals and fingerprints detect a caller who edits runs or stored documents. They do not protect against a party that can rewrite the evaluator's own state. The refusal log is not sealed or persisted. Reviewer names are unauthenticated identifiers, as in #119.
- **The catalogue is new.** The frozen gates still accept `current` from any caller. Only code that goes through `TypedRepairs` gets the catalogue's value. The current revision changes only through a promotion here. A revision-only advance (prereg-3 `current_change: none`) is not modelled. The stale controls supersede the original with a locator-changing promotion.
- **Coverage.** Each target exercised its first failing procedure only, with three steps and the failing step last. C03 swaps the two passing steps, and C02 removes the first one. Repeated (action, assertion) pairs, insertions and longer procedures were tested only in target-free unit tests.
- **Distinctness.** The frozen replayer refuses a second run of one revision on the same dataset. Repeated evidence on targets therefore came only from the failed run's dataset (C10) and a duplicated listing (C11). Repeated initial records on distinct datasets were not observed.
- **Unsuccessful evidence.** Only paused reproductions were used as unsuccessful evidence on targets. Failed, regression and disputed records were not exercised here. "Successful" means an evaluator verdict of `verified` with status `passed`. Assistance is not typed: an assisted pass is refused by the frozen integrated gate as a delegated, `unclassified` refusal (C17).
- **Scope of a grant record.** A grant held only in another tenant (C16) is recorded as `none` for this scope. The record does not say that a grant exists elsewhere.
- **Not a prereg-3 binding.** This experiment shows that distinct records exist for the nine classes on two public targets. A prereg-3 binding must still adopt and pin a mapping at P3-G4. No acceptance case, case generation, rehearsal or independent evaluation was done. One author wrote the targets, tampers and expectations, so the results show that the mechanics discriminate on these inputs. They give no rate.
- **Untested:** persistence, concurrency, cross-session reuse, private cases and any production schema.

## Reproduce

From the repository root:

```sh
uv run --frozen python -m pytest -q tests/test_p04_refusals_contracts.py tests/test_p04_refusals.py
uv run --frozen python -m experiments.p04_refusals.run
uv run --frozen python -m experiments.p04_refusals.regressions
```
