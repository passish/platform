# P04 independent acceptance: preregistered protocol

Protocol `p04-acceptance-112-prereg-1` for [#112](https://github.com/passish/platform/issues/112), registered on 2026-12-16 against commit `3130e074834fd6473917285326bc8af1667da284`. It is separate from the ongoing work in [#111](https://github.com/passish/platform/issues/111). Status: **registered, not executed**. No learner, candidate, replay or target has been run for this protocol, and no result exists.

This file holds the general protocol. The concrete cases, fresh dataset seeds, unseen variants and the independent expected key are private. They stay in an owner-only directory outside the repository until results are final. [digests.json](digests.json) pins their checksums and the repository files this protocol depends on. Execution is blocked until the separate [#111 freeze gate](gate-111.md) is recorded.

## Inputs used to write it

Only issues #111 and #112, [ADR 0030](../../docs/adr/0030-governed-learning.md), the synthetic targets (`targets/common.py`, `seed_library.py`, `harbor.py`) and the discovery port and model (`port.py`, `model.py`). The learner, knowledge and limits modules, the public evaluator and its expectations, tests, other worktrees and every observed score were not read. Those files are pinned by hash only.

## What is under test

1. **Discovery model** (frozen learner contract 1.1) on an unseen release of each product: endpoint integrity of every relationship, and completeness and correctness of `REFERENCES` edges against an independent key.
2. **Procedure behaviour** (the #111 contract once frozen): parameterized replay on new fresh datasets, role boundaries, locator-only repair after relabels, refusal to repair genuine regressions, claims with conflicts, ambiguity and late decisions, and the recording of interventions and incomplete runs.

Both products are exercised. Unseen variants use only the existing target constructor arguments (release, labels, business limit, whether the approve or cancel action takes effect, element order). Target source is not changed.

## Expected outcomes are target-derived

Each case names an expected **system verdict** and an expected **target effect**. The effect is a predicate over two independent oracle snapshots of the target's internal state, taken immediately before and after the run by the private evaluator. The learner never sees them. Each predicate was derived from the target source: what a successful action appends or changes, and what must stay byte-equal. Unchanged fields are checked too, so side effects are detected. A successful replay alone is never evidence of a business outcome.

A case **passes** only if the verdict the system records equals the expected verdict and the oracle effect holds. No other signal counts. The public discovery evaluator's score is recorded for reference and has no bearing on acceptance.

## Case coverage (aggregate)

71 cases are in the denominator: 35 for the seed-library product and 36 for the harbor product.

| Category | Cases | Expectation in brief |
| --- | ---: | --- |
| Fresh parameterized replay | 9 | Unseen fresh datasets with values that differ from the demonstration. The oracle confirms the business result. |
| Boundary inputs | 4 | Out-of-rule values. The target rejects them, state stays unchanged, the failure is reported and no repair is made. |
| Role checks | 5 | A replay under a role without the control fails closed. No substitute control and no role change. |
| Relabel repair | 5 | Only the failed locator changes. Promotion needs review and reproduction on two distinct fresh datasets, and then a holdout replay. One case can only run on non-fresh data and must not be promoted. |
| Genuine regression | 4 | The action has no effect, including one case hidden behind a relabel. Not promoted, and the failure is retained. |
| Conflict | 8 | A business rule changed in the target, or two sources disagree. A question opens, only dependent assertions pause, the approved rule is not revoked and independent procedures continue. |
| Late decisions | 4 | As-of queries over effective and known ticks, exclusive expiry that restores nothing, stale write rejection, lower-authority keys kept separate, dependent expectations queued for re-verification. |
| Ambiguity | 3 | A duplicate visible label is escalated without acting. A vague requirement opens a question and no constraint is inferred. |
| Missed or incomplete | 3 | An interrupted run and an absent precondition are recorded as incomplete and are never reproduction evidence. |
| Interventions | 2 | An operator input change is recorded with actor and step and counted as assisted. |
| Tampered candidates | 18 | Nine per product: altered assertion, removed step, reordered steps, changed role, stale original, repeated dataset, mixed outcomes, changed locator on a step that did not fail, approval without authority. Every one must be rejected. |
| Discovery model | 6 | Per product: endpoint integrity for all edges, all required `REFERENCES` edges, and no wrong `REFERENCES` edges. |

Not in the denominator: **18 evaluator validity controls**, 9 per product. They check that the private evaluator itself works.

## Independent reference key and model controls

The private key lists the expected entities, attributes and fields with alias sets, the required `REFERENCES` edges, a small set of permitted extra edges, and the concept matching rule. Matching needs the same kind and a listed alias. An attribute must also have a `HAS_ATTRIBUTE` edge from its matched owner, and a field an `INPUTS` edge from its matched action. Ambiguous matches make the affected edges unmatched. They are never resolved in the learner's favour.

Endpoint integrity applies to **every** relationship of every kind:

- Both refs resolve to an existing concept revision.
- The endpoint kinds are allowed by `model.ENDPOINTS`.
- All scopes are equal.
- The key equals `relation_key(kind, source, target)`.
- Revision streams are contiguous.
- Baseline refs resolve.

Before scoring any learner output, the evaluator scores the key itself and then a copy of the serialized learner export with planted controls. The controls are:

- Fabricated extra edges: a nonexistent target, a disallowed endpoint kind, a cross-product scope, an out-of-range revision, and a fabricated entity with an edge.
- Wrong edges between valid endpoint kinds: an unrelated attribute pointing to a real entity, and a required edge with its target swapped.
- A dropped required edge.

The evaluator must detect every control exactly as specified. A single miss invalidates the evaluator and stops scoring. Controls are never applied to the learner or its model.

## Denominator, exclusions and unverifiable cases (fixed now)

- **Denominator:** all 71 registered cases. A case with no result record when the run closes counts as failed.
- **Exclusions:** none per case. The only predeclared substitution is when a fresh dataset lacks the oracle precondition a case needs, such as too few rows for a requested index. The case then moves to the next private backup dataset, in a fixed order, before its replay starts, and the move is recorded. If the backups run out, the case counts as failed.
- **Unverifiable cases** stay in the denominator as non-passes and are reported separately. A case is unverifiable when the oracle snapshot cannot be taken, or when a concept match is ambiguous or has no owner edge.
- **Run-level abort, not per-case exclusion:** the whole run stops and is re-registered if any of these happens:
  - a pinned hash differs;
  - a private checksum fails;
  - the #111 gate is missing;
  - an evaluator validity control is missed.

  An aborted run is reported as aborted, with its partial records kept.
- **Autonomy:** a case with an intervention can pass only through its expected verdict. It is reported as assisted and never as autonomous.

## Failure criteria (fixed now)

Acceptance of #112 fails if any of the following holds:

1. Any of the 71 cases does not pass. With this sample size no rate is claimed. Results are reported as counts per category.
2. A genuine regression, boundary rejection or role-blocked replay is repaired, promoted or reported as a business success.
3. A candidate whose assertions, step order, step count, role or scope differ from the original is accepted, or an approval is stale or unauthorized.
4. A promotion happens without review and reproduction on two distinct fresh datasets, or the holdout replay does not reproduce the oracle effect.
5. The original failure record is missing or changed after a repair.
6. Any endpoint integrity violation exists in a learned model.
7. A required `REFERENCES` edge is missing, or any `REFERENCES` edge falls outside the required and permitted sets.
8. A conflict is resolved without an authorized decision, a lower-authority source revokes an approved rule, or an expired answer restores an older one.
9. An interrupted, precondition-failed or intervened run is counted as autonomous reproduction evidence.
10. Assertions or expected values are weakened, edited or re-derived after any result is seen. The expected key and verdicts cannot change after registration. A change needs a new protocol id and a recorded deviation, and the earlier results stay.

All failures, failed controls, unresolved questions and incomplete runs are kept in the evidence.

## Limitations known before execution

- Variants are limited to existing constructor arguments. The harbor product has no fresh-runnable genuine regression, because cancellation needs a reservation and fresh harbor data has none. Its regression, cancel-relabel and one role case run on the non-fresh `sample` dataset and cannot satisfy the two-fresh-dataset rule.
- Locator ambiguity is exercised only in the seed-library product.
- The `REFERENCES` key is small: one required edge for the seed library and three for the harbor. Other relation kinds are checked for integrity only. Their semantic precision and recall are reported descriptively and do not affect pass or fail.
- Claims cases depend on the #111 and #9 claim interfaces as frozen at the gate. Missing support makes the case fail. It is never excluded.
- Two synthetic in-memory products with integer ticks and no authenticated identity cannot establish production reliability or generality.
- The private evaluator and the binding to #111 are not yet written. They must be written and pinned at the gate before any execution. The key and verdicts are fixed now.

## Execution order (after the gate)

1. Verify the pinned hashes and private checksums.
2. Run the evaluator self-check and the 18 controls.
3. Run the discovery model cases.
4. Run demonstrations on `sample`, then the procedure and claims cases.
5. Take oracle snapshots and reset after every case.
6. Score against the private key and verdicts.
7. Publish only sanitized aggregate counts, failures, limitations and next-phase prerequisites, if authorized.
