# P04 resilient replay: interruptions, interventions, preconditions and masked regressions (#121)

[Issue #121](https://github.com/passish/platform/issues/121) · [Issue #111](https://github.com/passish/platform/issues/111) · [Issue #112](https://github.com/passish/platform/issues/112) · [Issue #119](https://github.com/passish/platform/issues/119) · [Issue #120](https://github.com/passish/platform/issues/120) · [ADR 0030](adr/0030-governed-learning.md) · [Fresh-data replay](p04-replay.md) · [BC05](contexts/bc05.md)

Scope: P04, BC05, as a follow-up to the second #112 acceptance trial. It addresses four kinds of failed case from that trial: two unrecorded interruptions, two missing intervention records, three incompatible dataset preconditions and one regression masked by a relabel. Promotion, evidence roles and reviewer authority belong to #119. Clarification and dependent pauses belong to #120.

This page records an offline, deterministic experiment from one host on 2026-12-16. It is experimental evidence. It is not product code, release evidence or an independent acceptance result. No model, browser, network, account, private case, shared resource or external effect was used. The targets, fixtures and checks are public and come from one author, so the results show mechanics, not accuracy on unseen applications. Fresh independent evaluation stays with a later #112 trial.

## Summary

- The layer is additive. `experiments/p04_resilient_replay` wraps the unchanged #111 `Replayer`. The #111 files, manifests and evidence are unchanged, and the recorded #111 R1 failure stands.
- Every interaction is written to a journal as an `intent` before the target is called. A pause or an interruption still produces a stored attempt and a #111 `Run` in the replayer's own ledger. Each attempt records its outcome, stop reason, actor, delivery state, cleanup state and interventions.
- A narrow hook can allow or pause one scoped step before dispatch. If a named human approves or performs a step, that is an attributable intervention, and the passed attempt counts as `assisted`, not `autonomous`.
- Starting-record requirements are checked on fresh data before any interaction, through an evaluator-owned inspector. Fresh datasets can be provisioned independently. Discovery datasets are still refused as not fresh and are never inspected.
- After a relabel, an isolated reproduction replaces only the failed locator and keeps every assertion. When the behaviour has also changed, it exposes the regression. It runs in a separate replayer and promotes nothing.
- Result: all nine pre-set checks (RR1–RR9) passed on both targets in the single recorded measurement.

## Freeze

| Contract | Commit | Content |
| --- | --- | --- |
| `p04-resilient-replay-1` | `70fe772` | Core, evaluation adapters, scenario, harness and `protocol.json` (checks RR1–RR9), pinned by `experiments/p04_resilient_replay/freeze.json`. Before this commit, tests ran only on a generic port double. |

The first measurement on the two targets ran after `70fe772`, with `--write`, and gave the recorded `evidence/results.json`. No file in the manifest changed after the freeze. There were no harness corrections and no reruns before recording. A later change needs a new additive manifest and a new protocol id.

## Components and boundaries

| Path | Role | Target vocabulary |
| --- | --- | --- |
| `attempt.py` | `Outcome`, `Delivery`, `Cleanup`, `Completion`, `Dispatch`, `Intervention`, `Attempt`, `autonomous()` | none |
| `hook.py` | `Pending`, `Decision`, `Verdict`, scoped `Hook` | none |
| `journal.py` | Append-only `Journal`, journaling `Dispatcher` port, `Paused` | none |
| `preconditions.py` | `Requirement`, `Inspector` protocol, `unmet()` | none |
| `mapping.py` | Explicit mappers to and from the #111 `Run` and plain records | none |
| `resilient.py` | `ResilientReplayer` | none |
| `isolation.py` | `isolate`, `reproduce`, `classify` for relabel candidates | none |
| `evaluation/` | Fixture provisioning, record inspector, cancellation expectation, interruption fault double | yes; evaluator-owned |
| `scenario.py`, `run.py` | Public conditions and measurement harness | yes |

Tests check that the core modules contain no target vocabulary and import neither the targets nor any evaluation module. They also check that no module in the package imports `Gate` or `promote`.

## Interfaces

### Attempt

`ResilientReplayer(replayer).run(plan, app, request, *, hook=None, requirements=(), inspector=None, cleanup=True) -> Attempt`

| Field | Meaning |
| --- | --- |
| `outcome` | `passed`, `failed`, `inconclusive`, `refused`, `precondition_unmet`, `paused` or `interrupted` |
| `stop_reason` | The #111 reason, the pause reason, or the error type and message |
| `actor` | The automation identity, `replayer`. `actors` adds every human who decided or performed a step |
| `delivery` | `none` if nothing was dispatched. `confirmed` if every intent got a response. `unconfirmed` if an intent was sent and its response was lost |
| `cleanup` | `cleaned`, `not_needed` (nothing was dispatched), `skipped` (the caller declined, or a non-`Exception` interruption) or `failed` (the reset raised) |
| `dispatches` | Journal entries: `intent` before the call, then `returned`, `rejected` (locator error) or `lost` |
| `interventions` | `Intervention(actor, step, kind, reason)`, where `kind` is `approved` or `performed`. The automation identity cannot intervene |
| `completion` | `autonomous` only for a passed attempt with no intervention. Otherwise `assisted` or `incomplete` |
| `run` | The #111 `Run`, always present in the #111 replayer's ledger |

`delivery` says only what the replayer can know. Whether the target changed is decided separately, by the evaluator reading target records.

### Mapping to #111 runs

The #111 `Run` is reused unchanged. For outcomes #111 cannot name, `stopped_run` builds a run with a fixed status:

| Outcome | Nothing dispatched | Something dispatched |
| --- | --- | --- |
| `paused`, `interrupted` | `refused` | `inconclusive` |
| `precondition_unmet` | `refused` | n/a |

The reason is prefixed with the outcome, for example `interrupted: ConnectionError: ...`. #111 `diagnose` therefore never treats an interruption as a repairable automation failure. An `inconclusive` interrupted run also blocks reuse of its dataset for that revision, through the unchanged #111 admission. Run ids follow the #111 ledger grammar, so they stay unique within it.

`record(attempt)` returns the unchanged #111 record plus a `resilience` object. `parse_resilience(mapping)` validates that object back into typed values. It rejects unknown enum values, wrong types, an automation actor named as an intervention, and a `completion` that contradicts the interventions.

### Hook

`Hook(scope, key, steps, decide)`. `decide(Pending) -> Decision`.

- `Pending` carries the scope, procedure key and digest, step, action, locator, inputs, role and dataset. The hook can read these values but cannot change them.
- `Decision(Verdict.ALLOW)` is an autonomous allow. `Decision(Verdict.ALLOW, actor, reason, kind)` from a named human records an intervention. `Decision(Verdict.PAUSE, actor, reason)` stops before that step is dispatched.
- A hook whose scope or procedure key differs from the run is refused before any interaction.
- The hook is deliberately decoupled from the #120 pre-dispatch interface, which is still under review. That interface decides once per plan and request (`proceed`, `pause` or `refuse`). A caller could adapt it with a `decide` function that maps `pause` and `refuse` to `Verdict.PAUSE`. No such adapter is included.

### Preconditions

`Requirement(collection, minimum, where)` asks for at least `minimum` records whose fields equal `where`. The `Inspector` protocol, `inspect(dataset, role) -> Records`, is implemented by the evaluator, never by the replayer. The layer consults it only for datasets that the #111 rule treats as fresh. Any other dataset goes straight to the #111 replayer, which refuses it with its own reason. Unmet requirements stop the attempt as `precondition_unmet`, with nothing dispatched.

`evaluation.fixtures.Provisioned(target, provision)` adds starting records after a reset to an unlisted dataset. Listed discovery datasets pass through unchanged. The target B fixture adds one confirmed reservation built from that fresh dataset's own first berth and first vessel.

### Isolated reproduction

- `isolate(plan, run, session) -> Candidate | str` needs an automation-inconclusive run for that exact revision. It compares the controls on the failed step's page between the plan's release and the failed release in rediscovery evidence. It needs exactly one new label and the original label gone. It builds the candidate with the #9 `propose` contract and asserts that actions and assertions are unchanged. The `Candidate` keeps the original run and the #9 `Failure`.
- `reproduce(candidate, replayer, app, request) -> (Replayer, Run)` runs the candidate once with a new replayer. That replayer shares the knowledge and treats every dataset the main replayer has seen or used as not fresh. The main ledger is untouched.
- `classify(candidate, run, EvaluatorVerdict) -> Finding` returns `regression` only if the candidate failed at or after the original step and the independent evaluator reports `regression`. It returns `label_only` if the candidate passed and was verified. Anything else is `unresolved`.

## Results

One recorded run on 2026-12-16 under `p04-resilient-replay-1`. Each target used three discovery sessions: main, masked regression and label-only control.

| Check | A, seed library | B, harbor desk | Outcome |
| --- | --- | --- | --- |
| RR1 interruption recorded | Before and after delivery: `interrupted`, `ConnectionError`, actor `replayer`, delivery `unconfirmed`, cleanup `cleaned`, intent then `lost` at step 2. Evaluator: records unchanged, then changed | Same | passed |
| RR2 ledger and reuse | Both runs `inconclusive`, `interrupted:` reason, no repair proposal; reuse of `fresh-301` refused | Same | passed |
| RR3 interventions | Pause before step 2 with no intent for it; approval by `office-reviewer` gives `assisted`, verified; unhooked run `autonomous`, verified; only the latter is autonomous evidence | Same | passed |
| RR4 hook scope | Foreign scope and other procedure refused; 0 interactions | Same | passed |
| RR5 preconditions | Request and approve preconditions met on fresh data; both verified | Book met and verified; cancel on unprovisioned `fresh-311` `precondition_unmet` with 0 interactions; on provisioned `fresh-321` passed and verified; seeded records from that dataset only | passed |
| RR5, discovery data | `empty`, `sample` refused as not fresh for both procedures, never inspected | Same | passed |
| RR6 masked regression | `seed-library 1.3`: approve inconclusive; `diagnose`: no label change; candidate `button:Confirm loan` failed at step 2 (`expected update, observed none`); evaluator `regression` | `harbor-desk 4.6`: book inconclusive; candidate `button:Book berth` failed at step 2 (`observed reject`); evaluator `regression` | passed |
| RR7 label-only control | `seed-library 1.1`: candidate passed and verified, `label_only`; `diagnose` also proposes | `harbor-desk 4.3`: same | passed |
| RR8 interoperability | Every #111 record verified without dispute except the after-delivery interruption; every `resilience` object round-trips | Same | passed |
| RR9 determinism | Two measurements identical | | passed |

The after-delivery interruption is the case the layer cannot settle alone. The replayer reports the same `interrupted` / `unconfirmed` attempt in both cases. Only the evaluator, reading target records, sees that one request was applied. The #111 verifier marks it `disputed`, because the target received a write that the run record does not list. That is the intended signal for reconciliation.

In RR6 and RR7 the candidate is at revision 2. It never enters the main ledger and is not promoted. The original inconclusive run and its reason are kept.

## Limitations

- **One author, public conditions.** Targets, fixtures, releases and checks are public and written by one author. The results show the mechanics, not independent accuracy or a rate. The release variants for RR6 and RR7 reuse #111 labels, so they are not independent evidence.
- **Interruptions are simulated.** A fault double raises `ConnectionError` on the final submission. Real timeouts, partial responses and interruptions during reset or cleanup are not measured. A non-`Exception` interruption such as `KeyboardInterrupt` is recorded and re-raised without cleanup (contract test only). The journal is in memory, so a process crash loses it. Durable storage of intents is not implemented.
- **No automatic reconciliation.** An `unconfirmed` delivery is reported, not resolved. Deciding whether the target applied the request still needs evaluator access or an idempotent read.
- **Assisted runs in #111 terms.** The #111 `Run` cannot express assistance, so an assisted passed attempt is still a `passed` #111 run. Promotion evidence (#119) should come from `autonomous(attempts)` or the `resilience.completion` field, not from the #111 ledger alone.
- **Hook identity is caller-supplied.** Actors are named strings with no authentication or authority check. The only rule enforced is that the automation identity cannot intervene. Authority for interventions belongs with #119.
- **White-box fixtures and inspection.** Provisioning and inspection write and read the in-memory targets' private state, as the #111 recorder does. A real system would need an evaluator-owned fixture API and read model. Only target B needed provisioning. Target A's fresh data already meets its requirements.
- **Freshness mirror.** The layer copies the #111 freshness rule only to decide whether to inspect. Refusal is still decided by #111. If the #111 rule changes, the copy must change too.
- **Narrow isolation.** It needs exactly one new label on the failed step's page. Two simultaneous relabels in one procedure (#111 R8) or several new controls on the page give a reason instead of a candidate. A behavioural change without a relabel was already handled by #111 as a business failure.
- **Not measured:** the #112 private cases, the #120 interface, promotion and any production schema.

## Interface for later evaluation

- Pin `p04-resilient-replay-1` by the SHA-256 of `experiments/p04_resilient_replay/freeze.json`, together with `p04-replay-1.1` and `p04-discovery-learner-1.1`. Freeze check: `uv run --frozen python -m pytest -q tests/test_p04_resilient_replay_contracts.py -k manifest`.
- An unseen target needs its own `Requirement` entries, provisioners and evaluator expectations, written outside this package.
- Commands, from the repository root:

```sh
uv run --frozen python -m pytest -q tests/test_p04_resilient_replay_contracts.py tests/test_p04_resilient_replay.py
uv run --frozen python -m experiments.p04_resilient_replay.run
```

The second command prints RR1–RR9 and exits non-zero if the results differ from `experiments/p04_resilient_replay/evidence/results.json`.
