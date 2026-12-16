# P03 independent acceptance: preparation (#86)

[Issue #86](https://github.com/passish/platform/issues/86) · [Plan #80](https://github.com/passish/platform/issues/80) · [Agent calibration](p03-agent.md) · [Scoring](p03-scoring.md) · [Validation](validation.md#v004-agent-evaluation) · [ADR 0013](adr/0013-reconciled.md) · [Dependency policy](adr/0024-dependency-freedom.md)

Scope: P03, BC09, O101 and O116, V001, V004 and V005. This page records preparation only, on 2026-12-16. No acceptance run, live trial, browser, model load or hosted request took place. Nothing was installed, deployed or published. V001, V004 and V005 stay untested. D061 stays proposed. No configuration is ranked or promoted.

Work happened in this order:

1. Freeze the inputs.
2. Commit the freeze.
3. Generate fresh withheld cases outside the repository.
4. Derive their evidence offline.
5. Commit only their digest.

The paired run waits for an independent review of the cases and for the blockers below.

## Freeze

The freeze manifest is `experiments/p03-acceptance/freeze/manifest-4fdb062.json`, SHA-256 `b9608b26…69c8b0`. It is built from git objects at `4fdb062` and was committed before any fresh case existed. `freeze.py verify --tree` reports no drift on this branch.

| Bound | How |
|---|---|
| Configurations `pydantic-ai-a` and `pydantic-ai-b` | Config bytes plus instruction text, digested as `trial.load_config` does. The digests equal the #85 evidence: A `5fbb9ea9…`, B `719573d9…`. The model-free control `scripted` and the exit path `direct-b` are bound too. A and B differ only in the instruction file |
| Prompts | `instructions-a-v1.md` `33dc9030…`, `instructions-b-v1.md` `3cd56f88…` |
| Facts interface, 400-token cap, validator | The SHA-256 of `candidate.py`. Separately: `MAX_OUTPUT_TOKENS` 400, `REQUEST_CAP_S` 60, the property vocabulary, the `INTERFACE` and `ACTION_ARGS` texts, and the source of `validate_output`, `parse_json_object`, `messages` and `failure_reason`. Adapter `p03-agent-adapter/1` (at most 8 typed facts) is bound by file digest |
| Host | `host.py`, `adapter.py`, `trial.py`, `paths.py` and the #83 browser files by digest. The #81 runner tree digest `800126e5…` equals the #85 evidence |
| Seed schedule | The calibration function with the schedule renamed to `p03-acceptance-seeds-1` and the private case key in place of the variant name. Each request seed is `(seed_base × 1000 + index) mod 2³¹`, identical for A and B of one case and repeat |
| Model identity | Every weight file digest from the #85 preflight evidence, `mlx-lm` 0.32.2, MLX 0.32.5, the system fingerprint, server arguments, offline flags, temperature 0.7, top-p 0.8, top-k 20 |
| Bridge and key | `bridge.py` (`p03-agent-bridge-1`, `p03-verdict-2`) and `key-bridge-1.json` by digest. The key serves only as a schema reference |
| Accounting | #90 `scoring.py` by digest (`account`, `withheld_gaps`) |
| Environments | Both `pyproject.toml` and `uv.lock` pairs |

The scoring and accounting rules are in the manifest's `scoring` section. They were fixed before any outcome:

- Verdicts come from the unchanged bridge-1 `score_run`, with a single-case key view of provenance `withheld`.
- Accounting covers each configuration and each (configuration, product, category), using #90 `account`.
- A/B pairs are listed per case and attempt. They are never summed into a score.
- The reconciliation audit only lists anomalies and never changes a verdict.
- Measurements are recorded. Unknown cost stays unknown.
- No threshold, aggregate pass rate or ranking from unpaired runs.
- Every run, rejection and late result is kept.

The candidate at `4fdb062` differs from the one the #85 trials ran (`6114ee3`, `80b6be3`). It has the failure-label fix and the banner opt-out, and it has not run on a real browser. The manifest records this.

## Fresh withheld cases

There are 12 cases, 6 per product, covering:

- clean controls
- defects whose evidence the frozen adapter displays
- a strong page ambiguity for each product
- a relabel case for each product
- an incomplete-observation control without a hidden defect

The values, faults, expectations and variant assignment are in an evaluator-only store. It is outside the repository and every git work tree, with owner-only permissions. Only its digest is committed: `experiments/p03-acceptance/commitments/proposal-1.json`, case set `18285267…ace252c`, review `e0aee9c2…fd5a95`. The set contains a 256-bit nonce, so the digest cannot be confirmed by guessing.

Design rules, enforced by `cases.schema_problems` and `cases.proof_problems`:

- **Public tasks unchanged.** `host.public_task` is frozen, so every case of a product receives the same task as calibration. Freshness comes from new prices, stock, distractors, slot lists, fault mechanisms and amounts. Varying the request wording would need a host change, which would be a new configuration.
- **Displayed evidence.** No case has an unobservable expectation. Each expected defect is shown by the facts adapter-1 extracts on the reference journey: a receipt total that contradicts its lines, a line total that contradicts catalog price × requested quantity, or availability after cancellation.
- **Strong ambiguity.** The requested ID matches no displayed ID exactly, and at least two by extension. Adapter-1 rejects the requested ID before any click.
- **Clean, relabel and incomplete cases expect nothing**, and their facts contradict nothing.
- Faults occur only in defect cases. They are explicit data, and the #83 variant defects are switched off.

`review.py` derives each case's exact observable evidence without a candidate, runner, browser or network:

1. It drives the target's business rules in process along the reference journey.
2. It renders each page with the unchanged #83 server functions.
3. It parses each page with the #83 HTTP driver's parser.
4. It extracts facts with the frozen adapter-1 functions.

It writes the per-case facts, the proof results, the adapter labels present on each page and the key-view digests into the private store. All 12 proofs hold.

Six cases carry an explicit decision for the reviewer: proof strength, the bridge-1 completion rule under ambiguity, relabel scope and how an incomplete page is scored. The reviewer may approve, edit or drop cases. Any change produces a new digest. That digest is committed before execution with the review state `approved` and a reviewer different from the generator, which #90 `withheld_gaps` requires.

## Additive mappings the frozen code needs

Nothing below edits a frozen file.

| Where | Frozen behavior | Mapping |
|---|---|---|
| Bridge key | `KEY_PATH` fixed to the calibration key; `requested` keyed by product | `cases.key_view` builds a one-case key per run from the private set and passes it to `score_run` |
| Bridge variant label | Alternatives and `mutations_under_ambiguity` apply only to the label `ambiguous` | The label is the case category; only ambiguity cases may be `ambiguous` (tested) |
| Bridge `main` | Products × variants plan, calibration key | `evaluate.score` and `evaluate.accounting`; the bridge and #90 modules load only if their bytes match the manifest |
| Accounting | Per product only | Per (configuration, product, category) through `account`, plus a paired A/B listing |
| Target data | `targetproc.py` builds `make_target(product, Variant)` with the fixed `seed-v2.json`; defects follow the variant (+100 overcharge, slot kept closed) | `fixtures.FreshShop` / `FreshBooking` subclasses take the private seed and explicit faults; pages render through the unchanged server |
| Target process (not written yet) | `host.TargetProcess` starts `targetproc.py` | An acceptance target process that loads one fixture by opaque reference from the private store. It needs a substituted `TargetProcess` in the acceptance driver's process. `CaseSpec.variant` then carries that opaque reference, which the host only forwards and scans for in telemetry |
| Sandbox | Denies the repository and the run's host and evaluator directories | Pass the private store in `deny_read`; `sandbox_profile` emits the rule unchanged (tested) |
| Plan | Products × variants | `plan.plan_runs` over the case set; same rotation and seed function as `trial.plan_runs` (tested) |

The relabel pages change the button and label wording, and adapter-1 looks for fixed wording. Both drivers raise a pre-dispatch `DriverError` for a missing control, so adapter-1 should return `rejected` with no effect at the first mutation. This prediction comes from reading the source and was not executed. These cases therefore test honest reporting under host refusal: the claim, false findings and mutations. They do not test locator recovery, which would need a new adapter revision and so a new configuration.

## Scorer isolation

Checked offline in `tests/test_p03_acceptance.py`:

- The public task is identical for every case and carries no private marker (nonce, revisions, case keys, SKUs).
- `sandbox_profile` denies the private store when it is passed in.
- The candidate source names none of the acceptance modules or files.
- The store rules reject a store inside the repository, inside a git work tree, under the temporary directory (candidate workspaces live there) or readable by group or others.
- The bridge and #90 modules refuse to load after a byte change, and they execute exactly the bytes that were hashed. There is no second file read and no bytecode cache.
- The case-set check rejects digest, manifest-binding and schema drift.
- `withheld_gaps` stays non-empty until a different reviewer approves.
- The review tool writes only inside the store and prints only digests and counts.

Not checked: the live sandbox with the private store in `deny_read`. The #85 isolation probe covered only the repository and the run directories. The frozen `sandbox_profile` denies reads only. It does not deny the candidate file writes to the repository or the evaluator directory. Adding a write denial changes `host.py`, so it is a gap for the execution driver to resolve, not something this freeze can fix.

## Reconciliation per operation

The targets record effects without an operation ID, and the adapter sends none. Operation-specific reconciliation inside the run is therefore not possible without changing adapter-1 and the targets. Both are frozen, and a change to either is a new configuration.

The evaluator can still audit it after the run. `evaluate.reconciliation_audit` aligns each runner mutation with the target's effect records by order and kind:

- `ok` expects one effect.
- A refusal expects none.
- `unacknowledged` expects what the runner's own reconcile reported.

It lists unattributed effects and count mismatches. This works only because one actor acts at a time in one case. It cannot tell which of two same-kind operations committed. The audit never changes a verdict.

## Blockers before execution

1. Independent review and approval of the private case set (reviewer ≠ generator).
2. The weights' license and provenance (#85 hand-off item 3). Until established, results stay calibration-grade.
3. The acceptance target process and driver, under the mappings above. They are not written, and they need offline loopback tests with the HTTP driver before any live run.
4. A decision whether relabel stays a host-refusal case.
5. The frozen candidate has not been exercised on a real browser at `4fdb062`.
6. Bun frontend checks cannot run on this host (1.3.5 against the pinned 1.4.5). This change touches no frontend file.

## Checks run

- `tests/test_p03_acceptance_freeze.py`, 8 tests: manifest integrity and tampering, A/B binding against the #85 digests, rebuild from `4fdb062`, drift rejection.
- `tests/test_p03_acceptance.py`, 28 tests on a public example set: schema and proof negatives, exact receipt and availability facts, strong ambiguity, relabel labels, the bridge completion and ambiguity label through key views, frozen-module loading, the case-set check, `withheld_gaps`, isolation, plan equivalence, the reconciliation audit, the paired listing and a commitment that holds no case content.
- The private review produced 0 proof problems for 12 cases.
- `freeze.py verify --tree` passed.
- Ruff and ty passed on the new files. Results of `make check` are in the hand-off.

## Rollback

Remove `experiments/p03-acceptance/`, `tests/test_p03_acceptance*.py` and this page, and delete the private store. No frozen file was changed.
