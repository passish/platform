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
- **Later revisions.** [Version 2](#version-2-planned-orders) adds sealed planned orders, and E1–E9 passed. [Version 3](#version-3-plan-snapshots) binds an exact typed plan snapshot after review found that version 2 accepted a plan rebuilt after binding, and S1–S7 passed. Each revision is additive, and earlier manifests, protocols and results are unchanged.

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
edit = Edit(
    scope,
    plan.procedure.key,
    plan.digest,
    plan.role,
    dataset,
    step,
    slot_name,
    expected_old_value,
    replacement,
    operator,
)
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

This is recorded and not scored. [Version 2](#version-2-planned-orders) closes this gap for its own entry point. It left a related plan-mutation gap, which [version 3](#version-3-plan-snapshots) closes. The version 1 observation and its test are kept unchanged. A frozen #111 `Request` can carry `overrides` directly. When such a request goes to the integration `Pipeline` without `EditedReplay`, the attempt is `autonomous` and the frozen `admit` accepts it ("admitted as autonomous" on both targets). Attribution and exclusion therefore hold only if every operator change goes through `EditedReplay`. A product would have to reject unattributed overrides at its boundary. The frozen layers were not changed to do this, because they are frozen. A contract test records the current behaviour.

## Version 2: planned orders

Integration found a conflict. A planned replay supplies its predeclared dataset parameters as `Request.overrides`. Version 1 refuses every request that already has overrides, so a planned number cannot be edited. Letting raw overrides through instead would lose operator attribution, because the frozen path admits them as autonomous. Version 2, `p04-operator-edit-2`, is an additive entry point. It changes no version 1 file, result or test, and that includes the historical raw-override test.

- **Sealed baseline.** `bind_order(plan, request, knowledge=, order_id=)` checks the typed baseline request before replay. The scope must match the procedure and the knowledge. The role must be the demonstrated role. The dataset and policy are typed. Every argument names a known slot once, as unpadded printable text. Every number is a plain decimal within the current approved bound. The result is an immutable `PlannedOrder` with a SHA-256 seal over the scope, procedure, revision, digest, role, dataset, policy and sorted arguments. `OrderBook.register` keeps it in an evaluator-owned book and accepts one order per revision and dataset.
- **Only the exact baseline is autonomous.** `PlannedReplay.execute(order, plan, app, request, *, read, edit=None, wrap=None)` refuses before dispatch in these cases:
  - the order is unregistered, altered or already executed;
  - the plan is another revision;
  - the request differs in any way from `order.request()`. This includes a changed, extra, missing or reordered argument, and another policy or dataset. All of these are unattributed differences.

  Without an edit, the baseline goes through the unchanged pipeline with no hook.
- **Edit from the baseline.** `validate_planned_edit` replaces one number or text slot. The expected value must be the planned value, or the replayer's default when the slot is not planned. Grants, current decisions and permitted values are checked with the version 1 rules. Row and choice values stay planned and cannot be edited. All other planned values are kept. The version 1 `edit_hook` checks the dispatch and records the operator's intervention, so a passed attempt is assisted. The `replace_input` record and the `EditLog` binding are produced as in version 1.
- **Audited admission.** `PlannedGate(integrated, orders)` provides `approve(...)` and `promote(...)`, which run `audited` before the frozen `approve_admitted` and `IntegratedGate.promote`. The original failure and every reproduction must have a `PlannedRecord` for exactly that run, by fingerprint. An unedited record must have exactly the order's baseline request. An edited record is refused with `assisted: operator replace_input`. A legacy attempt with no planned record is refused as unaudited, and that includes a raw override sent straight to the pipeline.

### Independent binding interface

```python
planned = PlannedReplay(pipeline, operators)  # or OrderBook().register(bind_order(...))
order = planned.bind(plan, Request(scope, plan.role, dataset, policy, arguments))
result = planned.execute(order, plan, app, order.request(), read=reader)  # baseline
result = planned.execute(order2, plan, app, order2.request(), read=reader,
                         edit=Edit(..., expected=planned_or_default, replacement=value))
gate = PlannedGate(integrated_gate, planned.book)
approval = gate.approve(reviewer, proposal, current, runs, ledger=, grants=, clarifications=)
gate.promote(proposal, current=current, runs=runs, approval=approval)
```

`PlannedOrder.document()`, `order_seal`, `same_request`, `PlannedRecord.document()` and `OrderBook.get(run_id)` let an independent party recompute and compare orders and records.

### Version 2 freeze and results

| Contract | Commit | Content |
| --- | --- | --- |
| `p04-operator-edit-2` | `fb42b63` | `planned.py`, `planned_replay.py`, the harness `planned_run.py`, `protocol-2.json` (E1–E9) and both version 2 test files, pinned by `freeze-2.json`. The manifest also pins the unchanged version 1 `freeze.json` and `evidence/results.json`. Before this commit, the version 2 contract tests had run only on the generic double. |

The measurement was run once after the freeze commit with `--write`. Its results are in `experiments/p04_operator_edit/evidence/results-2.json`. The frozen measurement test reproduced them. Mutation checks were run once by hand on the double and not recorded:

- with the audit removed from `PlannedGate`, both promotion tests failed;
- with the exact-baseline check removed, the refusal test failed.

| Check | A, seed library | B, harbor desk | Outcome |
| --- | --- | --- | --- |
| E1 planned baseline is autonomous, bindings equal the planned values | row and number planned | row, choice and number planned | Passed |
| E2 planned edit is assisted, other planned values kept | number: bound to demonstrated | same | Passed |
| E3 refusals before dispatch, 0 port calls | 19 | 20 (includes a choice edit) | Passed |
| E4 bind refusals | 8 | 8 | Passed, see note |
| E5 promotion | frozen admission alone admits a raw override; planned gate refuses it as unaudited and the edited run as assisted; then 1 promotion from planned baselines | same | Passed |
| E6 original failure | legacy refused as unaudited (frozen admission alone accepts); edited refused as assisted | same | Passed |
| E7 interrupted planned edit | recorded, assisted, refused | same | Passed |
| E8 version 1 pins and frozen layers unchanged | | | Passed |
| E9 two passes identical | | | Passed |

Notes:

- **E4 on B.** The "duplicate input" control used the values `1` and `2`. On B, `1` is below the approved minimum, so the bind was refused by the bound rule before the duplicate rule ran. The control still counts as a refusal, but it does not exercise the duplicate rule on B. The duplicate rule is exercised on A and in the generic contract tests. The frozen harness was not changed. A separate review probe repeated the same in-bounds value twice on each target. Both rejected the duplicate with unchanged state, then accepted the same argument once. This probe is outside E4.
- **Planned values on the targets.** Planned row and choice values come from an oracle: a separate #111 replayer on its own instance, which is never recorded. On the targets they therefore equal the default positions. The generic contract tests plan a non-default row and choice.
- **Pre-freeze target use.** None for version 2 beyond the version 1 deviation above.
- **Limitations kept from version 1:** no authentication, commitments rather than secrecy, the `approved` intervention kind, no text slot on the targets and no persistence or concurrency. One more applies: only callers that use `PlannedReplay` and `PlannedGate` get the protection. The frozen path remains open to raw overrides.

## Version 3: plan snapshots

**Observed gap in version 2.** A review reproduced an untracked change on both public targets using the version 2 harness bench:

1. Bind an order without overrides for the repaired candidate on `fresh-843301`.
2. Rebuild the plan after binding, replacing only the number slot's demonstrated value with the approved bound. The procedure and the request stay the same.

`PlannedReplay` accepted both as passed and autonomous, with no edit record: A sent 3 instead of 2, and B sent 2 instead of 3. The cause is the #111 procedure digest. It covers scope, key, revision and the steps' action, locator and assertion, but not the plan's slots, defaults, ordinals, constraints, pins, release or demonstration dataset. Version 2 checked plans against that digest only. The version 2 files, results and tests are unchanged. The gap is recorded below as the S1 negative control.

Version 3, `p04-operator-edit-3`, is an additive revision:

- **Strict plan snapshot.** `plan_snapshot(plan)` maps every typed plan field to canonical JSON. The fields are:
  - the procedure: scope, key, revision and steps;
  - role, release and demonstration dataset;
  - every slot's name, step, kind, field, demonstrated default and ordinal;
  - every constraint's subject, pin revision, bound and value.

  Before mapping, it checks each field's exact type, so `True` or `1.0` never stands in for an `int`, and plain text never stands in for a `SlotKind` or `Bound` member. A lookalike plan therefore cannot produce the same snapshot.
- **Bound before replay.** `SnapshotReplay.bind(plan, request)` takes the snapshot first, so a lookalike plan is refused before any order is registered. It then binds the order through the unchanged version 2 `PlannedReplay` and stores a `PlanBinding`: the order id, the snapshot and its SHA-256.
- **Refused before target contact.** `SnapshotReplay.execute` refuses each of these with no port call and no consumption:
  - an order not bound here;
  - a plan whose snapshot differs (the error names the differing top-level fields, never values);
  - a request that differs from the order baseline under `same_typed_request`, which compares field by field with exact types and uses neither `repr` nor mixed-type equality.

  The same order then still runs once with the bound plan.
- **Audited promotion.** `SnapshotGate(planned_gate, replay)` provides `approve` and `promote`, which run `verified_runs` before the version 2 `PlannedGate`. The original failure must have run through `SnapshotReplay` with a snapshot equal to `proposal.plan`, and every reproduction with a snapshot equal to `proposal.candidate`.

### Independent binding interface (version 3)

```python
replay = SnapshotReplay(PlannedReplay(pipeline, operators))
order = replay.bind(plan, Request(scope, plan.role, dataset, policy, arguments))
replay.check(order, plan, order.request())  # read-only pre-dispatch check
result = replay.execute(order, plan, app, order.request(), read=reader, edit=None)
gate = SnapshotGate(PlannedGate(integrated_gate, replay.planned.book), replay)
```

`plan_snapshot`, `snapshot_digest`, `snapshot_differences`, `same_typed_request`, `PlanBinding.document()` and `replay.run_binding(run_id)` let an independent party recompute the snapshot and compare it.

### Version 3 freeze and results

| Contract | Commit | Content |
| --- | --- | --- |
| `p04-operator-edit-3` | `7e8dcb5` | `snapshot.py`, `snapshot_replay.py`, the harness `snapshot_run.py`, `protocol-3.json` (S1–S7) and both version 3 test files, pinned by `freeze-3.json`. The manifest also pins the version 1 and 2 manifests, protocols and results. Before this commit, the version 3 contract tests had run only on the generic double. |

The measurement was run once after the freeze commit with `--write`. Its results are in `experiments/p04_operator_edit/evidence/results-3.json`. A compare run and the frozen measurement test reproduced them. Mutation checks were run once by hand on the double and not recorded:

- with the snapshot comparison removed, the mutation and field-naming tests failed;
- with the gate audit removed, both promotion tests failed.

| Check | A, seed library | B, harbor desk | Outcome |
| --- | --- | --- | --- |
| S1 version 2 probe (negative control) | passed, autonomous, sent the bound value, no edit record | same | Passed (gap reproduced) |
| S2 same probe through `SnapshotReplay` | refused, naming `['slots']`, with 0 port calls; the same order then ran once, autonomous, with the default | same | Passed |
| S3 mutation catalogue and request lookalikes | 23 refused; the order then ran once | 24 refused (includes the choice ordinal) | Passed |
| S4 edit through the snapshot path | assisted, `replace_input` | same | Passed |
| S5 promotion | the version 2 gate alone admitted the S1 run; `SnapshotGate` refused it as not run through a bound plan snapshot, and refused a variant-snapshot reproduction; then 1 promotion | same | Passed |
| S6 earlier manifests, protocols and results unchanged | | | Passed |
| S7 two passes identical | | | Passed |

Notes:

- **Same-process trust.** The snapshot is compared immediately before the version 2 entry point is called. Plans and their nested values are frozen dataclasses and tuples. Nothing here defends against code inside the trusted evaluator rebuilding state between the check and dispatch.
- **Protection is opt-in.** Only callers that use `SnapshotReplay` and `SnapshotGate` are protected. The version 1 and 2 entry points stay as recorded. The S1 run shows that the version 2 gate alone still admits a mutated-plan run.
- **Pre-freeze target use.** None for version 3. The review probe that found the gap was run by the reviewer, not by this harness before the freeze.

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
uv run --frozen python -m pytest -q tests/test_p04_operator_edit_planned_contracts.py tests/test_p04_operator_edit_planned.py
uv run --frozen python -m experiments.p04_operator_edit.planned_run
uv run --frozen python -m pytest -q tests/test_p04_operator_edit_snapshot_contracts.py tests/test_p04_operator_edit_snapshot.py
uv run --frozen python -m experiments.p04_operator_edit.snapshot_run
```
