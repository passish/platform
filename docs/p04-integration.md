# P04 integration: clarification, resilient replay and verified promotion

[Issue #119](https://github.com/passish/platform/issues/119) · [Issue #120](https://github.com/passish/platform/issues/120) · [Issue #121](https://github.com/passish/platform/issues/121) · [Issue #111](https://github.com/passish/platform/issues/111) · [ADR 0030](adr/0030-governed-learning.md) · [Clarification](p04-clarification.md) · [Resilient replay](p04-resilient-replay.md) · [Verified promotion](p04-promotion.md) · [BC05](contexts/bc05.md)

Scope: P04, BC03 to BC05. This page describes a small typed composition of three experimental layers and the public synthetic tests that exercise it. It is experimental code. It is not product code, release evidence or an acceptance result. No model, browser, network, account, private case, shared resource or external effect was used. Nothing is scored, and no withheld data was read.

## Summary

- `experiments/p04_integration` composes three existing layers without changing them:
  - #120 `Clarifications.decide`;
  - #121 `ResilientReplayer`;
  - #119 `attest`, `Ledger`, `approve` and `VerifiedGate`.
- #120 decides first. On `pause` or `refuse` nothing reaches the target: no reset, no action, no reference read, no attempt, no run and no evidence.
- A #111 `Run` cannot say that a pass was assisted, and #119 compares run facts only. Each #121 attempt is therefore bound, in an evaluator-owned `AttemptBook`, to the following:
  - the exact run;
  - the evidence seal;
  - the #120 decision;
  - a check that the replayer journal matches the evaluator's recorder.
- Promotion and approval admit only reproductions that are verified, autonomous, confirmed and cleaned. The original failure must be an unassisted automation failure that the evaluator confirmed, and it is kept unchanged.
- On both public targets, 9 end-to-end controls per product pass (18 tests). There are also 12 target-free contract tests. These public tests preceded the combined freeze and do not count toward independent acceptance.

## Data flow

```mermaid
flowchart LR
  P[Plan and request] --> C{"#120 decide"}
  C -- pause or refuse --> H[Held: no target interaction]
  C -- proceed --> E["Evaluator: Observer, Recorder, Order"]
  E --> R["#121 ResilientReplayer"]
  R --> A[Attempt with #111 Run]
  A --> V["#119 attest and seal in Ledger"]
  V --> B[AttemptBook: bind attempt, run, seal, decision]
  B --> G{"IntegratedGate: admit, re-decide"}
  G -- admitted --> VG["#119 VerifiedGate and frozen #111 Gate"]
```

The replayer receives only the evaluator's wrapped port. It never sees the ledger or the attempt book.

## Public API for an independent evaluator

All names are in `experiments/p04_integration`. The core modules contain no target vocabulary and import no target, scenario or harness module. A test enforces this.

### `pipeline.py`

```python
@dataclass(slots=True)
class Pipeline:
    clarifications: PreReplay  # #120, e.g. Clarifications
    layer: ResilientReplayer  # #121, wrapping the frozen #111 Replayer
    ledger: Ledger  # #119 evaluator ledger
    book: AttemptBook
    expectations: Mapping[str, Expectation] = EXPECTATIONS

    def execute(
        self, plan, app, request, *, read, hook=None, requirements=(), inspector=None, wrap=None
    ) -> Held | Executed: ...
```

- `read` is the evaluator's white-box reader of target records. It is the same reader the #111 recorder uses.
- `Held(decision)` is returned when #120 does not give `proceed`.
- `Executed(decision, attempt, evidence, record)` contains:
  - the #121 attempt;
  - the #119 `EvidenceRecord`, attested from the evaluator's `Observer` and `Recorder` against `order_for(plan, dataset)` fixed before the replay;
  - the bound `AttemptRecord`.
- The attempt is bound before the evidence is sealed. A binding mismatch therefore raises before the ledger or the book changes.

### `attempts.py`

- `AttemptRecord` has these fields:
  - `attempt`, `run` and `identity`, the fingerprint of the run;
  - `outcome`, `completion`, `delivery` and `cleanup`;
  - `interventions`;
  - `journal`, which is true when the replayer's settled intents equal the recorder's act events, in order, with no lost intent;
  - `decision`, the #120 decision, and `verdict` and `seal` from the #119 record.
- `bind(attempt, decision, events, evidence, seal)` refuses a decision other than `proceed`, a decision for another procedure revision, evidence for another run, and an empty seal.
- `fingerprint(run)` is the SHA-256 of the dataclass `repr`. Unlike `Run` equality, it separates `True`, `1` and `1.0`, and an enum from its text value.
- `admit(record) -> Run` is the only conversion to promotion evidence. It requires all of the following, and the error names every unmet rule:
  - outcome and run status `passed`;
  - `autonomous`, with no intervention;
  - delivery `confirmed`;
  - cleanup `cleaned`, and the run marked cleaned;
  - evaluator verdict `verified`;
  - a journal that matches the recorder.
- `original_failure(record) -> Run` requires all of the following:
  - outcome and run status `inconclusive`;
  - no intervention;
  - delivery not `unconfirmed`;
  - cleanup `cleaned`;
  - evaluator verdict `automation`;
  - a journal that matches the recorder.
- `AttemptBook` is append-only. It holds one record per run id and per attempt id, and `get(run_id)` raises `LookupError` for an unknown run.

### `gate.py`

- `admitted(proposal, runs, book, ledger, clarifications)` reads state only. It checks the original failure and every reproduction:
  - the record is looked up by run id;
  - the submitted run has the recorded fingerprint;
  - the record's seal is the current ledger seal;
  - `original_failure` and `admit` pass;
  - each reproduction was admitted by #120 for the exact candidate digest, and the attempts are distinct;
  - #120 still gives `proceed` for the candidate now.
- `approve_admitted(...)` runs `admitted` and then the #119 `approve`. An approval cannot be recorded for an assisted or unverified reproduction.
- `IntegratedGate(verified, book, clarifications).promote(proposal, *, current, runs, approval) -> IntegratedPromotion` runs `admitted` and then `VerifiedGate.promote`. Every #119 and #111 check still applies. A refusal raises `ValueError` and leaves all state unchanged. `IntegratedPromotion` holds the #119 promotion, the original failure's record and the reproduction records.

## Controls

`tests/test_p04_integration.py` runs each control on target A (seed library) and target B (harbor desk). Each refusal asserts that the following are unchanged:

- ledger seals and the size of the attempt book;
- the frozen gate's consumed ids and the promotion lists of all three gates;
- the replayer's run ledger.

Where a control says "#119 alone accepts", a throwaway `VerifiedGate` with a fresh frozen gate promoted the same input. That shows why the guard is needed.

| Control | Setup | Result on A and B |
| --- | --- | --- |
| Valid promotion | Original failure on the relabel release; diagnose; two autonomous reproductions; `approve_admitted` | Promoted to revision + 1. The original run, failure step and reason are kept. Records are autonomous and cleaned, with a matching journal. The same evidence then cannot promote again |
| Assisted success mixed in | One autonomous reproduction and one where a named human approved the submitting step. Both pass and are verified by #119 | #119 alone accepts. `approve_admitted` and the gate refuse with `completion assisted`, in either order. An autonomous replacement then promotes once |
| #121 pause | The second reproduction is paused by a hook before the submitting step | Refused with `outcome paused` |
| Assisted original failure | A human performed step 0 of the original run, which then failed on the relabel | #119 alone accepts. Refused: not an original failure (`assisted`) |
| Missing attempt | A reproduction replayed and attested outside the pipeline, so it is in the ledger but not in the book. An original failure the pipeline never recorded | #119 alone accepts the first. Both are refused with `no attempt record` |
| Mismatched attempt | Submitted run with an edited reason, a float revision, `cleaned=1`, a dropped step or another run's id. Original run with an edited reason or failed step | #119 alone accepts the edited reason. All are refused with `not the run its attempt recorded`. The unchanged evidence then promotes once |
| Masked regression | #121 masked release. `diagnose` gives no proposal. The #121 `isolate` candidate is lifted into a #111 proposal. Both reproductions fail with verdict `regression` | Refused with `outcome failed` and `evaluator verdict regression`. #119 alone also refuses. Nothing is promoted |
| Dependent pause | #120 journeys without numeric statements. Two admitted reproductions and an approval exist, then a vague statement opens a question on the candidate's subject | A further replay is `Held(pause)` with 0 port calls and no state change. #119 alone accepts. The gate and `approve_admitted` refuse with `#120 now gives pause` |
| Refused request | Request from another tenant | `Held(refuse)` with 0 port calls and no state change |

`tests/test_p04_integration_contracts.py` covers `admit`, `original_failure`, `bind`, `fingerprint`, `journal_matches` and `AttemptBook` field by field, using hand-built runs and attempts. It also checks the core boundary, and that every file pinned by the latest manifest of #120 (1.1), #119 (1.1), #121 (1) and #111 (1.1) still has its pinned hash.

Mutation checks were run once, by hand, and not recorded. With the `admit`, `original_failure`, fingerprint or #120 re-decide check disabled, end-to-end tests failed. With `journal_matches` forced to true, only the contract test failed. On these targets a passed run whose journal differs is also disputed by #119, so no end-to-end case reaches that check alone.

## Limitations

- **Public, one-author tests.** Targets, releases, statements and expectations are public, and one author wrote them. The tests show that the composed rules discriminate on these inputs. They do not measure accuracy on unseen applications, and they give no rate.
- **Acceptance pending.** The [prereg-2 manifest](https://github.com/passish/platform/blob/main/experiments/p04_acceptance_next/freeze-1.json) preserves the system used in the stopped public rehearsal. Its 87 private cases remain unscored.
- **Masked-regression proposal is built by hand.** The frozen #111 `diagnose` gives no proposal on the masked release. The test wraps the #121 `isolate` candidate in a #111 `Proposal` with a synthetic `LabelChange` so that the candidate reaches the gate. No product path does this.
- **Dependent pause after reproduction.** On target A, the only candidate subject already has an approved decision in the #111 journeys. A lower-authority statement then only queues re-verification and does not pause. The dependent pause control therefore uses the #120 journeys without numeric statements on both targets, where the subject has no decision until one is approved.
- **Trust boundary.** The ledger, the book and the reader of target records are in-memory, and they belong to the trusted evaluator in the same process. The seal and fingerprint detect edits by a caller that holds runs. They do not protect against a party that can rewrite the evaluator's own state. Reviewer and intervention identities are unauthenticated strings, as in #119 and #121.
- **Journal cross-check.** It compares the locator, inputs and rejection of every settled intent with the recorder's act events. It does not compare resets. A lost intent always fails the check, so an `interrupted` or `unconfirmed` attempt is never admitted. Reconciling it remains manual, as in #121.
- **Untested here:** private #112 cases, persistence, concurrency, cross-session reuse, preconditions and inspectors passed through the pipeline, fault doubles inside the pipeline, and any production schema.

## Reproduce

From the repository root:

```sh
uv run --frozen python -m pytest -q tests/test_p04_integration_contracts.py tests/test_p04_integration.py
```

## Independent evaluation inputs

The [public case register](https://github.com/passish/platform/tree/main/experiments/p04_acceptance_next/public) separates the 54 regression cases from their expected outcomes. The [gate record](https://github.com/passish/platform/blob/main/experiments/p04_acceptance_next/gate.md) tracks the independent overlap check and the remaining evaluation steps. Passing the overlap check establishes eligibility for evaluation. It gives no evidence of replay success.

## First public rehearsal

The [rehearsal record](https://github.com/passish/platform/blob/main/experiments/p04_acceptance_next/rehearsal-1.md) explains why evaluation stopped before scoring. The evaluator passed its synthetic checks. On the public Harbor case, the learner tried one night on every booking. The target required at least two. No reservation was created, so the learner never saw the reservation detail page. Its export lacked the relationship between a reservation and its berth. Two controls that require that relationship could not run.

A separate evaluator defect prevented the seed library freshness check from processing a minimum stock condition. The audit also identified errors translating repair candidates and cases without the required demonstration inputs. The 54 public cases have no score. The 87 private cases were never executed.

[Issue #126](https://github.com/passish/platform/issues/126) tracks bounded numeric exploration. Keep the two relationship checks on the actual learner export. A revised learner requires a new freeze, protocol and independent cases. Preserve the earlier [54 of 71 result](p04-acceptance-trial-2.md) separately.

## Independent evaluation under prereg-3

The [successor protocol](https://github.com/passish/platform/blob/main/experiments/p04_acceptance_3/README.md) keeps the 54 historical cases unchanged. Each has a corresponding public regression case with explicit inputs. A failure caused by missing historical inputs stays visible even when the new case passes. A product failure blocks acceptance.

The [review checklist](https://github.com/passish/platform/blob/main/experiments/p04_acceptance_3/gate.md) records the design decision only. Public rehearsal must demonstrate the required capabilities before anyone generates the 87 fresh cases. Only those fresh cases provide independent evidence.
