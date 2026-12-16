# P04 bounded numeric discovery (#126)

[Issue #126](https://github.com/passish/platform/issues/126) · [Discovery #110](p04-discovery.md) · [Issue #112](https://github.com/passish/platform/issues/112) · [ADR 0030](adr/0030-governed-learning.md) · [BC03](contexts/bc03.md)

Scope: P04, BC03, follow-up to #110 and #112. This page records an isolated, offline, deterministic experiment run on one host on 2026-12-16. It is experimental evidence. It is not product code, acceptance or release evidence, and it changes no validation or ADR state. No model, browser, network, account, shared service or external effect was used.

## Why

The first prereg-2 rehearsal stopped before scoring. Without a demonstration, the frozen learner `p04-discovery-learner-1.1` always submits `1` to a number field. On the harbor target the enforced minimum stay is two nights, so on fresh data every reservation was rejected. No reservation detail screen or entity was observed, and the relationship checks that need reservations could not be applied.

## Summary

- `NumericSession` is a subclass of the frozen `Session`. It changes one thing: in breadth-first exploration, a button on a screen with number fields that no demonstration filled goes through a bounded, deterministic search, instead of being submitted once with `1`.
- The protocol, limits and implementation were frozen in local commit `1524b26` before any public target was measured. The contract tests at that commit use only a generic port double. A hash manifest pins the frozen files: `experiments/p04_numeric_discovery/freeze.json`, contract `p04-numeric-discovery-1`.
- On fresh harbor data with no demonstrations, the search found an accepted stay length on the second trial. Reservations, their detail screen, their four attributes and both reference edges (berth and vessel) were then discovered. The frozen control on the same input found none of them.
- The search caused no repeated write: at most one accepted submission per form on each reset copy, counted outside the learner from visible effects.
- Where `1` is accepted, the export is identical to the frozen learner's. This holds for the seed library and for both public demonstration scenarios.
- The frozen learner, targets, expectations, earlier experiments and keys are unchanged.

## Public API

| Name | Module | Contract |
| --- | --- | --- |
| `NumericSession(scope, limits=None, search=None)` | `experiments/p04_numeric_discovery/session.py` | A drop-in `Session`. `explore`, `verify`, `drafts`, `maturity`, `model`, `knowledge`, `failures`, `label_changes` and `coverage` are inherited unchanged. |
| `NumericSession.searches` | same | One `Search` per searched button, role and dataset: screen, locator, searched fields, candidate values, ordered `Trial`s and outcome. |
| `NumericSession.export()` | same | The frozen export plus one key, `numeric`: contract, search limits and every search with its trials. |
| `SearchLimits(max_values=16, max_attempts=24)` | `experiments/p04_numeric_discovery/search.py` | Per-search bounds. The discovery `Limits` and the action budget are unchanged and shared. |
| `candidates`, `assignments`, `classify`, `visible_integers`, `stop` | same | Pure functions for candidate order, combination, reading a result and the stop rule. |
| `Datasets(app, datasets)` | `experiments/p04_numeric_discovery/datasets.py` | A port adapter that exposes only the named datasets, for example `fresh-1`, and refuses a reset with any other dataset. |

The integration can construct `NumericSession` wherever it constructs `Session`. Code that reads only frozen `Session` members sees the same types.

## Frozen protocol

The machine-readable protocol is `experiments/p04_numeric_discovery/protocol.json`. It is pinned by the manifest.

- **Searched fields:** number fields on the submitted screen with no demonstrated value. Demonstrated values, choice fields and text fields keep the frozen learner's values.
- **Candidate order per field:** `1`, then the ladder `2, 3, 5, 8, 13, 21, 34, 55, 89`, then `0`, then integers shown as element values on the form's own screen, in ascending order, capped at `max_values`. No target constant is used.
- **Several fields:** assignments by increasing sum of candidate positions, lexicographic within each sum, capped at `max_attempts` submissions per search, the first included.
- **Each trial** replays the path from `reset` on the resettable synthetic copy. It spends the shared action budget, prefix included.

The table below shows how each trial result is read and what happens next.

| Trial | Visible result | Next |
| --- | --- | --- |
| `rejected` | Same route with an alert. This matches the frozen `reject` effect | Try the next assignment |
| `accepted` | A visible change without an alert | Stop. The result screen is explored like any other |
| `ambiguous` | No visible change, or a new route with an alert | Stop. A write may have happened |
| `interrupted` | The port raised | Stop. The effect is unknown |
| `unreachable` | A locator no longer matched | Stop. Nothing was sent |

After an accepted, ambiguous or interrupted trial, nothing more is submitted for that form in that role and dataset. Every trial that returned an observation is recorded as exploration evidence, rejections included. The frozen derivation folds those rejections into the successful action's support. Interrupted and unreachable trials are kept in `searches`. Values found are exploration inputs only. No bound, constraint, hypothesis or decision is derived from them, and drafts still come only from demonstrations.

## Contract tests (generic double, before freeze)

The double in `tests/test_p04_numeric_discovery_contracts.py` has two roles and forms with these properties:

- a range that includes `1`;
- two disjoint ranges for one field;
- two coupled fields;
- a range reachable only through a visible hint;
- no solution;
- a write with no visible change;
- a write followed by a raised `ConnectionError`;
- a choice field beside a number field.

The double logs every submission and every write for each reset. The tests check:

- the value found for each range shape;
- exhaustion within the limit;
- rejected trials kept as evidence;
- stopping after ambiguous and interrupted trials, and that the value that would have succeeded is never sent;
- at most one write per form on each reset copy;
- roles kept;
- demonstrated values never searched or replaced, even when rejected;
- different search limits;
- budget exhaustion recorded as `budget`, with incomplete coverage;
- determinism and element-order independence;
- JSON export;
- identical frozen export when `1` is accepted;
- the manifest;
- no target vocabulary, and narrow imports.

## Public measurement (after freeze)

Measured on 2026-12-16 at the freeze commit with default limits. The control is the frozen `Session` on the same input. Datasets are exposed through `Datasets`. No run used demonstrations.

| Run | Target and datasets | Actions, control → numeric | Concepts | Relationships | Searches | Reservation entity and detail | Reservation reference edges |
| --- | --- | --- | --- | --- | --- | --- | --- |
| M1 | Harbor, `fresh-1` | 102 → 122 | 48 → 60 | 112 → 136 | 2 found | absent → present | 0 → 2 |
| M2 | Harbor, `fresh-2`, `fresh-3` | 204 → 244 | 48 → 60 | 112 → 136 | 4 found | absent → present | 0 → 2 |
| M3 | Harbor, `empty`, `sample` | 190 → 193 | 63 → 63 | 143 → 145 | 3 found | present → present | 2 → 2 |
| M4 | Seed library, `fresh-1` | 65 → 65 | 39 → 39 | 84 → 84 | 2 found, one trial each | n/a | n/a |
| M5 | Seed library, `empty`, `sample` | 97 → 97 | 41 → 41 | 86 → 86 | 3 found, one trial each | n/a | n/a |
| M6 | Harbor with minimum stay 3, `fresh-1` | 102 → 125 | 48 → 60 | 112 → 136 | 2 found | absent → present | 0 → 2 |

All runs completed within the budget of 2000 actions.

- **M1 and M2:** the reserve search tried `1`, which was rejected, then `2`, which was accepted, as the skipper only. The two reference edges are from `attribute:reservations.berth` to `entity:berths` and from `attribute:reservations.vessel` to `entity:vessels`. The tests check reservation discovery and the reference edges separately. For each edge they check that both endpoints exist at the pinned revision, and that no other reference starts from a reservation attribute.
- **M3:** on the sample data, the frozen action key `action:/berths/{id}/reserve|button|reject|/berths/{id}/reserve` is replaced by `…|button|create|/reservations/{id}`. Rejections of that button are now evidence of the create action, as in the demonstrated scenario. A consumer that expected the reject key from an undemonstrated sample run will see a different key.
- **M4 and M5:** the export equals the frozen export. Every search ended on its first trial.
- **M6:** the search reached `3` on the third trial. The search found the stricter value without any target-specific knowledge.
- **With the public demonstrations** (#110 scenarios on both targets), the export minus the `numeric` key equals the frozen export. The demonstrated stay length is never searched.
- **Writes:** in M1, M2, M3 and M6, a test-side wrapper counted at most one accepted submission per form on each reset copy. In M1, at most one submission of any kind per form on each copy.
- **Determinism:** repeated M1 runs give identical exports. Reversed element order gives identical concept and relationship keys.
- **Hidden data:** the hidden internal field of the vessel records does not appear in the M1 export.

## Kept failures and gaps

- **Cancellation is not discovered on fresh harbor data.** Only the skipper can create a reservation, and each role explores its own reset copy. The harbormaster therefore never sees a reservation, and the cancel action `action:/reservations/{id}|button|update|/reservations/{id}` is absent in M1, M2 and M6. A test asserts this gap. It appears only when a starting record exists, as in M3. Cross-role setup is outside this contract.
- The frozen derivation does not keep a separate `reject` action once the same button has also succeeded. A rejection stays visible only as an alert state and as support of the successful action.
- Rejections carry no field-level information. Several searched fields are combined blindly. Two fields that both need values far up the ladder can exhaust `max_attempts` before a solution is found.
- Ranges between ladder values (for example only 4, or only 40) are reached only through a visible integer on the form screen. Otherwise the search is exhausted and recorded as such.
- Only integers are tried. Negative values, decimals, formatted numbers and text fields are not searched. Cross-field rules are found only when they happen to be satisfied.
- Ambiguity is judged from visible change only. A target that shows a changed page while it fails, or that writes behind an alert, is misread in the same way as by the frozen learner.
- Safety depends on complete, isolated, deterministic resets. On a real system every trial would be an external side effect that needs approval. This contract is for disposable synthetic copies only.
- The subclass reuses the frozen learner's private helpers. They are pinned by the learner manifest, and any change to them needs a new contract.
- These measurements were written by the same author as the search, with the public targets' source known. They show mechanics, not independent accuracy. Acceptance needs a new combined freeze and an independent protocol, as #126 requires.

## Reproduce

From the repository root:

```sh
uv run --frozen python -m pytest -q tests/test_p04_numeric_discovery_contracts.py tests/test_p04_numeric_discovery.py
```

## Additional public checks after measurement

These checks used the frozen search settings on the public Harbor application. They are separate from M1–M6 and the unscored rehearsal. With the public model case’s release, roles and datasets, the original learner found the vessel choice relationship alone. The numeric learner also linked each reservation to its berth and vessel. This check inspected exported relationships without running the acceptance evaluator.

On the synthetic dataset `fresh-31`, minimum stays of 2, 3, 4 and 9 nights yielded both reservation relationships in 2, 3, 4 and 6 trials respectively. With a minimum of 14 and a maximum of 14, none of the 11 candidate values worked. With a minimum of 2 and a one-attempt cap, the only attempt failed. In both cases the traversal reported `complete` while the search reported `exhausted`. Consumers must inspect each search outcome before treating a form as explored. None of these runs discovered cancellation.
