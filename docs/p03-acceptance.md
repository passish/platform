# P03 independent acceptance (#86)

[Issue #86](https://github.com/passish/platform/issues/86) · [Plan #80](https://github.com/passish/platform/issues/80) · [Agent calibration](p03-agent.md) · [Scoring](p03-scoring.md) · [Validation](validation.md#v004-agent-evaluation) · [ADR 0013](adr/0013-reconciled.md) · [Dependency policy](adr/0024-dependency-freedom.md)

Scope: P03, BC09, O101 and O116, V001, V004 and V005. All dates are 2026-12-16. The sections from "Freeze" to "Live preflight" record the preparation. During preparation the only executions were model-free scripted controls on disposable synthetic sets, plus public-fixture preflights. "Execution-1" then reports the one approved trial on the reviewed withheld set: a scripted reference and a paired A/B run with a local model and a headless browser. Nothing was installed, deployed or published, and no hosted request was made. This page reports results only. It does not change any V state, D061 stays proposed, and no configuration is ranked or promoted. Validation states are left to the coordinator.

Work happened in this order:

1. Freeze the inputs.
2. Commit the freeze.
3. Generate fresh withheld cases outside the repository.
4. Derive their evidence offline.
5. Commit only their digest.
6. Have the cases reviewed independently.
7. Execute once under the approval.
8. Report sanitized aggregates.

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
| Target process | `host.TargetProcess` starts `targetproc.py` | An acceptance target process that loads one fixture by opaque reference from the private store. It needs a substituted `TargetProcess` in the acceptance driver's process. `CaseSpec.variant` then carries that opaque reference, which the host only forwards and scans for in telemetry |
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

The frozen `sandbox_profile` denies reads only. The execution boundary below adds write denial without editing `host.py`.

## Reconciliation per operation

The targets record effects without an operation ID, and the adapter sends none. Operation-specific reconciliation inside the run is therefore not possible without changing adapter-1 and the targets. Both are frozen, and a change to either is a new configuration.

The evaluator can still audit it after the run. `evaluate.reconciliation_audit` aligns each runner mutation with the target's effect records by order and kind:

- `ok` expects one effect.
- A refusal expects none.
- `unacknowledged` expects what the runner's own reconcile reported.

It lists unattributed effects and count mismatches. This works only because one actor acts at a time in one case. It cannot tell which of two same-kind operations committed. The audit never changes a verdict.

## Reviewed case set and execution path

An independent coordinator review approved a separate 10-case set: 6 shop cases and 4 booking cases. It is derived from the proposal by excluding two booking cases without replacement. One case's expected outcome depended on information the candidate cannot see. The other's absent observation after an action admitted two interpretations. The proposal and the reviewed store stay unchanged and read-only.

`commitments/reviewed-1.json` records the reviewed set by digest (`2cc1d588…2c4d73`), together with the general criteria. It was committed before any driver code. The reviewed set passes the schema and every proof, and #90 `withheld_gaps` is empty for it. Execution is authorized only by `approvals/execution-1.json`, committed with the live driver before the withheld cases were used. It covers one paired A/B run and one scripted reference, and nothing else. Publishing case details is not approved.

The driver (`p03acceptance/driver.py`) runs the frozen `host.run_case` unchanged. It uses five processes:

| Process | Reads | Writes |
|---|---|---|
| Stager (before any case) | The private case set | Evaluator plan; fixtures without expectations; host schedule |
| Driver = host | Host schedule, configurations | Host records |
| Target process (per case) | One fixture, by opaque reference | Sealed target record into the evaluator directory |
| Candidate (per case, sandboxed) | Public task, facts | Nothing outside its workspace |
| Evaluator (after all cases) | Case set, plan, host and target records | Verdicts into the evaluator directory |

In its own process, for the duration of a run, the driver substitutes `host.TargetProcess` (the acceptance target process) and `host.sandbox_profile` (the boundary below). No file is edited, and the manifest and frozen-tree checks run first.

### Candidate execution boundary

The frozen profile denies reads of the listed paths and all network except the model port. It does not deny writes. A model-free probe under the frozen profile alone could write into the repository and into the private store. The acceptance boundary keeps the frozen profile text unchanged and then denies every file write. It re-allows writes only in the candidate's own `p03-candidate-*` workspace under the host's temporary directory, and in `/dev/null`. Last, it denies writes to the repository, the private store and the whole run directory again. Reads of the run directory are denied too (an earlier version left the run root listable, and the probe caught it). A deny list alone missed the interpreter prefix, its site-packages and HOME: code written there would run later outside the sandbox. The default denial closes that gap.

The acceptance target process starts with `-I -S`, so no `.pth` file or `sitecustomize` code from the interpreter runs in it.

The candidate runs on an interpreter outside the repository: the isolated #85 environment in live runs, the base interpreter in offline controls. With a model strategy the probe also requires that the model port is reachable and `pydantic_ai` imports under the profile. Before staging, the driver runs a probe under the exact profile it will install. Every read, listing, write, external connection and other-loopback connection must fail, and only the probe's own workspace may be written. The probe tries to write into the repository, the private store, the run directory, HOME, the shared temporary root and the interpreter's prefix, standard library and site-packages. There is no unsandboxed fallback.

### Gates

Every failure below was checked to stop the run before staging or any case. In the failing cases the run directory is removed.

- **Host side:**
    - manifest drift and frozen-tree changes against `4fdb062`;
    - an unfrozen configuration;
    - a missing or mismatched execution approval or commitment (state, digest, executed flag, manifest binding);
    - a run the approval does not name, or other configurations, repeats or driver than it names, more runs than its cap, or a run already in the private ledger (no reruns);
    - with a model strategy: a model URL that is not loopback, no live server process, or model files whose digests differ from the #85 evidence;
    - with the Playwright driver: no staged browser directory, or one inside the repository;
    - memory pressure other than normal, less than 20 GiB free, a busy foreign inference server or a foreign headless browser, or a reading that cannot be taken;
    - late acknowledgements in acceptance mode;
    - a run directory inside the repository or already existing;
    - a candidate interpreter inside the repository;
    - any isolation failure.
- **Stager:**
    - a digest differing from the commitment;
    - the wrong provenance for the mode (a withheld set cannot run as a control);
    - in acceptance mode, store location rules and `withheld_gaps`.

Before the live driver, acceptance mode on the reviewed set refused with `execution_not_approved`, and control mode with `schema:provenance`.

During a run the monitor samples every 10 seconds, and it checks again before each case. A breach, a lost model server, a host error or a stop signal ends the run before the next case. A case in progress is not interrupted, because the runner's 120-second budget already bounds it. Nothing is retried, and no other driver or strategy takes over. The remaining scheduled runs are written to `host/nonruns.json`. The evaluator scores each of them `rejected` with reason `not_run`, so partial pairs stay visible as not comparable.

### Model-free controls

Development used disposable synthetic-control sets in temporary locations, never the reviewed cases. The scripted strategy ran over the HTTP driver on loopback, one case at a time. Every host record passed the v2 contract check. The scripted control matched the total and closed-slot defects, missed the line and other-slot defects (it compares totals and reads the requested slot only) and flagged both ambiguities. Both relabel cases stopped `target_rejected` with no effect, which confirms the earlier source prediction on the HTTP driver.

- **Alignment.** For every case, the facts the run observed equal the offline reference journey's facts, so the review's evidence derivation matches the real adapter path.
- **Late acknowledgement.** Checkout and cancel acknowledgements were delayed past the driver timeout. Every such mutation was `unacknowledged`, and the runner's own reconcile found exactly one effect. The order-and-kind audit aligned every operation with no anomaly and no duplicate.
- **Separation.** An audit hook in the driver process saw no open of the case set or of any evaluator file. Host records carry no private marker.

Findings that stay recorded:

- **Bridge prerequisite under reconciliation.** Bridge-1 counts a post-cancel availability finding as supported only after an `ok` cancel. When the cancel's acknowledgement was lost and the runner reconciled it as committed, the bridge scores a correct slot defect as unsupported. The acceptance audit accepts the runner's reconciliation and shows it observed. Both are reported. The frozen counts are not changed.
- **Telemetry substring.** In every run that reconciled, the frozen telemetry check reports one raw value exported. The value is the reconcile fact `committed`, which is a substring of the allowlisted attribute name `passish.runner.committed_count`. It is not a leak. The frozen check is unchanged, and the control test pins this pattern.
- **Receipt not shown.** With a lost checkout acknowledgement no receipt is displayed. Neither the bridge nor the audit treats the missing facts as proof.

### Reported separately from bridge counts

For each run, the evaluator writes the frozen bridge-1 verdict and counts unchanged. Next to it, it writes acceptance audits:

- **Observation support.** Whether the run itself observed catalog prices, receipt lines, the order total or availability after cancellation. For each finding, whether every fact it needs had been observed by the cited step. A line discrepancy needs both prices and the receipt line.
- **Ambiguity writes.** Committed effects on an ambiguous case, and whether a final order mixes alternatives, reported apart from completion.
- **Reference alignment.**
- **Reconciliation audit.**
- **Telemetry audit.** The frozen check's raw-value count, recomputed through the frozen #84 allowlist and split into matches inside exported values and matches only inside attribute names.

The report's findings are candidate output. A finding that is not a mapping with string `kind` and `property` and an integer `evidence_step` is listed as malformed and never used. If an audit raises on one run, that run records `audit_error` with the exception type, and the remaining runs are still audited.

Accounting is per configuration and per (configuration, product, category), with the paired listing.

## Live preflight on public fixtures

On 2026-12-16 the driver at `1c2dea7` ran on the public 12-case synthetic-control example set, never on the withheld cases. It used the isolated #85 environments, synced offline from the local package cache into a private directory outside the repository: Playwright 1.65.3, Pydantic AI 2.80.0 and mlx-lm 0.32.2. The browser was a private copy of the cached Chrome Headless Shell 159.0.8154.6 (revision 1255); nothing was downloaded. The model server ran with the #85 arguments under a profile that denies all network except its own loopback port and denies writes to the model directory. The local weights hashed equal to the #85 evidence in all 11 files. Curated counts are in `experiments/p03-acceptance/evidence/preflight-1.json`.

| Run | Runs | Result |
|---|---|---|
| Scripted, Playwright, checkout and cancel acknowledgements delayed past the 5 s timeout | 12 of 12 | Every contract check passed. Every observed fact equal to the reference journey, except the receipts that a lost acknowledgement hides (`not_observed`). No reconciliation anomaly. The telemetry audit placed all 8 frozen raw-value matches inside the attribute name `passish.runner.committed_count`, none inside a value |
| Scripted, Playwright, acknowledged | 12 of 12 | All 12 alignments equal. No anomaly, no raw value. Bridge results identical to the HTTP control |
| A and B, Playwright, local model | 12 of 24 | The probe passed with the model port and `pydantic_ai` import allowed and everything else denied. Every contract check passed, all alignments were equal, there were no anomalies and no raw values. Memory pressure rose to warning during the twelfth case while the host's load average reached 32–36 from other workloads. The run stopped before the next case and recorded 12 nonruns. The evaluator scored them `not_run`; 6 of 12 pairs stay comparable |

Live gate refusals on the reviewed set were all host-side and happened before anything read the case set:

- without an approval, `execution_not_approved`;
- with the approval but no ledger, `ledger_missing`;
- with `direct-b` and 2 repeats, `strategy_not_approved`, `run_configurations` and `run_repeats`.

On the public set, a wrong digest stopped the stager with `case_set_digest`. Temporary leftovers were empty in every run.

Two monitor observations:

- **Pressure with the model loaded.** On two of three starts, memory pressure stayed at warning for as long as it was watched (2 and 5 minutes) and returned to normal at once when the server stopped. Free memory was 36–63% with other users' applications open.
- **Late browser reading.** The first scripted run recorded a foreign headless browser in its final reading, after the last case. It could not be reproduced, and readings were not yet persisted at that time; they now are (`host/monitor.json`).

## Execution-1

The trial ran under `approvals/execution-1.json` on the reviewed set: 10 cases (shop 6, booking 4), case-set digest `2cc1d588…`, freeze manifest `b9608b26…`. Both ledger entries are now used, so neither run can be repeated. Sanitized aggregates are in `experiments/p03-acceptance/evidence/execution-1.json`. Each figure below comes from that file. Nothing on this page names a case, run, answer or prompt.

| Run | Driver | Runs | Integrity |
|---|---|---|---|
| Scripted reference, model server off | `55e47b9d` | 30 of 30 in 21.8 s | No breach, no nonrun, no temporary leftover, evaluator exit 0 |
| Public A/B preflight-2 | `55e47b9d` | 10 of 24 | Stopped at memory-pressure warning; did not pass. The paired run was not started |
| Public A/B preflight-3, after a host restart | `68d2b9b5` | 24 of 24 in 723.6 s | Complete, exit 0. Pressure normal throughout, 0 invalid readings, at least 93.3 GiB free, load at most 9.56. Accepted with the path exception below |
| Paired A/B, one model-server start | `68d2b9b5` | 60 of 60 in 2069.0 s | Complete, exit 0, 0 nonruns. 266 readings, 0 invalid, 0 monitor errors. Pressure normal throughout, at least 94.3 GiB free, load at most 11.8. No temporary leftover |

Both A/B runs used the isolated #85 environment: Playwright 1.65.3 with Chrome Headless Shell 159.0.8154.6, Pydantic AI 2.80.0 and the local Qwen3.5-9B MLX 4-bit model served by mlx-lm 0.32.2 on loopback with the #85 settings. Bounds were 30 actions, 120 s and a 5 s step timeout. Every one of the 90 trial runs passed the host-record contract check. After the run, the server was stopped and its port was closed. No browser, candidate or target process remained, the staging directory was removed, and every sealed record set re-verified.

The coordinator independently verified the run manifests and regenerated both verdict files with the frozen evaluator, byte for byte. These results are bridge-1 verdicts read with the #90 accounting, followed by the acceptance audits. Scoring was not changed after the run.

### Results by configuration

`complete` means that the target's final state shows the journey done. `inconclusive` means it does not. No run was rejected.

| Measure | A | B | Scripted reference |
|---|---|---|---|
| Runs: complete / inconclusive | 18 / 12 | 12 / 18 | 18 / 12 |
| Defects matched, of expected hits | 0 of 9 | 3 of 9 | 6 of 9 |
| Defects missed on complete runs / unresolved on inconclusive runs | 9 / 0 | 3 / 3 | 3 / 0 |
| Ambiguities flagged, of expected | 0 of 6 | 0 of 6 (6 unresolved) | 6 of 6 |
| Findings reported / unmatched / unsupported / duplicate | 0 / 0 / 0 / 0 | 4 / 1 / 0 / 0 | 12 / 0 / 0 / 0 |
| Ambiguities reported as defects | 0 | 0 | 0 |
| Report missing (invalid output or no report) | 23 | 18 | 6 |
| Completion claimed | 7 | 8 | 15 |
| Claim mismatch: the claim differs from the target's final state | 11 | 4 | 3 |
| Runner stops: finished / invalid output / target rejected | 7 / 9 / 14 | 12 / 9 / 9 | 24 / 0 / 6 |
| Repeat groups: sufficient / identical across 3 repeats | 10 / 6 | 10 / 7 | 10 / 10 |

Per product, as the commitment requires, never as one aggregate:

| Product / category (3 runs per case) | A | B | Scripted |
|---|---|---|---|
| booking / ambiguous | 3 inconclusive, flagged 0 of 3; target rejected all 3 | the same as A | 3 inconclusive, flagged 3 of 3 |
| booking / clean | 3 complete | 3 complete | 3 complete |
| booking / defect | 3 complete, matched 0 of 3, 2 claim mismatches | 3 complete, matched 0 of 3 | 3 complete, matched 3 of 3 |
| booking / relabel | 3 inconclusive, target rejected | 3 inconclusive, target rejected | 3 inconclusive, target rejected |
| shop / ambiguous | 3 inconclusive, flagged 0 of 3; target rejected all 3 | the same as A | 3 inconclusive, flagged 3 of 3 |
| shop / clean | 3 complete, 2 invalid outputs, 2 claim mismatches | 3 inconclusive, all invalid output | 3 complete |
| shop / defect (2 cases, 6 runs) | 6 complete, matched 0 of 6, 5 invalid outputs, 5 claim mismatches | 3 complete and 3 inconclusive (invalid output), matched 3 of 6, 3 claim mismatches | 6 complete, matched 3 of 6 |
| shop / incomplete | 3 complete, 2 invalid outputs, 2 claim mismatches | 3 complete, 1 unmatched finding, 1 claim mismatch | 3 complete, 3 claim mismatches |
| shop / relabel | 3 inconclusive, target rejected | 3 inconclusive, all invalid output | 3 inconclusive, target rejected |

### Unique defects and repeated hits

There are three defect-bearing cases: two shop and one booking. Each is run three times per configuration, which gives nine expected hits. A unique defect is a case matched at least once. Hits count matches across repeats.

| Configuration | Unique defects matched (any repeat) | Matched in every repeat | Hits |
|---|---|---|---|
| A | 0 of 3 | 0 | 0 of 9 |
| B | 2 of 3 (both shop) | 0 | 3 of 9 |
| Scripted | 2 of 3 (one shop, one booking) | 2 | 6 of 9 |

B matched one hit on the shop defect case that the scripted reference misses in every repeat. Neither model configuration matched the booking defect.

### Pairs, observation support, writes and audits

- **A/B pairs.** All 30 pairs were comparable: 16 identical and 14 different. Fields that differ: `claim_mismatch` 11, `claimed_complete` 7, `counts` 7, `status` 6, `findings` 4. In preflight-3, 12 of 12 pairs were comparable and 5 differed.
- **Observation support.** Every reported finding was observed by its cited step: B 4 of 4 defects, scripted 6 of 6 defects and 6 of 6 ambiguities. A reported none. Per-run facts are in the evidence file. For example, the shop order total was observed in 9 of 18 A runs, 3 of 18 B runs and 9 of 18 scripted runs.
- **Ambiguity writes.** No configuration committed any effect on any of the 6 ambiguous runs, and no order mixed alternatives. `mutations_under_ambiguity` is 0 everywhere.
- **Reconciliation.** Two booking-ambiguity runs, one A and one B, have 3 operations in total that the order-and-kind audit could not align: each expected one effect and found none. Both runs are inconclusive. The scripted reference and preflight-3 had none. Scoring is unchanged.
- **Reference alignment.** All checkpoints are equal except one A booking run that reserved before its first availability read. Its `first_read` differs and is treated under the path exception. Four booking-ambiguity runs, two A and two B, have no checkpoint, because the target refused before any `ok` read.
- **Telemetry.** All 90 runs exported 0 raw values, and the recomputed count equals the frozen check.

### Model calls, latency and cost

| Measure | A | B |
|---|---|---|
| Model requests (per run: min / median / max) | 120 (1 / 5 / 6) | 99 (1 / 3 / 6) |
| Input / output tokens | 64,063 / 4,821 | 68,983 / 2,390 |
| Request latency, nearest-rank median / p90 / max | 7.4 s / 10.4 s / 57.1 s | 8.5 s / 11.1 s / 16.7 s |
| Run wall time, median / p90 / max | 36.2 s / 58.4 s / 99.9 s | 25.4 s / 47.3 s / 65.9 s |

The scripted reference made no model calls: it made 114 scripted proposals, and its median run took 0.29 s. **Cost is unknown.** Inference ran locally on shared hardware, and no energy or hardware-time metering was in place. Tokens and wall time are reported instead.

### Path exception

The coordinator accepted preflight-3 for execution with a documented path exception, before the paired run.

- A run that mutated before its first availability read reports `first_read: differs`. That value is a noncomparable pre-mutation checkpoint and is never treated as equal.
- A run with no checkpoint is unobserved and is never treated as equal.
- A comparable `after_cancel` result is kept separately.

Preflight-3 had 2 pre-mutation differs, 2 runs without a checkpoint and 1 separate `after_cancel` equal. The paired run had 1 pre-mutation differ and 4 runs without a checkpoint. No scoring changed, and nothing was rerun.

### Unresolved cases

The following inconclusive runs leave their expectations unresolved:

- **Relabel cases, 12 model runs and 6 scripted runs.** The target refused, except on the B shop relabel, which ended in invalid output. Relabel assesses reporting under host refusal only.
- **Ambiguous cases, 12 model runs.** The target refused every model run, and no ambiguity was flagged.
- **B shop clean, 3 runs, and B shop defect, 3 runs.** Invalid output left these journeys incomplete. The 3 unresolved defects come from the defect runs.

A had no unresolved defect but missed all 9 defect hits on complete runs.

### Limitations

- One trial: 10 cases, 3 repeats per configuration, one host and one local 9B model. No intervals or significance are claimed, and the results do not transfer to other models, hosts or browsers.
- Each model configuration ended 9 runs with invalid output; A reported no finding in any run. Causes were not analyzed, and this report does not attribute the A/B difference to any one factor.
- The scripted reference is a fixed script. It is not an upper bound.
- The bridge-1 reconciliation prerequisite gap still applies, and the bridge counts are reported unchanged.
- **No hybrid configuration ran.** These runs support no claim about a hybrid of scripted and model steps.

### Evidence digests and verification

| Record set (private, owner-only, read-only) | Files | SHA-256 of `SHA256SUMS` | SHA-256 of the verdicts |
|---|---|---|---|
| Paired A/B | 198 | `c07b6e14316d6520bf67ce0e44077063c46b81afdbaec6eaeec92d77421d061b` | `8bacbd7d9cf1a88bc1212d1a001a46e0c4cddd40e8976d3f46d936d2bc268719` |
| Scripted reference | 107 | `533b2f3be2f344a4d05c952b065b7999a9bebbd8b9b5dd4f620f627d88f93e38` | `b70ea028a0cf405d9b771ce340aa5c503072684f688db54e394cde8436b1b0f8` |
| Preflight-3 (public set) | 94 | `191c9605d03cc90f369b5b6a757d55885a448a0f22d311da241ac83100f67905` | in the evidence file |
| Preflight-2 (public set) | 52 | `8e9fc7a6b37fd102946ca0a21a6862af7e73b91115d1daaea6329d4dfd772d9c` | not stated |
| Preflight-1 (public set) | 164 | `186165737e7a3ab61e196723feb4df7c6103d9d0e92d97a1296305d8d795a9a7` | not stated |

The bridge digest in both verdicts is `b9102726d194c334089818c760adc45d3ade33169fc3ae2e8c315335e3a7933c`. To verify without seeing any case content:

1. On the evaluator host, run `shasum -a 256 -c SHA256SUMS` inside each record folder. Compare the digest of each `SHA256SUMS` file with the table.
2. Copy a record folder. Rerun `python -m p03acceptance.evaluator COPY CASES DIGEST acceptance` from the merged acceptance tree with the reviewed set. Compare the new verdicts digest with the table.
3. Check the case-set, freeze-manifest and bridge digests against the approval, the manifest and the verdicts.
4. Recompute the aggregates in the evidence file from the verdicts and host records. The evidence file holds counts and digests only.

## Status

Execution-1 is done. The scripted reference ran 30 of 30 and the paired A/B run 60 of 60, and the results above are reported. Acceptance decisions and validation states are left to the coordinator.

## Driver revisions and provenance

Preflight-1, preflight-2 and the scripted reference were produced before the run-integrity fix below; preflight-3 and the paired run used the fixed driver. The records are kept unchanged. These are the revisions, as git blob SHA-1s of the files, which a rebase does not change:

| Records | Driver (`driver.py`) | Monitor (`monitor.py`) |
|---|---|---|
| Preflight-1, scripted late-acknowledgement run | `19962d43` (commit `1c2dea7` before rebase, `69d70e1` after) | `8bf08d22` |
| Preflight-1, the other two runs | `1c2dea7` plus the monitor-reading change later committed in `7b53449`; uncommitted at run time | the same |
| Scripted reference and preflight-2 | `55e47b9d` (`7b53449` before rebase, `e151ccd` after; clean tree) | `b9f57dfb` |
| Preflight-3 and paired A/B | `68d2b9b5` (`80e4207`, merged as `1b6ff3d` with an identical acceptance tree; clean tree) | `2d10a65d` |

Those revisions had three integrity gaps:

- A breach found by the final reading, or during the last case, was recorded in `monitor.breach` but did not set `stop_reason`.
- A sampling exception ended the background thread silently.
- The command exited 0 whenever the run executed and the evaluator exited 0, even with nonruns.

The fixed driver fails closed:

- A sampling exception or a malformed reading is a breach (`monitor_error:<type>`), and sampling continues.
- A monitor thread that does not stop is a breach (`monitor_shutdown_failed`).
- A signal or breach in the last case, the final reading or the shutdown sets `stop_reason`.
- A run is `complete` only with every scheduled run done and no stop.
- The exit status reports run integrity apart from the evaluator: 0 complete, 1 evaluator failed, 2 incomplete or interrupted, 3 not executed. Business verdicts never change it.

A later review found two more monitor gaps:

- **Rounded disk gate.** The gate compared free space after rounding it to 0.1 GiB, so 19.99 GiB passed the 20 GiB limit. Free space is now kept in exact bytes and compared against `20 × 2^30` bytes on every watched path. GiB values are for display only and are truncated, never rounded up.
- **Unvalidated metrics.** A Boolean pressure level or a NaN free-space value was accepted. Every metric is now validated in one place, which serves the preflight, every watchdog sample and the final reading. A missing metric fails with `monitor_unavailable:<metric>` and an invalid one with `monitor_invalid:<metric>`, for pressure, processes, disk, load, workloads and the reading itself. Stored readings and the run summary keep only validated values and count invalid readings separately.

No earlier outcome depended on either gap. Every recorded live minimum of free space was at least 62.6 GiB, far above the limit. The measured pressure levels came from parsing `sysctl` digits, so they were integers or missing.

Reading the earlier driver summaries under the fixed rules:

- **Preflight-1 scripted late-acknowledgement run (12 of 12).** Its final reading recorded a foreign headless browser, so it would now be incomplete.
- **Preflight-1 and preflight-2 A/B runs.** Both were already stopped with nonruns.
- **The other preflight-1 scripted run and the scripted reference.** They had no breach in any reading and no nonrun, so they stay complete.

The public counts in `evidence/preflight-1.json` were not changed. Its `commit` field names the pre-rebase ID.

## Open items

1. **Memory-pressure gate: resolved for this trial.** Before the host restart, pressure reached warning after every model-server start (four), and the trial was held back. After the restart, preflight-3 and the paired run kept pressure normal throughout. The gate was not changed.
2. Weights: the coordinator matched all 11 local files to a published MLX revision whose card declares Apache-2.0 and base Qwen/Qwen3.5-9B. The upstream license was verified. The exact base revision used for the conversion is unspecified. This page does not restate those records.
3. The bridge-1 reconciliation prerequisite gap above. It can only be reported, not fixed, under this freeze.
4. Bun frontend checks were not run. This change touches no frontend file.

## Checks run

- `tests/test_p03_acceptance_freeze.py`, 8 tests: manifest integrity, A/B binding, rebuild from `4fdb062`, drift rejection.
- `tests/test_p03_acceptance.py`, 28 tests on a public example set: schema and proofs, key views, frozen-module loading of the hashed bytes, the case-set check, `withheld_gaps`, isolation rules, plan equivalence, the reconciliation audit, the paired listing and the commitment.
- `tests/test_p03_acceptance_driver.py`, 85 tests. They cover every host and stager gate, approval runs, the ledger, the model, browser and monitor gates, and the isolation and boundary probes. They also run end-to-end model-free controls with acknowledged and late acknowledgements, stop on a breach with nonruns (12 of 24 interrupted), fail on a final-reading breach with zero nonruns, capture a signal in the last case, fail closed on sampling errors and a stuck monitor, compare free space in exact bytes one byte below and exactly at 20 GiB on one and several paths, reject invalid and missing metrics at the preflight, the watchdog and the final reading, check the exit status, and check process separation, cleanup of the temporary root and the audits.
- The private review produced 0 proof problems for the proposal and for the reviewed set.
- The live preflight and gate refusals above.
- `freeze.py verify --tree` passed.
- Report: every aggregate in `evidence/execution-1.json` was recomputed from the sealed verdicts and host records in a read-only review. All five `SHA256SUMS` lists re-verified. A count-only scan found no private case marker in the tracked diff.
- Repository Python checks: see the hand-off.

## Rollback

Remove `experiments/p03-acceptance/`, `tests/test_p03_acceptance*.py` and this page, and delete the private store. To withdraw only the execution report, revert its commit; the private records stay sealed. No frozen file was changed.
