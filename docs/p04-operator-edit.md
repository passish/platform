# P04 operator input edits before dispatch (#127)

[Issue #127](https://github.com/passish/platform/issues/127) · [Issue #112](https://github.com/passish/platform/issues/112) · [Issue #121](https://github.com/passish/platform/issues/121) · [ADR 0030](adr/0030-governed-learning.md) · [Resilient replay](p04-resilient-replay.md) · [Verified promotion](p04-promotion.md) · [Integration](p04-integration.md) · [BC05](contexts/bc05.md)

Scope: P04, BC05. This follows up public rehearsal 1, which exposed an unsupported mechanism for operator input changes. An approved or performed step alone does not capture an edited value. This page records an offline, deterministic experiment run on one host on 2026-12-16. It is experimental evidence. It is not product code, release evidence or an independent acceptance result. No model, browser, network, account, private case, acceptance case, key, shared resource or external effect was used, and the evaluator was not changed. The targets, controls and expectations are public, and one author wrote them.

## Summary

- `experiments/p04_operator_edit` is a separate, versioned experiment, `p04-operator-edit-1`. It wraps the unchanged #111, #119, #120, #121 and integration layers. The frozen code, manifests and evidence of those layers are unchanged.
- **Typed, scoped edit.** An `Edit` replaces one existing number or text input of one exact procedure revision for one attempt. It names the scope, procedure key and digest, role, dataset, step and slot, together with the expected old value, the replacement and the actor. The kind is the `StrEnum` member `EditKind.REPLACE_INPUT`.
- **Checked before dispatch.** `validate` refuses the edit in any of these cases:
  - the actor is blank, padded, the automation identity, or has no active operator grant for the exact scope, procedure and role;
  - the scope, procedure, revision, role or dataset is wrong;
  - the request already has overrides (current limit: one replacement per attempt);
  - the step or input is unknown, or the input belongs to another step;
  - the input depends on the visible page (row and choice inputs) or on a decision whose pinned revision is no longer current;
  - the expected value is stale;
  - the replacement is not permitted.

  A refusal raises before #120, the evaluator, the replayer or the target is touched. No state changes and no port call is made.
- **Plan and assertions preserved.** A validated edit changes only the request overrides. The plan, its digest and its assertions stay the same.
- **Attributed and assisted.** The edit is dispatched through the unchanged integration `Pipeline` with a #121 hook scoped to the edited step. The hook checks that the pending input carries exactly the validated replacement for the expected digest. If it does not, the hook pauses the attempt. If it does, the operator's approval is recorded as an intervention, so a passed attempt is `assisted`.
- **Intervention record without raw input.** `EditRecord` holds the actor, step, slot, kind and grant revision, plus salted SHA-256 commitments to the before and after values. It never holds the raw values. The append-only `EditLog` binds each record to its attempt, run and outcome, and states whether the edited step was dispatched. The log is separate from the #119 ledger and the attempt book.
- **Evaluator record unchanged.** Evidence for an edited run is attested from the evaluator's own observations, as for any other run, and contains no edit field.
- **Excluded from promotion.** The frozen integrated `approve_admitted` and `IntegratedGate.promote` refuse an edited reproduction as `completion assisted`. They also refuse an edited original failure as `assisted`. In both cases nothing is consumed or changed, and genuine runs then promote once.
- **Result.** All 8 preset checks (V1–V8) passed on both public targets in the single recorded measurement.

## Freeze and deviations

| Contract | Commit | Content |
| --- | --- | --- |
| `p04-operator-edit-1` | `c096715` | `edit.py`, `session.py`, `__init__.py`, the harness `run.py`, `protocol.json` (V1–V8) and both test files, pinned by `experiments/p04_operator_edit/freeze.json`. Before this commit, the contract tests had run only on the generic #111 port double. |

After the freeze commit, the measurement was run once with `--write`. Its results are in `experiments/p04_operator_edit/evidence/results.json`. A compare run and the frozen measurement test then reproduced the evidence byte for byte.

Deviation: before the freeze, two scratch scripts ran on both targets through the frozen #111, #120 and #121 code. They read the plans' slot kinds and constraints, and the step at which the original plan fails on the relabel release (step 2 on both targets). No edit code ran on a target, nothing was recorded, and the scripts were deleted. The harness design depends on these facts: the edited input is the number slot, and an edited original failure reaches the hook.

Mutation checks were run once, by hand, on the double and not recorded:

- With the hook allowing as the automation, so that no intervention is recorded, six contract tests failed.
- With the stale-value check removed, two contract tests failed.

## Components and boundaries

| Path | Role | May import |
| --- | --- | --- |
| `experiments/p04_operator_edit/edit.py` | `EditKind`, `Operators` and `OperatorGrant`, `Edit`, `EditRecord`, `Validated`, `validate`, `current_value`, `commitment`, `assertions_digest`, `canonical_operator` | #111 `Plan`, `Slot`, `Request`, `constraint`; #121 `is_automation`; `Scope`; `Knowledge` |
| `experiments/p04_operator_edit/session.py` | `EditedReplay`, `EditLog`, `EditBinding`, `EditedExecution`, `edit_hook`, `dispatched` | the above, integration `Pipeline`, #121 `Hook` and attempt types |
| `experiments/p04_operator_edit/run.py` | Harness on the two public targets, reusing the frozen #111 `Study` | everything above and the frozen scenarios |

A test checks that the core modules contain no target vocabulary and import no target, scenario or harness module. Tests also check that the latest manifests of #111 (1.1), #119 (1.1), #120 (1.1) and #121 (1), and the integration files pinned by the combined acceptance manifest, still match.

## Independent interface

An independent evaluator can use these names without changing them:

```python
operators = Operators()
operators.grant(scope, procedure_key, role, operator)  # exact scope, procedure, role
edits = EditedReplay(pipeline, operators)  # pipeline: the unchanged integration Pipeline
edit = Edit(scope, plan.procedure.key, plan.digest, plan.role, dataset,
            step, slot_name, expected_old_value, replacement, operator)
result = edits.execute(plan, app, Request(scope, plan.role, dataset), edit, read=reader)
# ValueError: refused before dispatch, nothing changed
# Held: #120 did not proceed; the edit is not applied or logged
# EditedExecution(executed, binding): executed is the integration Executed
```

- `current_value(plan, slot, request)` returns the value the #111 replayer dispatches for a number or text slot that has no override. It mirrors `Replayer._default` and `Replayer._number`, and a contract test compares it with real run bindings under both policies. The operator's `expected` value must equal it.
- `EditLog.bindings()`, `EditLog.for_run(run_id)` and `EditBinding.document()` give the intervention records. `EditRecord.document()` maps a record to JSON field by field. It contains `before` and `after` commitments, not values.
- Approval and promotion stay on the integration path: `approve_admitted` and `IntegratedGate`. No new gate exists, and none is needed for the edit to be excluded.

## Results

Run on 2026-12-16 with the frozen protocol. Each target ran one main study and one edited-original study, each starting from a fresh discovery session. The datasets are listed in `protocol.json`.

| Check | A, seed library | B, harbor desk | Outcome |
| --- | --- | --- | --- |
| V1 valid edit, assisted, attributed, plan unchanged | `s2.packets` to the approved max | `s2.nights` to the approved min | Passed |
| V2 refusals before dispatch, 0 port calls, state unchanged | 25 refused | 26 refused (includes a choice input) | Passed |
| V3 integrated path refuses the edited reproduction | #119 alone accepted; both entry points refused `completion assisted`; then 1 promotion | same | Passed |
| V4 edited original failure | #119 alone accepted; refused as `assisted` | same | Passed |
| V5 interrupted attempts | after the edited dispatch: interrupted, unconfirmed, intervention kept; before the edited step: no intervention, edit marked not dispatched; all refused | same | Passed |
| V6 evaluator independence | evidence fields equal to an unedited run; verdict `verified`; no edit field | same | Passed |
| V7 frozen contracts unchanged | | | Passed |
| V8 two passes identical | | | Passed |

Notes:

- **V1.** The journal actor of the edited step is the operator. The run binding and the dispatched input both equal the replacement. The edit record's `before` and `after` commitments differ, and neither raw value appears in it.
- **V3.** Both entry points refused, then two genuine reproductions promoted the candidate to revision 2. The original failure was kept, and only the genuine run ids were consumed. The edited run was never consumed.
- **V4.** The original plan fails on the relabel release at the edited step's locator. The #121 hook is consulted before that dispatch, so the operator's approval is recorded even though the target rejects the locator.
- **V5.** The #119 verdicts were `disputed` (applied, response lost) and `automation` (not delivered). The frozen `admit` lists every unmet rule.

## Observation: raw overrides bypass attribution

This is recorded and not scored. A frozen #111 `Request` can carry `overrides` directly. When such a request goes to the integration `Pipeline` without `EditedReplay`, the attempt is `autonomous` and the frozen `admit` accepts it ("admitted as autonomous" on both targets). Attribution and exclusion therefore hold only if every operator change goes through `EditedReplay`. A product would have to reject unattributed overrides at its boundary. The frozen layers were not changed to do this, because they are frozen. A contract test records the current behaviour.

## Limitations

- **No authentication.** Operator and reviewer names are caller-supplied identifiers checked against in-memory grants. Nothing here claims production authorization or identity.
- **Commitments, not secrecy.** The commitments are salted with the edit id and slot name. A small number can be recovered by trying candidate values. They keep raw input out of the intervention record, but they do not protect it from someone who holds the record.
- **Intervention kind.** The frozen #121 `InterventionKind` has no edit member, so the attempt records the edit as `approved` by the operator, with the edit id in the reason. The typed kind `replace_input` is in the `EditRecord`.
- **An edit that is never dispatched leaves no #121 intervention.** If an attempt stops before the edited step, only the `EditLog` shows the edit (`dispatched: false`). Such an attempt cannot pass. For an original failure, the edit leaves no intervention only if the replay failed before reaching the edited step. On both public targets it reaches that step.
- **Scope of permitted values.** Only number and text slots can be edited. Numbers must be plain non-negative decimals within the current approved bound. Neither public target has a text slot, so the text rule is exercised only through the shared code path, not on a target.
- **One edit per attempt.** Multiple edits, and edits of locators, assertions or plan structure, are out of scope.
- **Untested:** a #120 hold after a validated edit, persistence, concurrency, cross-session reuse, private cases and fresh independent acceptance.
- **Message format.** The frozen `admit` trims trailing brackets from the actor list, so refusals read `completion assisted ['operator-a'`. This is cosmetic and was left unchanged.

## Acceptance pending

This experiment needs its own new freeze in the combined acceptance manifest and an independent acceptance run before it counts as anything other than public, single-author evidence.

## Reproduce

From the repository root:

```sh
uv run --frozen python -m pytest -q tests/test_p04_operator_edit_contracts.py tests/test_p04_operator_edit.py
uv run --frozen python -m experiments.p04_operator_edit.run
```
