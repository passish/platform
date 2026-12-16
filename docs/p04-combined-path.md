# P04 combined replay and repair path (#138)

[Issue #138](https://github.com/passish/platform/issues/138) · [Issue #112](https://github.com/passish/platform/issues/112) · [ADR 0030](adr/0030-governed-learning.md) · [Numeric discovery](p04-numeric-discovery.md) · [Operator edits](p04-operator-edit.md) · [Typed refusals](p04-refusals.md) · [Governed replay](p04-governed-replay.md) · [Integration](p04-integration.md) · [Effect coverage](p04-effect-coverage.md) · [Effect integration](p04-effect-integration.md) · [BC03](contexts/bc03.md) · [BC04](contexts/bc04.md) · [BC05](contexts/bc05.md)

Scope: P04, BC03 to BC05. Stage 1 of #138 built the composition and generic contract tests on doubles. Stage 2 adds an evaluator-side harness, a protocol frozen before any public target ran, and a measurement on the two public synthetic targets (see [Stage 2](#stage-2-public-synthetic-measurement)). No model, browser, network, account, private material, acceptance case or independent material was used. The experiment is not product code, release evidence or an acceptance result. One author wrote the code, the doubles, the scenario and the expectations.

## Summary

- `experiments/p04_combined_path` (contract id `p04-combined-path-1`, frozen for stage 2 by `evaluation/p04_combined_path/freeze.json`) composes the existing layers once, without changing any of them:
    - the #126 `NumericSession` learner;
    - one #134 `GovernedDecisions` history, built over that learner's own knowledge object, read through `HistoryView` by the frozen replayer and repair gate, and as the #120 `PreReplay` by the integrated pipeline and gate;
    - #127 version 3 `SnapshotReplay` over version 2 `PlannedReplay` over the integration `Pipeline`;
    - #132 1.1 `TypedRepairs` with its `Catalogue` over the unchanged `IntegratedGate`;
    - evaluator-owned expectations, injected only as `Pipeline(expectations=...)`;
    - an evaluator-side `EffectEvidence` adapter, injected through a typed seam.
- `evaluation/p04_combined_path/adapter.py` connects #136 contract 2 on the evaluator side. It places the #136 `Witness` and the evaluator's own `Observer` and `Recorder` below the pipeline at dispatch. It assesses template actions (H-CAN, H-REG, S-ADD) with the #136 contract 2 `classify`. For other covered #111 actions it uses the evaluator's own recorded positive verification and role observation. No system module imports it.
- **Typed clearance at four stages.** A `ClearanceBinding` ties a #134 `Clearance` to the exact history tick, the plan snapshot digest, the procedure revision and digest, the catalogue revision and the evaluator attempts with their ledger seals. It is recorded at dispatch, admission, approval and promotion.
- **Evaluator-backed approval and promotion.** Each reproduction needs an affirmative evaluator assessment, bound to the exact run, seal, plan snapshot and the records the evaluator observed. Its observation digest must equal the one the evaluator committed when the dispatch completed. It must have the original `verified` verdict. Approval and promotion fail closed when the seam is disconnected, or the assessment is missing, stale, mismatched or not affirmative.
- **#132 reasons preserved.** Combined guards cover only what the #132 checks cannot observe. A non-mutating #132 preview is recorded with every combined refusal. All nine prereg-3 reasons stay distinct through the combined desk, and combined defects with a prereg-3 defect are `ambiguous`.
- **Contract tests.** 34 tests (160 subtests) pass on the generic #111 `Shelf` double, the adapter and a tampering wrapper around it. See [Checks run](#stage-1-checks-run).
- **Contract 1.1.** An additive revision fixes the adapter's template path and adds a narrow evaluator boundary at approval and promotion. The 1.0 protocol, freeze, evidence and failed verdict are kept as recorded. See [Contract 1.1](#contract-11-additive-revision).

## Components

| Path | Role |
| --- | --- |
| `experiments/p04_combined_path/model.py` | `Stage`, `Guard`, `Finding`, `ClearanceBinding`, `CombinedRefusal`, `combined_reason` |
| `experiments/p04_combined_path/seam.py` | `EffectEvidence` protocol (`instrument`, `assess`), `Assessment`, `Expected`, `Basis`, `RoleMatch`, `Rejection`, `Regression`, `Confirmation`, `Connection`, `objections` |
| `experiments/p04_combined_path/path.py` | `compose`, `CombinedPath`, `CombinedReplay`, `CombinedDesk`, `Records`, `Withheld`, `Dispatched` |
| `experiments/p04_combined_path/mapping.py` | Explicit record mappers. They reuse the #134 `clearance_record` and the #132 `refusal_to_document` unchanged |
| `evaluation/p04_combined_path/adapter.py` | `EffectAdapter` and the complete #136 outcome table `OUTCOMES` |
| `evaluation/p04_combined_path/scenario.py` | Stage 2 public inputs: `Case`, `Journey`, `SEED`, `HARBOR` |
| `evaluation/p04_combined_path/run.py` | Stage 2 harness: `Bench`, the K1-K10 studies, `measure`, `main` |
| `evaluation/p04_combined_path/score.py` | Stage 2 scoring against `protocol.json` and the frozen #132 expectations |
| `evaluation/p04_combined_path/protocol.json`, `freeze.json` | Stage 2 protocol and hash manifest |
| `tests/test_p04_combined_path_contracts.py` | Contract tests on doubles |
| `tests/test_p04_combined_path_measurement.py` | Dry run of the stage 2 harness on the generic double |

The system modules have no target vocabulary. They import no target, scenario, harness, effect-coverage or evaluator package. A test checks this.

## Interface

```python
adapter = EffectAdapter(evaluator_expectations)  # evaluator side
path = compose(session, history, plans, expectations=evaluator_expectations, seam=adapter)
order = path.replay.bind(plan, Request(scope, plan.role, dataset, policy, arguments))
result = path.replay.dispatch(order, plan, app, order.request(), read=reader, edit=None)
# Dispatched(execution, binding) | Withheld(binding) | CombinedRefusal
admitted = path.desk.admit(submission)  # Admitted | CombinedRefusal
approved = path.desk.approve(admitted.id, reviewer, runs)  # Approved | CombinedRefusal
promoted = path.desk.promote(approved.id, runs)  # Promoted | CombinedRefusal
```

`compose` refuses:

- a learner that is not a `NumericSession`;
- a history whose knowledge is not exactly this learner's knowledge object (a second learner of the same scope is refused);
- a catalogue plan whose pins differ from `repin(plan, history)`.

`GovernedDecisions` exposes no accessor for its knowledge, so the identity check reads its pinned private slot. This coupling is fixed by the #134 1.1 manifest.

## Stage precedence

| Order | Admission, approval and promotion |
| --- | --- |
| 1 | A malformed input or an unknown admission or approval goes straight to the #132 desk. Its typed refusal is carried (`typed`). |
| 2 | Combined guards: run provenance (`unbound`, `snapshot`, `assisted`, `tick`), the catalogue snapshot at admission (`catalogue`), stage order (`stage_order`), the evaluator assessment at approval and promotion (`evidence`), and the #134 clearance now (`clearance`, with typed holds). |
| 3 | Only if no combined guard fired: the #127 v3 `verified_runs` and v2 `audited` checks as a backstop. A refusal is `delegated`, always `unclassified`, and its message is kept only as a note. |
| 4 | A non-mutating #132 preview of the same input. At admission it is a throwaway desk over the same records. At approval and promotion it uses the desk's own typed comparisons, without the frozen delegated call. |
| 5 | With any finding from 2 or 3, the stage refuses. The reason is the single #132 class of all observations, or `ambiguous` when they fall into more than one. Combined guards count as `unclassified`. |
| 6 | Otherwise the #132 desk runs for real, and its refusal is carried unchanged. |

Dispatch checks the order binding, the plan snapshot, the typed request and resubmitted edits. It then clears at the current tick and dispatches only on `proceed`.

**Avoiding double observation.** A combined guard fires only where #132 is blind:

- The `snapshot` and `catalogue` guards fire only when the digest is the same and the plan snapshot differs. Another revision is left to #132 (`evidence_revision`, `original_not_current`).
- The evaluator assessment is consulted only for reproductions that #132 counts as passes: sealed `verified` with the candidate role. Unsuccessful or mixed outcomes and changed roles are left to #132.
- An incomplete attempt is an outcome, not assistance. `assisted` means an operator edit, an intervention or `assisted` completion.
- A run whose fingerprint differs from its evaluator record skips the #127 backstop. #132 must then refuse it.

## Evaluator evidence

The desk builds `Expected` from system records: the run id, the current ledger seal, the plan snapshot digest bound at dispatch, the sealed evidence's `initial` fingerprint and the sealed verdict. `objections` accepts an `Assessment` only when all of these hold:

- the run, seal, plan and initial records match;
- a dispatch-time observation binding exists, and the assessment's observation digest equals it;
- the assessment verdict and the sealed verdict are both `verified`;
- the basis is a template classification or a recorded verification;
- role is `matched`, rejection `none`, regression `none` and effect `confirmed`, compared by enum identity, so plain text is refused.

The adapter's `OUTCOMES` maps every #136 contract 2 outcome. Only `effect_confirmed` confirms. Role refused and role unauthorized map to `other_role`. Input rejected maps to a visible rejection and effect missing to a silent one. Effect wrong and unexpected write map to a regression. Missing or contradictory evidence is `unknown` throughout.

### Observation binding and trust boundary

When a dispatch completes, `CombinedReplay` asks the seam to `commit` the run. The adapter returns an `ObservationCommitment`: the run id, ledger seal, plan snapshot digest, initial fingerprint and a SHA-256 digest of the evaluator's own observations of that run. The replayer checks the commitment against its own records (`commitment_problems`) and keeps only the digest, as `observations` in the dispatch `ClearanceBinding` (`observations_sha256` in the record). An absent, malformed or mismatched commitment leaves the binding empty. Approval and promotion then refuse that run with `evidence`, `unclassified`.

The commitment is taken before any assessment exists, and through a different call. At approval and at promotion, the desk compares each assessment's observation digest with the binding of that exact run. A later assessment therefore cannot substitute other well-formed observations, borrow another run's, or supply one where none was committed.

The trust boundary:

- **The evaluator is trusted.** The commitment is only as honest as the adapter. The binding stops a later or substituted assessment from disagreeing with the dispatch-time record. It does not detect an evaluator that lies consistently, and the system cannot recompute the digest.
- **The observations stay private.** They stay inside the evaluation adapter. System records hold only the digest, together with identifiers the system already owns.
- **The binding is not a liveness check.** A disconnected seam still fails closed at approval and promotion, whatever was committed.

## Design gaps before combined measurement

Coordinator decisions applied in this revision:

- the identity check in `compose`;
- the evaluator-backed seam, failing closed when disconnected;
- #127 audits kept before #132 and used only as `unclassified`;
- #132 reasons preserved through previews and typed comparisons;
- the catalogue snapshot guard kept;
- admission cleared on the previewed candidate, so a mismatched admission leaves no partial state.

These gaps remain open:

1. **No typed #127 audit results.** The #127 audits refuse only with messages, so a backstop refusal has no reason other than `unclassified`.
2. **Preview coupling.** The approval and promotion previews call the #132 desk's private typed comparisons (`_screen`, `_current`, `_staleness`, `_authority`, `_evidence`), and the promotion preview repeats its approval-run and seal comparison. They are pinned by the #132 1.1 manifest, but a public read-only preview interface on `TypedRepairs` would remove the coupling.
3. **The #132 desk bypasses the #127 gates.** `TypedRepairs` calls `approve_admitted` and `IntegratedGate.promote` directly. *Missing interface:* an audit hook on the desk.
4. **The catalogue keys revisions by procedure digest.** The `catalogue` guard covers the snapshot difference. A catalogue keyed by plan snapshot would remove the need for it.
5. **Learner conflict hold, no resolution.** A frozen `NumericSession` conflict question pauses dependent plans as `learner`, as one contract test shows. It cannot be answered through the one history. Answering it in the frozen knowledge writes a second store, which `clear` refuses as `diverged`. Resolution is unsupported. Measurements must use demonstrations without numeric statements, or wait for a resolution interface.
6. **Template coverage on doubles.** The adapter's #136 template path (H-CAN, H-REG, S-ADD) is checked here only through its complete outcome table. The generic double's action uses the recorded-verification path. The template path runs end to end only on the public targets in stage 2.
7. **The adapter does not recompute the verdict.** It reports the sealed verdict, and the desk compares that with the ledger. Its independent contribution is the role observation and, for templates, the #136 classification. The observation digest is bound at dispatch and compared at approval and promotion, but it cannot be recomputed by the system (see [the trust boundary](#observation-binding-and-trust-boundary)).
8. **One clock, one thread.** The dispatch binding checks that the tick did not move between `clear` and the pipeline's decision. There is no other concurrency control.
9. **Text and choice subjects carry no pin** (carried from #134).

## Operator edits: exact-value matching and trust limits

- An edited value is refused as a planned input (`resubmitted_edit`) at bind time. It is also refused at dispatch for an order bound before the edit (pre-bound override).
- Matching is exact: the scope, procedure key, slot name and replacement text must all be equal. A legitimate planned value that happens to equal an earlier edit is refused (fail closed). A different spelling of the same number, such as `03` for `3`, is not matched.
- The keys are SHA-256 digests held in memory by the evaluator-owned replay object. They are not persisted and never written to a record. Edits made in another process or session, or before this object existed, are not seen. A small number can be recovered from a key by trying candidate values, so the keys keep raw input out of records but are not secret.
- The protection is opt-in. Callers that use the inner objects directly (`path.pipeline`, `path.desk.desk`, the v2 or v3 entry points) bypass the combined guards. Runs made that way are refused as `unbound` only when they are submitted through the combined desk.
- Actors, grants and evidence identifiers remain trusted caller input, as in #127 and #134.

## Stage 1 proposal for public controls

This was the stage 1 proposal. The frozen stage 2 protocol below supersedes it where they differ. Earlier protocols and results stay unchanged. The prereg-3 independent system freeze stays separate. Each refusal control is followed by a positive control on the same study.

| Check | Control on each public synthetic target | Expected stage and result | Positive control after it |
| --- | --- | --- | --- |
| K1 | Full path with the adapter connected | bindings at all four stages, one promotion, assessments `template_classification` for H-CAN, H-REG and S-ADD candidates and `recorded_verification` otherwise | none (this is the positive) |
| K2 | Dispatch with `ambiguous`, `dispute`, `expired`, `stale` and `learner` holds | dispatch, `Withheld` with the typed reason, 0 port calls | the same plan proceeds after the authorized answer (none for `learner`, see gap 5) |
| K3 | Unbound order, the #127 v3 mutation catalogue, request lookalikes, pre-bound and bound resubmitted edits | dispatch, `unbound`, `snapshot`, `request` or `resubmitted_edit`, 0 port calls | the same order runs once |
| K4 | Edited original failure and edited reproduction | admission or approval, `assisted`, `unclassified` | unedited runs admit and approve |
| K5 | Legacy runs (raw pipeline, v2-only order) | admission or approval, `unbound`, `unclassified` | combined runs admit and approve |
| K6 | Dispute, then expiry, at admission, approval and promotion | that stage, `clearance` with `dispute` or `expired` holds | confirmation, or corrected re-approval with rebuilt candidate and new reproductions, promotes once |
| K7 | Role: #136 role-refused and role-unauthorized runs (`SwappedRoles`, `SignsInAs`) as reproductions | approval, `evidence` with `other_role`, or `role_changed` where #132 observes the role | correct-role reproductions approve |
| K8 | Rejection and effect: input rejected, silent missing effect, unexpected write, wrong effect | approval, `evidence` (`visible`, `silent`, `observed`, `not_confirmed`) when the sealed verdict is `verified`, otherwise the #132 outcome reason | genuine reproductions approve |
| K9 | Evidence binding and disconnection: no seam, missing, stale seal, other run, plan or observations, unknown values; a well-formed observation substitution at approval, and at promotion after a clean approval; cross-run swaps (a borrowed digest, swapped digests, the other run's whole assessment); a missing or unbinding commitment at dispatch (none, other run, seal, plan or initial, malformed) | approval and promotion, `evidence`, `unclassified`, state unchanged | the connected, untouched adapter approves and promotes; after a missing binding, untouched twin reproductions approve and promote |
| K10 | #132 controls C01–C24 and probes P01–P15 through the combined desk | the recorded #132 stage and reason for every single defect; all nine reasons observed and distinct; combined plus prereg-3 defects `ambiguous` | the untouched twin promotes once |
| K11 | Earlier manifests, protocols and results unchanged; two passes identical | | |

## Stage 1 checks run

On 2026-12-17, offline, on one host:

- `uv run --frozen python -m pytest -q tests/test_p04_combined_path_contracts.py`: 34 passed, 160 subtests passed. The tests cover:
    - the compose identity check;
    - the dispatch-time observation binding: substitution at approval and at promotion, cross-run swaps, missing or unbinding commitments, each with unchanged state and an untouched success afterwards;
    - disconnected, missing, stale and mismatched assessments, plus every non-affirmative value;
    - the outcome table;
    - all nine reasons;
    - ambiguity with a preview;
    - the learner hold;
    - the catalogue snapshot guard;
    - pre-bound overrides.
- `ruff format`, `ruff check` and `ty check` on the new packages and test file: clean.
- `make check` steps: `ruff check`, `ruff format --check`, `ty check`, `check_boundaries`, `check_docs`, full `pytest` (2271 passed, 268 skipped), frontend lint, type checks, tests and build, `zensical build --strict` and `check_site`. All passed. Gap: `bun run format:check` could not run, because the host Bun (1.3.5) has no `bun fmt` and the repository pins 1.4.5. The frontend is unchanged.
- Hand mutations, not recorded:
    - with the disconnected-seam refusal removed, the disconnection test failed;
    - with mixed classes reduced to `unclassified`, two reason tests failed;
    - with the observation comparison and missing-binding refusal removed from `objections`, 15 tests or subtests failed, including all the new substitution, swap and missing-binding regressions. A whole-assessment swap is still caught by the run check.
- A boundary test re-hashes the latest manifest of every layer used. All match.

## Merge notes

- This branch merged the local reviewed #134 commit `db42c9e` into `c359d0a` without rewriting history (merge tree `533e3d03e57b0baacc059216957d6873684da529`).
- The coordinator then merged #136 contract 2 (`9025a8f`).

## Not done in stage 1 (stage 2 status below)

- No freeze, protocol, measurement or evidence, and no public target run.
- The navigation entry was committed separately (`a206492`).
- No independent or private material, and no acceptance cases.
- No changes to any frozen file. Nothing was pushed.

## Stage 2: public synthetic measurement

### Frozen protocol

The protocol is `evaluation/p04_combined_path/protocol.json`, contract `p04-combined-path-1`. The hash manifest `evaluation/p04_combined_path/freeze.json` pins the system package, the adapter, the scenario, the harness, the scorer, the protocol, both test files, `pyproject.toml`, `uv.lock` and the latest manifest of every layer used. It was committed locally before any public target ran. Before the freeze, the harness ran only on the generic #111 `Shelf` double.

- **Path.** Every study composes the combined path over one `NumericSession`, one #134 history and the real #136 contract 2 `EffectAdapter`. The #112 `EXPECTATIONS` are injected only into the pipeline and the adapter.
- **Inputs.** `scenario.py` reuses earlier frozen public inputs:
    - the #134 cases, with demonstrations without numeric statements;
    - the #136 template journeys: S-ADD, H-CAN (the #121 demonstration) and H-REG (a #120 demonstration);
    - the #111 demonstrations with numeric statements, used only for the learner hold;
    - the #136 role swaps;
    - the #121 two-reservation fixture for fresh harbor datasets.
- **New inputs.** One relabel release per target is new:
    - `seed-library 1.8`: `Submit request` to `Send request`, and `Save variety` to `Store variety`;
    - `harbor-desk 4.8`: `Confirm reservation` to `Book berth`, `Register` to `Enrol vessel`, and `Cancel reservation` to `Withdraw reservation`.
- **Datasets.** Fresh datasets come from a fixed block per study.
- **Rows.** Every control row records its `source` (`actual`, `governance`, `edit`, `legacy`, `fault`, `rebuilt` or `tamper`) and what the harness `injected`, next to what the system `observed`:
    - stage, guards, holds and reason;
    - the #132 typed reason and dimensions;
    - whether state stayed unchanged and the refusal was logged once;
    - the port calls that reached the target;
    - for fault rows, the faulty run's sealed verdict and the adapter's assessment.
- **Nonruns.** A study that raises is recorded as a nonrun with the exception, together with every row recorded before it.
- **Scoring.** Expected values are read only after recording: K1-K9 from the protocol, and K10 from the frozen #132 protocol and 1.1 manifest. A missing, repeated or unexpected control fails the checks.
- **Passes.** Two passes; K11 requires identical rows.

| Check | What is measured on each public target |
| --- | --- |
| K1 | Every journey (request or reserve, S-ADD, H-REG, H-CAN): bindings at dispatch, admission, dispatch, dispatch, approval and promotion, all `proceed` and consistent, with dispatch observation digests. Both reproductions are sealed `verified` and assessed affirmatively: `template_classification` with `effect_confirmed` for templates, `recorded_verification` otherwise. One promotion advances the catalogue to the diagnosed candidate |
| K2 | Governed journey: `ambiguous`, `stale`, `dispute`, `expired` and `learner` holds withhold dispatch (0 attempts, 0 port calls); positives after the authorized answer, with no learner positive |
| K3 | Governed journey: unbound order, the full #127 v3 mutation catalogue and request lookalikes refused before contact; the order then runs once and is refused again; an edited value is refused pre-bound and bound, and another value binds |
| K4, K5 | Edited, raw-pipeline and v2-only original failures and reproductions refused (`assisted` or `unbound`, `unclassified`); combined unedited runs admit and approve |
| K6 | Dispute at admission, approval and promotion, each followed by confirmation. Expiry at each stage, then re-approval: the in-flight stage stays refused as `stale` and the repinned plan dispatches |
| K7, K8 | `SignsInAs`, `SwappedRoles`, rejected inputs, `LostWrite`, and `ExtraWrite` on templates, each as the second reproduction. Each is refused at approval with state unchanged; a sealed `verified` faulty run must be caught by the `evidence` guard. A rejected input that the planned path refuses as malformed is recorded as refused before contact. The genuine pair then approves and promotes |
| K9 | Every journey, expanded: no seam; dispatch commitments that do not bind; missing, stale, mismatched, non-affirmative, unknown and plain-text assessments; a well-formed substitution at approval and at promotion after a clean approval; cross-run swaps. Each has only the `evidence` guard, `unclassified`, state unchanged, followed by an untouched approval and promotion |
| K10 | Governed journey: #132 C01-C24 and P01-P15 through the combined desk give their frozen stage, reason and probe dimensions. A combined guard with a prereg-3 defect is `ambiguous`. Twins promote. All nine prereg-3 reasons are observed in actual refusal records |
| K11 | Every pinned file keeps its hash; two passes are identical |

These adaptations from #132 were fixed before the freeze:

- C12 and C13 stop by moving the repaired label again on the same release, because the combined path exposes no hook. This is an unsuccessful outcome, not a pause.
- C17 is made assisted by an operator edit.

### Limits fixed before measurement

The coordinator accepted these documented limits:

- the manual #127 audit backstop (`unclassified` only);
- the pinned private #132 previews;
- the catalogue snapshot guard;
- unresolved learner holds;
- exact in-memory edit matching;
- the trusted sealed original verdict alongside effect confirmation;
- a trusted evaluator for the observation commitment.

These limits were added before the freeze, from the dry run and from reading the public target source:

- **Recorded verification.** For non-template journeys, the adapter confirms only what the injected #112 expectation checks. On the double, an extra write to another collection was still confirmed, so `ExtraWrite` runs on template journeys only.
- **Rejected inputs.** Both public targets reject only blank names or non-digit numbers, and the #127 planned path refuses those arguments at bind. A visible rejection therefore cannot reach approval on the public targets. It is recorded as refused before contact. The approval branch is exercised on the double only.
- **Wrong effect.** No actual wrong-effect fault exists in the public catalogue, so K8 has no wrong-effect control.
- **Expiry.** After an expiry, the re-approval writes a new revision and in-flight candidates stay `stale`. The catalogue cannot repin them.
- **Template relabels.** Whether the learner rediscovers the template relabels on the public targets was not tried before the freeze.

### Pre-freeze dry run on the generic double

`tests/test_p04_combined_path_measurement.py` runs the frozen harness and scorer twice on the `Shelf` double, with two non-template journeys. Every check except K11 passes, and so do the manifest and two-pass parts of K11. The run records 184 rows: 35 actual, 24 governance, 60 rebuilt, 5 edit, 3 legacy, 7 fault and 50 tamper. All nine prereg-3 reasons appear in actual refusal records. The dry run found and fixed harness defects before the freeze, such as a control name reused across K4 and K5 and a misordered dispatch call. It also produced the two limits above. The template path and the faults that are sealed `verified` are checked only by unit tests of the scorer until the public run.

### Measurement of `p04-combined-path-1`

On 2026-12-17, offline, on one host, the command `uv run --frozen python -B -m evaluation.p04_combined_path.run --write` ran once from the freeze commit `81261ac`. It wrote `evaluation/p04_combined_path/evidence/results.json` (SHA-256 `304bf661…95fc893`). A second invocation in a new process reproduced the file exactly. Nothing in the protocol, harness, scorer or code was changed after the run.

**Result under the frozen criteria: every check except K11 fails on both targets.** K11 passes: every pinned file kept its hash and the two passes were identical.

**Main defect.** The frozen adapter's template path raises. In `EffectAdapter.assess`, the name `observed` is reused for the #136 `Observed` value of a template action. The method then reads `.initial` and `.digest` from it, and the #136 type has neither. Every assessment of an H-CAN, H-REG or S-ADD run raises `AttributeError`. Approval of the template journeys raises instead of returning a decision, so the K1, K7, K8 and K9 template rows are nonruns or missing. The double never reached this path (stage 1 gap 6), and neither did the contract tests.

**A second effect, of the frozen scorer.** The scorer fails every check when any unexpected row is recorded. The study-level nonrun rows count as unexpected, so K2-K10 are recorded as failed even though all their own rows matched. This is reported as recorded and not rescored.

What each check observed. Counts are matched rows over recorded rows; this breakdown is descriptive and not a criterion.

| Check | A seed library | B harbor desk | Notes |
| --- | --- | --- | --- |
| K1 | 3/5, 2 nonruns | 3/7, 4 nonruns | The governed journeys (request, reserve) pass the full path: six bindings, `recorded_verification` confirmed, one promotion. Every template journey was rediscovered on the new relabel release and admitted, but its approval raised in the adapter |
| K2 | 8/8 | 8/8 | `ambiguous`, `stale`, `dispute`, `expired` and `learner` withheld with 0 attempts and 0 port calls; the positives dispatched |
| K3 | 32/32 | 33/33 | Full mutation catalogue (B also has the choice-ordinal mutation), request lookalikes, executed order and resubmitted edits refused before contact |
| K4 | 4/4 | 4/4 | |
| K5 | 5/5 | 5/5 | |
| K6 | 15/15 | 15/15 | Includes the documented `stale` refusal after re-approval |
| K7 | 4/5, 1 nonrun | 4/6, 2 nonruns | Governed journeys: both role faults refused at approval by #132 (`ambiguous` and `evidence_outcomes_mixed`); none of these faulty runs was sealed `verified`. The genuine pair then approved and promoted. Template journeys raised in the adapter |
| K8 | 1/1 | 1/1 | Only `LostWrite` on the governed journey ran (refused, `evidence_outcomes_mixed`). The template controls (rejected input, `LostWrite`, `ExtraWrite`) never ran |
| K9 | 28/49, 21 nonruns | 29/71, 42 nonruns | Governed journeys: every expanded K9 control refused with only the `evidence` guard, `unclassified` and state unchanged, followed by an untouched approval and promotion. Every template-journey row raised |
| K10 | 48/48 | 48/48 | C01-C24, P01-P15, the ambiguous mixed control and every twin matched |
| K11 | pass | pass | |

**Nine reasons.** All nine prereg-3 reasons were observed in actual refusal records on both targets, each in a K10 row that matched its frozen stage and reason: `assertion_changed`, `step_count_changed`, `step_order_changed`, `locator_changed_outside_failure`, `role_changed`, `evidence_not_distinct`, `evidence_outcomes_mixed`, `grant_missing_or_out_of_scope` and `original_not_current`.

**Observed versus injected.** Each row records its `source`:

| Source | A | B |
| --- | --- | --- |
| actual | 30 | 32 |
| governance | 24 | 24 |
| edit | 5 | 5 |
| legacy | 3 | 3 |
| fault | 3 | 3 |
| rebuilt | 59 | 60 |
| tamper | 45 | 65 |
| harness (nonrun) | 3 | 6 |

**Not established by this measurement:**

- the template classification through the combined desk (K1 template paths);
- the K7 and K8 fault controls on templates;
- K9 on templates;
- any sealed `verified` faulty run caught by the `evidence` guard.

**Deviations.** None from the frozen protocol. The defect and the scorer's fail-everything rule are recorded as found.

**Not done.** No fix, re-freeze or second measurement was made, pending a coordinator decision. No private input, independent acceptance case, prereg-3 G1, rehearsal, external action or push.

## Contract 1.1: additive revision

The coordinator authorized one additive revision after the 1.0 measurement, with these conditions:

- fix the template variable reuse;
- cover the template branch with generic doubles;
- make an exception from the evaluator's assessment an explicit typed evidence refusal at approval and promotion;
- keep the K1-K11 criteria and the scorer unchanged;
- freeze before any target runs;
- measure once more on both targets.

**Kept byte for byte:**

- `evaluation/p04_combined_path/protocol.json`, `freeze.json` and `evidence/results.json`;
- the 1.0 sections of this page, including the failed verdict.

`freeze-1.1.json` pins the hashes of those files next to the 1.1 files. The 1.0 measurement can be reproduced only from commit `81261ac`, because the harness now reads the 1.1 files.

### Changes

- **Adapter** (`evaluation/p04_combined_path/adapter.py`). The #136 classifier input now has its own name (`facts`). The assessment carries the adapter's own initial fingerprint and observation digest, as for recorded verification.
- **System** (`experiments/p04_combined_path`, contract label `p04-combined-path-1.1`). At approval and promotion, only the evaluator's `assess` call is guarded:
    - an exception there becomes an `evidence` finding for that run (`<run>.assessment`, observed `evaluator_error`), with the exception type and message in the new `Finding.cause` field and in the refusal record;
    - the stage is refused as `unclassified` with state unchanged, and nothing is consumed;
    - nothing else is caught. An exception from `instrument` or `commit` at dispatch still propagates (a new protocol limit);
    - a run without a valid commitment keeps an empty observation binding, so every approval or promotion that relies on it still refuses.
- **Harness** (`run.py`).
    - It reads `protocol-1.1.json` and `freeze-1.1.json`, and writes `evidence/results-1.1.json`.
    - A refusal with an `evaluator_error` finding keeps its refusal fields and is also marked as a `nonrun`. The unchanged scorer never matches a nonrun, so an unexpected adapter error cannot earn expected-refusal credit.
- **Protocol** (`protocol-1.1.json`). It is the 1.0 protocol with:
    - a new contract id, `builds_on` and invocation;
    - a `revises` section that records the deviation;
    - one added limit.

  The checks, controls, expectations, measurement passes and other limits are identical, and `score.py` is unchanged.

### Regressions on generic doubles

`tests/test_p04_combined_path_contracts.py`, `EvaluatorBoundaryTests`:

- **Template branch.** For each of H-CAN, H-REG and S-ADD, the real adapter assesses a `Shelf` run as if its goal were that template action. The assessment has basis `template_classification` and a #136 outcome as its detail. It is bound to the run, seal, plan snapshot, initial records and the observation digest committed at dispatch. Because the `Shelf` run is not that action, the assessment never confirms, so approval is refused with only the `evidence` guard and no `evaluator_error`. Approval and promotion then succeed without the rewrite. Against the 1.0 adapter, this test raises the recorded `AttributeError`.
- **Assess exception.** At approval, and at promotion after a clean approval, the refusal has only the `evidence` guard and is `unclassified`. It has one `evaluator_error` finding per run with its cause, and state is unchanged. The same runs then approve and promote.
- **Untouched twin.** A separate desk with no faults approves and promotes while the faulty desk refuses.
- **Narrow boundary.** A `commit` exception propagates from dispatch. Runs without a commitment block promotion (`<run>.observations` findings), while the committed runs promote.

`tests/test_p04_combined_path_measurement.py` adds a check that the harness record of such a refusal matches no control of the protocol.

### Measurement of `p04-combined-path-1.1`

On 2026-12-17, offline, on one host, the command `uv run --frozen python -B -m evaluation.p04_combined_path.run --write` ran once from the 1.1 freeze commit `edaa9d2`. It wrote `evaluation/p04_combined_path/evidence/results-1.1.json` (SHA-256 `f4874849…a31d2782`), taking two passes on both targets. A second invocation in a new process reproduced the file exactly. Nothing in the protocol, harness, scorer or code was changed after the run.

**Result under the unchanged criteria: K1-K11 pass on both targets.** Each target has no missing, repeated or unexpected control and no nonrun. No row recorded an `evaluator_error`. Every 1.0 and 1.1 pinned file kept its hash, and the two passes were identical.

What each check observed. Counts are matched rows over recorded rows; this breakdown is descriptive and not a criterion.

| Check | A seed library | B harbor desk | Notes |
| --- | --- | --- | --- |
| K1 | 6/6 | 9/9 | The request and reserve journeys pass with `recorded_verification`. The S-ADD, H-REG and H-CAN journeys were rediscovered on the relabel release and admitted. Both reproductions of each were sealed `verified` and assessed `template_classification` with `effect_confirmed`, and each journey promoted once |
| K2 | 8/8 | 8/8 | As in 1.0 |
| K3 | 32/32 | 33/33 | As in 1.0 |
| K4 | 4/4 | 4/4 | |
| K5 | 5/5 | 5/5 | |
| K6 | 15/15 | 15/15 | Includes the documented `stale` refusal after re-approval |
| K7 | 8/8 | 12/12 | `SignsInAs` and `SwappedRoles` on every journey were refused at approval by #132 (`ambiguous` or `evidence_outcomes_mixed`), with state unchanged. On templates the adapter classified them `role_refused` and `not_dispatched`. Each genuine pair then approved and promoted |
| K8 | 4/4 | 6/6 | `LostWrite` (`effect_missing` on templates) and template `ExtraWrite` (`unexpected_write`) were refused at approval as `evidence_outcomes_mixed`. The S-ADD and H-REG rejected inputs were refused before contact (`delegated`, 0 port calls), as the limit expects. H-CAN has no rejected-input control |
| K9 | 54/54 | 81/81 | Every expanded K9 control on every journey, templates included, was refused with only the `evidence` guard, `unclassified`, state unchanged, followed by an untouched approval and promotion |
| K10 | 48/48 | 48/48 | C01-C24, P01-P15, the ambiguous mixed control and every twin matched |
| K11 | pass | pass | |

**Nine reasons.** All nine prereg-3 reasons were observed in actual refusal records on both targets, in K10 rows that matched their frozen stage and reason.

**Observed versus injected.** Each row records its `source`:

| Source | A | B |
| --- | --- | --- |
| actual | 35 | 42 |
| governance | 24 | 24 |
| edit | 5 | 5 |
| legacy | 3 | 3 |
| fault | 8 | 12 |
| rebuilt | 59 | 60 |
| tamper | 50 | 75 |
| harness (nonrun) | 0 | 0 |

**Remaining gaps:**

- **No sealed `verified` fault.** No faulty run in the public catalogue was sealed `verified`. Each was sealed `disputed` or `automation`, and #132 refused it first. The case where the `evidence` guard alone catches a faulty run sealed `verified` is therefore still exercised only by the scorer's unit tests and by the K9 tampers, not by an actual fault on a public target.
- **Evaluator-error refusals untested on targets.** These refusals were exercised only on generic doubles. No public run raised in the adapter.
- **Earlier limits still hold:** recorded verification, rejected inputs refused before contact, no wrong-effect control, `stale` after expiry, a trusted evaluator and the accepted stage 1 limits.

**Deviations.**

- 1.1 is the single authorized revision after 1.0, recorded in `protocol-1.1.json` under `revises`.
- The criteria, controls and scorer were not changed.
- There was no deviation from the 1.1 protocol.

**Not done.** No private input, independent acceptance case, prereg-3 G1, rehearsal, external action, push or further revision. One author wrote the code, the doubles, the scenario and the expectations, so this is not independent evidence.

