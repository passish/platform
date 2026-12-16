# P04 fresh-data replay and governed repair (#111)

[Issue #111](https://github.com/passish/platform/issues/111) · [Issue #110](https://github.com/passish/platform/issues/110) · [Issue #112](https://github.com/passish/platform/issues/112) · [ADR 0030](adr/0030-governed-learning.md) · [Bounded discovery](p04-discovery.md) · [BC04](contexts/bc04.md) · [BC05](contexts/bc05.md) · [O021–O028](requirements/o021-o028.md)

Scope: P04, BC04/BC05, building on the #110 learner and the #9 procedure contract. Covers [O026](requirements/o021-o028.md#o026) and [O028](requirements/o021-o028.md#o028), and reports the maturity dimensions of [O023](requirements/o021-o028.md#o023) and [O027](requirements/o021-o028.md#o027) separately. The validation of V006 is untested.

This page records an offline, deterministic experiment from one host on 2026-12-16. It is experimental evidence. It is not product code, an agent benchmark or release evidence. No model, browser, network, account, shared service or external effect was used. The targets and expectations are public, so the results do not measure performance on unseen applications. That is the job of #112.

## Summary

- Procedures come from `Session.drafts()` of the frozen #110 learner (`p04-discovery-learner-1.1`). They map onto the #9 `Procedure` through `to_procedure`. The learner and the #9 contract were not changed.
- Replay uses only visible inputs. Row locators become positional slots and are bound from the rows visible on fresh data. Demonstrated values stay examples. Approved decisions become constraints pinned to the decision revision that was read.
- Replay refuses before touching the target when the scope, role, dataset freshness or a pinned decision is wrong, or when a value would violate an approved decision. Every original step postcondition is checked. A deviation counts as `failed` (a business result). A locator or binding that does not resolve counts as `inconclusive` (an automation problem).
- A repair is proposed only for an automation failure. It also needs a label change for that step's action, seen by rediscovery on the same release. Only the failed locator changes. Promotion needs two distinct fresh reproductions verified by the independent evaluator and an explicit review of that exact revision. The original failure is kept.
- The independent evaluator reads target records through a recorder that the replayer cannot see. It checks the actual effect, single writes, cleanup, freshness and whether the run record matches what was really sent.
- Measurement revision 1.1 fixed a promotion-gate defect found by an independent reproduction. Re-running the unchanged protocol on the fixed implementation gave byte-identical results (see [measurement revisions](#measurement-revisions)).
- Result: 8 of 9 pre-set checks passed. R1 failed on one sub-condition. Its frozen wording required bound row labels to differ from the demonstrated labels. Target A labels loan rows by position, so a fresh replay legitimately bound `Loan 1` again. That replay was positional, passed and was verified. The failure is kept in the evidence.

## Freeze and deviations

| Contract | Commit | Content |
| --- | --- | --- |
| `p04-replay-1` | `032b92f` | Plan, replay, repair gate, maturity, evaluator, scenario, harness and `protocol.json` (checks R1–R9). A hash manifest (`experiments/p04_replay/freeze.json`) pins them. Contract tests used a generic port double only. |
| `p04-replay-1.1` | `0b5197a` | Gate fix in `repair.py` only. The additive manifest `freeze-1.1.json` pins the unchanged `freeze.json` and `evidence/results.json` by hash. It records the new file hashes and lists `repair.py` as the only change. The protocol and the criteria are unchanged. |

The first run on the two targets came after `032b92f`, and its results stay unchanged as a historical record. The R1 wording is not amended. A corrected sub-condition (bound by position, not by differing label) would need a new protocol id and a new run.

### Measurement revisions

Revision 1.1 fixes a defect that an independent reproduction found on the public double. A candidate was promoted with one run submitted twice. The second copy reused the first run's id, so the review and the verification map named that run twice, and the gate counted one verification as two. The fixed gate:

- requires distinct, nonblank run ids;
- rejects the original failed run's id as evidence;
- rejects a review that lists a run more than once;
- requires each run's decision pins to equal the candidate's pins exactly, with no pin missing or added;
- requires those pins to still match current knowledge;
- trims the reviewer name and compares it, case-folded, with the automation identity.

A refused attempt consumes no runs and records no promotion.

The regression tests in `GateHardeningTests` were run on both gates. On the `p04-replay-1` gate, six of the eight forged cases were promoted: a duplicate id, a blank id, the original failure id, a missing pin, an extra pin and a padded automation reviewer. Only a repeated review id and a decision changed after the runs were already refused. Genuine evidence presented after a forged attempt then failed, because the forged attempt had already promoted. On the 1.1 gate all eight cases are refused, and genuine evidence then promotes.

Recorded remeasurement: `evidence/remeasurement-1.1.json` re-ran the unchanged `p04-replay-1` protocol on the 1.1 implementation. It exited 0, and its results hash equals that of the original `evidence/results.json`. R1 is still failed.

Deviation: before `freeze-1.1.json` was committed, the focused tests and one compare-mode harness run had already executed the measurement on the fixed gate. Those runs were not recorded. They gave the same results as the recorded remeasurement, which ran after the freeze commit.

## Components and boundaries

| Path | Role | May import |
| --- | --- | --- |
| `experiments/p04_replay/plan.py` | Parameterize a draft: slots, pinned constraints, procedure digest | learner, knowledge, port, #9 contract |
| `experiments/p04_replay/replay.py` | Admission, binding, step postconditions, cleanup, run ledger | plan, learner `effect`, limits, port |
| `experiments/p04_replay/repair.py` | `diagnose` (locator-only proposals) and the promotion `Gate` | plan, replay, #9 `Failure`/`propose`/`promote` |
| `experiments/p04_replay/maturity.py` | Six separate maturity dimensions | plan, replay, learner `Maturity` |
| `experiments/p04_replay/evaluation/` | Recorder, record-level expectations, verifier, fault double | port and itself only |
| `experiments/p04_replay/scenario.py`, `run.py` | Visible inputs, release variants and the measurement harness | everything above and the targets |

Tests enforce these boundaries with an AST import check. A vocabulary check confirms that the four core modules contain no target terms.

## Parameterization

| Draft element | Plan slot | Bound on fresh data by |
| --- | --- | --- |
| Row locator, for example `row:Amber Tomato` | `{row-<step>}` with the demonstrated ordinal | the row at that position on the visible page, or an explicit override that must be visible |
| Choice field | `s<step>.<name>` with the demonstrated option ordinal | the option at that position in the visible field |
| Number field | `s<step>.<name>` with the demonstrated value | `demonstrated` policy: the example value. `boundary` policy: the approved bound |
| Text field | `s<step>.<name>` | the example value plus the dataset name |

The procedure step keeps `row:{row-<step>}` as its locator, so its digest never contains demonstration data. The demonstration dataset and ordinals come from matching `Session.evidence()` against the draft (see [discovery defects](#discovery-defects-reported-not-fixed)).

A constraint records the subject, the decision revision read, the bound and the value. A subject with no approval is pinned at revision 0. Replay compares the pinned constraint with the current decision before acting, so a late correction makes the plan stale.

## Replay, cleanup and evaluation

- **Admission:** the request scope must equal the procedure scope and the knowledge scope. The role must be the demonstrated role and registered. The dataset must be absent from the target profile and from all discovery evidence, and must not have been used for the same revision. Overrides must name known slots. Every number must satisfy its pinned constraint.
- **Execution:** reset, then per step bind, act, classify the visible effect, and compare it with the original `"<effect>|<destination>"` postcondition. The action budget equals the step count, so retries are impossible.
- **Cleanup:** reset the dataset the run used. Refused runs touch nothing.
- **Evaluator:** a `Recorder` wraps the port and copies the target's in-memory records before and after every call (white-box oracle access). `verify(record, events, references)` returns `verified`, `regression`, `automation`, `refused` or `disputed`, with separate checks:
  - `consistent`: the record matches the recorder log.
  - `fresh`: the starting records differ from every listed dataset.
  - `cleanup`: the final reset restored the starting records.
  - `single_write`: no more records were created than expected.
  - `effect`: target records changed exactly as the expectation requires, using the values actually sent.
- `distinct(...)` requires different starting records across reproductions.

## Results

Run on 2026-12-16 with the frozen protocol. Each target ran in five studies, each from a fresh discovery session: main, regression, stale decision, admission and controls.

| Check | A, seed library | B, harbor desk | Outcome |
| --- | --- | --- | --- |
| R1 baseline reproduction (fresh-101 demonstrated, fresh-202 boundary) | 4 of 4 runs passed and verified, distinct starts; approve bound `Loan 1` both times | 2 of 2 passed and verified; rows `A-33`, `B-26`, vessels re-bound | **failed** (A, label sub-condition) |
| R2 changed labels | 2 procedures inconclusive on 1.1, no write; 2 locator-only proposals; 4 of 4 candidate runs verified; both promoted to revision 2 | 1 procedure inconclusive on 4.3; 1 proposal; 2 of 2 verified; promoted | passed |
| R3 genuine regression | approve `failed` on 1.2, evaluator `regression`, no label change, no proposal; request unaffected | book `failed` on 4.4 (minimum 4), evaluator `regression`, no proposal | passed |
| R4 governance refusals | 8 of 8 refused | 8 of 8 refused | passed |
| R5 admission refusals | 6 of 6 refused, evaluator `refused` | 6 of 6 refused | passed |
| R6 evaluator controls | 4 of 4 detected | 4 of 4 detected | passed |
| R7 separate maturity | 9 snapshots | 5 snapshots | passed |
| R8 two relabels in one procedure | — | first candidate refused; second candidate verified twice and still refused as stale | passed (limitation) |
| R9 determinism | identical | identical | passed |

Across the 47 runs, the evaluator agreed with the replayer on every run except four. Those four were the two deliberate faults on each target (double delivery and skipped cleanup), and the evaluator marked all of them `disputed`.

- **Refusal reasons (R4):** no approving review; a review naming another revision; one reproduction; pre-repair runs (another digest); an unverified run; runs already consumed; a stale current revision; and, after a late correction, `read revision 1, current 2`.
- **Admission reasons (R5):** `empty` and `sample` are not fresh; a reused fresh dataset; the other role; another tenant scope; `packets 4` against approved `max 3` and `nights 1` against approved `min 2`.
- **Two relabels (R8):** with both `Reserve berth` and `Confirm reservation` renamed, the first candidate fails at the second relabelled step. A second proposal from that candidate gives revision 3, which reproduces on two fresh datasets. #9 `promote` still refuses it, because the current procedure is revision 1, not the unpromoted revision 2. Two independent relabels therefore cannot become one reviewed change under the current contract.

### Maturity (O023, O027)

Values for A's request procedure. A's approve procedure and B's book procedure show the same pattern, and both add a regression phase.

| Phase | Discovery | Understanding | Reproducibility | Automation | Verification | Freshness |
| --- | --- | --- | --- | --- | --- | --- |
| Baseline 1.0 | observed | described | reproduced on 2 fresh datasets | replayable | verified | fresh |
| Relabel 1.1, before repair | observed | described | none | broken | unverified (automation) | stale |
| Candidate 1.1 | observed | described | reproduced on 2 fresh datasets | candidate | verified | fresh |
| Promoted 1.1 | observed | described | reproduced on 2 fresh datasets | promoted | verified | fresh |
| Approve, regression 1.2 | observed | described | none | replayable | failed (regression confirmed) | none |

Discovery and understanding come from the learner's report for the procedure's final action, on the learner's latest explored release. The other four dimensions come from replay runs and evaluator verdicts on the named release.

## Negative controls

- **Duplicate delivery:** a fault double delivers the final submission twice from the same page. The replayer reports `passed`. The evaluator reports `disputed` with `single_write=false`.
- **Skipped cleanup:** the evaluator reports `cleanup=false` when the dataset was not reset.
- **Tampered record:** a run record claiming a row the target never received is `disputed` with `consistent=false`.
- **Hardcoded demonstration value:** forcing the demonstrated row label on fresh data is `inconclusive` (automation), because that label is not visible.
- **Not a repair:** business failures and regressions get no proposal, even after rediscovery.

## Discovery defects (reported, not fixed)

These were found while building on the frozen learner. They are reported to the owner and were not changed here.

1. An uncontested explanation cannot be approved. `Knowledge.answer` needs a question, and a question opens only when explanations disagree. A single supported explanation therefore never becomes a decision, and its bound assertion stays blocked. This was seen with the contract double. The scenario uses disagreeing explanations on both targets.
2. `ProcedureDraft` omits the demonstration dataset and the visible context of each step: row position and field options. Replay recovers them by matching `Session.evidence()` on role, release, path and locator. That is fragile if two demonstrations share a prefix.
3. `to_procedure` keeps demonstrated row labels as fixed locators, for example `row:Amber Tomato`. The procedure that #111 replays and repairs therefore differs from the `to_procedure` output in its row steps.
4. `Session.failures` from re-run demonstrations use the new demonstration index (for example 2 and 3), not the original draft's index. Replay keeps its own failed runs instead.
5. `Session.maturity().reproducibility` counts exploration datasets, so it can report `repeated` without any replay. Replay reports its own reproducibility.

## Interface for #112 independent evaluation

- Pin `p04-discovery-learner-1.1` and `p04-replay-1.1` by their manifest hashes before unseen runs. Freeze check: `uv run --frozen python -m pytest -q tests/test_p04_replay_contracts.py -k "manifest or historical"` must pass. It checks every file against `experiments/p04_replay/freeze-1.1.json`, and it checks that the original `freeze.json` and `evidence/results.json` still match their pinned hashes. Record the SHA-256 of `freeze-1.1.json` with the #112 run. A later change needs a new additive manifest; neither existing manifest may be edited.
- `plan(session, draft, scope) -> Plan` builds a plan. `Replayer(knowledge, seen).run(plan, app, Request(scope, role, dataset, policy, overrides)) -> Run` replays it, and `Replayer.cleanup(app, run)` cleans up.
- `diagnose(plan, run, session) -> Proposal | str` proposes a repair or says why it cannot. `Gate(knowledge).promote(proposal, current=, runs=, verified=, review=Review(...))` promotes it or raises a `ValueError` naming the rule. Runs are identified by their id. The gate trusts that a `Run` came from a `Replayer` and checks only its content, so #112 should construct runs only through `Replayer.run`.
- `measure(session, plan, runs, verdicts, release, stage) -> Maturity` reports maturity.
- `Recorder(app, read)` wraps an application. `read` returns that application's records. `verify(run.record(), recorder.since(mark), recorder.references(), expectations) -> Verification` checks a run, and `distinct(verifications)` checks the starts.
- An unseen target needs its own `Expectation(action, creates, check)` entries, written outside this package. The default `EXPECTATIONS` covers only the two public targets.
- Commands:
  - `uv run --frozen python -m pytest -q tests/test_p04_replay_contracts.py` runs the interface contracts on the generic double.
  - `uv run --frozen python -m pytest -q tests/test_p04_replay.py` re-runs the measurement and compares it with the evidence.
  - `uv run --frozen python -m experiments.p04_replay.run` prints R1–R9 and exits non-zero if the results differ from `experiments/p04_replay/evidence/results.json`.

## Limitations

- The targets, expectations, scenario and harness come from one author and are public. They demonstrate mechanics, not independent accuracy or a reliability rate. Two reproductions is the ADR 0030 minimum, not a statistic.
- Row binding is positional. It assumes the order of visible rows carries the demonstrated intent. A procedure that depends on a row's content, such as "the loan for this variety", would need a content-based selector.
- Freshness is checked against listed datasets and discovery evidence. It does not show that fresh data is drawn from the distribution a real user would meet.
- The evaluator reads private target records. That works only for in-memory synthetic targets. A real system would need audit logs or a read model owned by the evaluator.
- Cleanup means resetting a resettable target. Compensating actions, partial failures and shared state are untested.
- Data preconditions are not modelled. For example, target B's fresh data has no reservations, so a cancel procedure would be inconclusive there. No such procedure was demonstrated.
- Review is a caller-supplied name. There is no authentication, persistence, concurrency or tenant isolation beyond the `Scope` value. Approval authority comes from the learner's grant model.
- Maturity uses qualitative labels. No L0–L6 summary is derived.

## Reproduce

From the repository root:

```sh
uv run --frozen python -m pytest -q tests/test_p04_replay_contracts.py tests/test_p04_replay.py
uv run --frozen python -m experiments.p04_replay.run
```
