# P04 verified repair promotion (#119)

[Issue #119](https://github.com/passish/platform/issues/119) · [Issue #111](https://github.com/passish/platform/issues/111) · [Issue #112](https://github.com/passish/platform/issues/112) · [ADR 0030](adr/0030-governed-learning.md) · [Replay and controlled repair](p04-replay.md) · [BC05](contexts/bc05.md)

Scope: P04, BC05. Follows up the #112 trial 2 finding that the frozen #111 `Gate` promoted four tampered candidates, one of each kind per product. In two, the role recorded in the reproduction evidence had been changed after execution. In the other two, a reviewer without authority approved. This page records an offline, deterministic experiment from one host on 2026-12-16. It is experimental evidence. It is not product code, release evidence or an independent acceptance result. No model, browser, network, account, shared service or external effect was used. The targets, controls and expectations are public and written by one author.

## Summary

- `experiments/p04_promotion` adds a versioned promotion path, `p04-promotion-1`. It wraps the frozen `p04-replay-1.1` `Gate` instead of changing it. The #111 and #112 code, data, protocols and recorded trials are unchanged.
- **Reviewer authority.** A review grant names exactly one tenant, product, procedure key and reviewer. There are no wildcards and no inheritance from knowledge-owner grants. Grants are revisioned. The grant is checked when an approval is recorded and again at promotion. An approval becomes stale if its grant is revoked, or revoked and granted again.
- **Trusted evidence.** The evaluator receives an `Order` before each replay, bound to the plan's exact procedure, scope, demonstrated role, fresh dataset and decision pins. An evaluator-owned `Observer` records the role and release that the target itself reports. `attest` runs the frozen #111 `verify` checks plus order, role, release and step-conformance checks. The resulting record is stored once in an append-only ledger with a SHA-256 seal.
- **No caller flags.** `VerifiedGate.promote(proposal, current=, runs=, approval=)` has no verification parameter. It compares each submitted run with its evaluator record field by field: scope, procedure, revision, digest, role, dataset, release, decision pins and status. The record must be a verified, clean, single-write effect in the demonstrated role. The original failed run must have its own record of an automation failure for the original revision.
- **Prior checks kept.** The wrapper calls the frozen `Gate` only after its own checks pass, with flags derived from the records. The checks from #111 and 1.1 still apply: distinct ids, consumption, release, cleanup, dataset reuse, current decision pins and the #9 `promote`.
- **Atomic refusals.** A refusal from either layer leaves the ledger seals, consumed run ids and both promotion lists unchanged. The same valid evidence then promotes once.
- **Result.** All 10 pre-set checks (V1–V10) passed on both targets. As a negative control, the frozen gate accepted both #112 tamper kinds on both targets: a run role changed after execution and an ungranted reviewer.

## Freeze and deviations

| Contract | Commit | Content |
| --- | --- | --- |
| `p04-promotion-1` | `8d52978` | `evidence.py`, `authority.py`, `gate.py`, the harness `run.py` and `protocol.json` (V1–V10), pinned by `experiments/p04_promotion/freeze.json`. Before this commit, the contract tests ran only on the generic #111 port double. |
| `p04-promotion-1.1` | `1b1de7d` | Strict integer fix in `evidence.py` and `gate.py` only. The additive manifest `freeze-1.1.json` pins the unchanged `freeze.json` and `evidence/results.json` by hash. It records the new file hashes and lists the two changed files. The protocol, the criteria and the harness are unchanged. |

The measurement was run once after the freeze commit with `--write`. Its results are in `experiments/p04_promotion/evidence/results.json`.

Deviation: before the freeze, a scratch smoke script exercised an earlier draft of the core once on target A. It covered one relabel proposal, the role-altered refusal, the frozen gate accepting the same input, and one promotion. It was not recorded. The harness and protocol were not run before the freeze. After that smoke run, the gate gained the authority check at approval time and `order_for`.

### Measurement revisions

Revision 1.1 fixes a defect that an independent reproduction found with the public contract double. Python treats `True == 1` and `1.0 == 1` as equal. The 1.0 gate compared revisions only by equality, so it promoted in two cases:

- an approval whose grant revision was replaced with `True`;
- a submitted run whose revision was replaced with `float(run.revision)`.

The fixed gate requires exact `int` values, refusing `bool` and `float`, before any equality comparison. This covers:

- the approval's grant revision;
- the revision and every decision pin revision of each submitted run, of the original failed run and of each evaluator record, checked in the `Facts` mappers;
- the candidate's decision pins.

`attest` also requires the claimed revision to be an `int`. Two helpers, `strict_int` and `strict_pins`, are exported in addition to the existing names. No existing public name or signature changed.

`StrictIntegerTests` covers eight lookalike cases: `True` or `1.0` for the grant revision, a `float` or `bool` revision on a run, `float` or `bool` pin revisions on a run, and a `float` revision or pin revisions on the original failed run. Each is refused with the ledger, consumed ids and both promotion lists unchanged. The same valid evidence then promotes once. The mappers refuse the same lookalikes directly.

Recorded remeasurement: `evidence/remeasurement-1.1.json` re-ran the unchanged `p04-promotion-1` protocol in compare mode on the 1.1 implementation, after the freeze commit. It exited 0, so the regenerated results equal the original `evidence/results.json` byte for byte. V1–V10 are unchanged. Before `freeze-1.1.json` was committed, only the contract tests on the generic double had run on the fixed gate. No target run happened before that commit.

## Components and boundaries

| Path | Role | May import |
| --- | --- | --- |
| `experiments/p04_promotion/evidence.py` | `Order`, `Observer`, `attest`, `EvidenceRecord`, `Ledger`, explicit document mappers | port, `Scope`, #9 `Procedure`, frozen evaluator, `plan.digest` |
| `experiments/p04_promotion/authority.py` | `Grants` and `ReviewGrant` per (scope, procedure, reviewer) | `Scope` |
| `experiments/p04_promotion/gate.py` | `approve`, `order_for`, `Facts` mappers, `strict_int`, `strict_pins`, `VerifiedGate` around the frozen `Gate` | the above, frozen replay `plan`, `replay`, `repair` |
| `experiments/p04_promotion/run.py` | Harness on the two public targets, reusing the frozen #111 `Study` | everything above and the frozen scenario |

Tests check that:

- the core modules contain no target vocabulary or target imports;
- `evidence.py` imports neither the learner nor the replayer, apart from the pure `plan.digest`;
- the frozen files match the manifest.

### Explicit mappers

- `facts_from_run(Run) -> Facts` maps the replayer's claims, and `facts_from_record(EvidenceRecord) -> Facts` maps the evaluator's observations. Since 1.1 both refuse a revision or pin revision that is not exactly an `int`. The gate refuses and names every field that differs.
- `record_to_document` and `record_from_document` map a record to and from its JSON document, field by field.
- `record_from_document` validates the schema id and the type of every field, including integer pins and boolean checks. It refuses booleans posing as integers, swapped pairs and unknown verdicts. No dictionary is unpacked without checks.

## Results

Run on 2026-12-16 with the frozen protocol. Each target ran two studies: a promotion study and a stale-decision study, each from a fresh discovery session. The datasets are listed in `protocol.json`.

| Check | A, seed library | B, harbor desk | Outcome |
| --- | --- | --- | --- |
| V1 positive promotion, original kept | 2 of 2 procedures | 1 of 1 | Passed |
| V2 altered evidence role | 4 refused; frozen gate accepted | 4 refused; frozen gate accepted | Passed |
| V3 unauthorized reviewer | 5 refused; frozen gate accepted | 5 refused; frozen gate accepted | Passed |
| V4 cross-scope | 5 refused | 5 refused | Passed |
| V5 evidence integrity | 6 refused | 6 refused | Passed |
| V6 stale approval and reuse | 6 refused | 6 refused | Passed |
| V7 prior gate checks | 7 refused | 7 refused | Passed |
| V8 rollback | all 33 refusals unchanged state; one promotion each | same | Passed |
| V9 frozen #111 files and evidence | unchanged | | Passed |
| V10 two passes identical | | | Passed |

Notes on the controls:

- **V2.** The four controls are:
  - a run role changed after execution, on one run and on both runs;
  - an evaluator order bound to the other registered role, which gives a disputed record because the target reported the demonstrated role;
  - a stored evidence document whose role was edited, which breaks the seal.
- **V3.** The five controls are:
  - no grant;
  - a grant for another procedure;
  - the automation identity, written with a capital letter;
  - a padded name;
  - `approve` for an ungranted reviewer.

  A grant revoked after approval is counted under V6.
- **V4.** The five controls are:
  - a grant held only in another tenant;
  - a grant held only in another product;
  - a run scope changed after execution;
  - a record ordered for another tenant;
  - an approval naming another product.
- **V6 and V8.** Three refusals come from the delegated frozen layer, not from the new checks:
  - one reproduction, refused by the #9 `promote`;
  - evidence reused after promotion, refused by the consumed ids;
  - a decision corrected after the runs, refused by a stale pin.

  All three left state unchanged. Before the genuine promotion, the controls had consumed nothing and promoted nothing.
- **V1.** The promoted revision equals the locator-only candidate, one revision above the original. The original procedure, failure step and reason, failed run and assertions are kept exactly. Both evidence records show the demonstrated role: `member` and `curator` on A, `skipper` on B.

The run log in the evidence file lists the promotion study first and then the stale-decision study. Run ids restart in each study, so an id identifies a run only together with its study.

## How to reuse for fresh independent evaluation

A fresh #112 binding can use these interfaces per study without changing them. For each replay:

1. Create an `Observer(app)` and compose it as `Recorder(observer, read)`.
2. Build the order with `order_for(plan, dataset)` before the replay.
3. After cleanup, call `attest(order, run.record(), recorder.since(mark), observer.since(seen), references, expectations)`.
4. Store the record with `Ledger.append`.

Then grant reviewers with `Grants.grant(scope, procedure_key, reviewer)`, record the approval with `approve(...)`, and call `VerifiedGate(Gate(knowledge), ledger, grants).promote(...)` instead of `Gate.promote`. An unseen target still needs its own `Expectation` entries, written outside this package.

## Limitations

- **No authentication.** Reviewer names are identifiers supplied by the caller and checked against an in-memory grant registry. Nothing here authenticates a reviewer or an actor, and no production authorization is claimed.
- **Seal scope.** The seal is an integrity check inside the trusted evaluator. It detects an edited stored document and evidence that changed after review. It cannot detect an attacker who rewrites both document and seal, and nothing is persisted.
- **Evaluator trust.** The evaluator still reads private target records (white-box), as in #111. Role and release come from the synthetic target's own observation. A real system would need an audit log or a read model owned by the evaluator.
- **Post-hoc role edits only.** A replay attempted in another role is still refused at admission by the frozen replayer (#111 R5). The role controls here cover evidence altered after execution and an order bound to the wrong role.
- **Public, one-author evidence.** The controls, targets and expectations are public and written by one author. They show that the mechanics discriminate. They do not measure accuracy on unseen applications or give a reliability rate. Two reproductions is the ADR 0030 minimum, not a statistic.
- **One session, one process.** Grants, ledger and gate are per study and in-memory. Concurrency, persistence and cross-session reuse are untested.

## Reproduce

From the repository root:

```sh
uv run --frozen python -m pytest -q tests/test_p04_promotion_contracts.py tests/test_p04_promotion.py
uv run --frozen python -m experiments.p04_promotion.run
```
