# P04 combined replay and repair path (#138), stage 1

[Issue #138](https://github.com/passish/platform/issues/138) · [Issue #112](https://github.com/passish/platform/issues/112) · [ADR 0030](adr/0030-governed-learning.md) · [Numeric discovery](p04-numeric-discovery.md) · [Operator edits](p04-operator-edit.md) · [Typed refusals](p04-refusals.md) · [Governed replay](p04-governed-replay.md) · [Integration](p04-integration.md) · [Effect coverage](p04-effect-coverage.md) · [BC03](contexts/bc03.md) · [BC04](contexts/bc04.md) · [BC05](contexts/bc05.md)

Scope: P04, BC03 to BC05. This page records stage 1 of #138: an initial composition and generic contract tests on doubles. Nothing here is frozen or measured. No public synthetic target was run, and no model, browser, network, account, private material, acceptance case or independent material was used. The experiment is not product code, release evidence or an acceptance result. One author wrote the code, the doubles and the expectations.

## Summary

- `experiments/p04_combined_path` (working contract id `p04-combined-path-0`, not frozen) composes the existing layers once, without changing any of them:
    - the #126 `NumericSession` learner;
    - one #134 `GovernedDecisions` history per scope, read through `HistoryView` by the frozen replayer and repair gate, and as the #120 `PreReplay` by the integrated pipeline and gate;
    - #127 version 3 `SnapshotReplay` over version 2 `PlannedReplay` over the integration `Pipeline`;
    - #132 1.1 `TypedRepairs` with its `Catalogue` over the unchanged `IntegratedGate`;
    - evaluator-owned expectations, injected only as `Pipeline(expectations=...)`.
- **Typed clearance at four stages.** A `ClearanceBinding` ties a #134 `Clearance` to the exact history tick, the plan snapshot digest, the procedure revision and digest, the catalogue revision and the evaluator attempts with their ledger seals. It is recorded at dispatch, admission, approval and promotion.
- **Fail closed.** Paused, disputed, expired, stale, assisted, unbound (legacy) and inconsistent runs are refused before any existing layer is asked. Every refusal is a typed `CombinedRefusal` and changes nothing else.
- **Every existing check still applies.** After the combined guards pass, the desk runs the #127 snapshot and planned audits and then the #132 desk, which calls the frozen `approve_admitted` and `IntegratedGate.promote`. Those keep the #111, #119, #120 and integration checks.
- **#136 seam.** `seam.py` defines a typed `EffectEvidence` protocol for role, rejection and regression evidence. It is not connected to #136 code.
- **Contract tests.** 18 tests (116 subtests) pass on the generic #111 `Shelf` double. Two hand mutations were each caught and were not recorded. See [Checks run](#checks-run).

## Components

| Path | Role |
| --- | --- |
| `experiments/p04_combined_path/model.py` | `Stage`, `Guard`, `Finding`, `ClearanceBinding`, `CombinedRefusal` |
| `experiments/p04_combined_path/seam.py` | `EffectEvidence` protocol, `Assessment`, `RoleMatch`, `Rejection`, `Regression`, `Connection`, `objections` |
| `experiments/p04_combined_path/path.py` | `compose`, `CombinedPath`, `CombinedReplay`, `CombinedDesk`, `Records`, `Withheld`, `Dispatched` |
| `experiments/p04_combined_path/mapping.py` | Explicit record mappers: `binding_record`, `finding_record`, `refusal_record`. They reuse the #134 `clearance_record` and the #132 `refusal_to_document` unchanged |
| `tests/test_p04_combined_path_contracts.py` | Contract tests on the `Shelf` double and a seam double |

The core modules contain no target vocabulary. They import no target, scenario, harness or effect-coverage module. A test checks this.

## Interface

```python
path = compose(session, history, plans, expectations=evaluator_expectations, seam=None)
order = path.replay.bind(plan, Request(scope, plan.role, dataset, policy, arguments))
result = path.replay.dispatch(order, plan, app, order.request(), read=reader, edit=None)
# Dispatched(execution, binding) | Withheld(binding) | CombinedRefusal
admitted = path.desk.admit(submission)  # Admitted | CombinedRefusal
approved = path.desk.approve(admitted.id, reviewer, runs)  # Approved | CombinedRefusal
promoted = path.desk.promote(approved.id, runs)  # Promoted | CombinedRefusal
path.desk.bindings(Stage.APPROVAL)  # ClearanceBinding records
path.desk.records.refusals  # CombinedRefusal records
```

`compose` refuses:

- a learner that is not a `NumericSession`;
- a history for another scope;
- a catalogue plan whose pins differ from `repin(plan, history)`.

## Stages and guards

| Stage | Combined checks, in order | Then |
| --- | --- | --- |
| Bind | A planned argument equal to a replacement that an operator edit dispatched for the same procedure and slot is refused (`resubmitted_edit`). | #127 v3 `SnapshotReplay.bind` |
| Dispatch | The order was bound here (`unbound`). The plan snapshot is the bound one (`snapshot`, naming fields). The request is the typed baseline (`request`). Then `clear` at the current tick: on pause or refuse the result is `Withheld` with the binding, and the target is not contacted. | #127 v3 `SnapshotReplay.execute`. The binding records whether the pipeline's decision equals the mapped clearance at the same tick (`consistent`). |
| Admission | The original failure was dispatched here (`unbound`). It is unedited and has no intervention (`assisted`), and its decision was consistent (`tick`). Its plan snapshot is the catalogue's current plan (`catalogue`). The frozen `diagnose` candidate is cleared now (`clearance`). | #132 `admit`. The admitted candidate must have the cleared candidate's snapshot. |
| Approval | The admission was bound here (`stage_order`). The original failure and every reproduction were dispatched here with `proposal.plan` and `proposal.candidate` snapshots (`unbound`, `snapshot`). They are unedited and autonomous (`assisted`) and consistent (`tick`). The seam, if connected, has no objection (`evidence`). The candidate is cleared now for every distinct request (`clearance`). | #127 `verified_runs` and `audited` (`delegated`), then #132 `approve` (`typed`, carrying the #132 `Refusal`) |
| Promotion | The same checks, and the approval was bound here (`stage_order`). | #127 audits, then #132 `promote`, which advances the catalogue |

- A `clearance` finding keeps the #134 typed holds. `expired`, `dispute`, `learner` and `diverged` therefore stay distinct. The frozen #120 message narrows them.
- Guard values come only from system records: the history, the order book, the attempt book, the ledger, the catalogue and the dispatch bindings. They never come from a message, a case id, a scenario name or an expected answer. The text of a delegated refusal is kept as `note` and is never read.
- A run whose fingerprint differs from its evaluator record skips the #127 audits. The #132 desk must then refuse it, and it reports the prereg-3 class (for example `role_changed`).

## Design gaps before combined measurement

These are findings from stage 1. Each needs a decision before the combined public protocol is frozen.

1. **The #132 desk bypasses the #127 gates.** `TypedRepairs` calls `approve_admitted` and `IntegratedGate.promote` directly, so `PlannedGate` and `SnapshotGate` are never in its path. The combined desk calls `verified_runs` and `audited` itself before the desk. *Missing interface:* an audit hook, or a gate parameter that `TypedRepairs` accepts, so one object owns the full chain.
2. **The #127 audits refuse only with messages.** When they refuse, the combined desk records `delegated` with the message as a note and no typed reason. *Missing interface:* typed #127 audit results.
3. **Guard order can hide a prereg-3 class.** Combined guards run before the #132 desk. A run that fails both reports only the combined guards. For example, the original failed run submitted as a reproduction is `snapshot`, not `evidence_not_distinct`. The only exception is a fingerprint mismatch, which goes to #132. Options: report both sets, which needs a read-only #132 preview; or keep the order and pre-register it.
4. **The catalogue keys revisions by procedure digest.** That digest does not cover slots, defaults, pins, release or demonstration dataset (the #127 v3 finding). The combined path adds a `catalogue` guard over the plan snapshot digest. *Missing interface:* a catalogue keyed by plan snapshot.
5. **Admission clears a predicted candidate.** The candidate does not exist before #132 admission. The combined desk clears the frozen `diagnose` candidate and then requires the admitted candidate to have the same snapshot. A difference raises an invariant error. It does not produce a refusal.
6. **Learner questions cannot be answered in the one history** (carried from #134). A frozen `NumericSession` conflict question pauses dependent plans as `learner`, and answering it writes a second store, which `clear` refuses as `diverged`. The doubles therefore use demonstrations without numeric statements. A combined measurement must either do the same, which is a recorded limitation, or wait for a resolution interface.
7. **Edit resubmission is matched by exact value.** The guard keeps evaluator-private hashes of dispatched replacements per procedure and slot, in memory only. It refuses a planned value that coincides with an earlier edit (fail closed). It does not see edits made in another process.
8. **The protection is opt-in.** Callers that use the inner objects directly (`path.pipeline`, `path.desk.desk`, the v2 or v3 entry points) bypass the combined guards. Runs made that way are refused as `unbound` only when they are submitted through the combined desk.
9. **One clock, one thread.** The dispatch binding checks that the history tick did not move between `clear` and the pipeline's decision. There is no concurrency control beyond that.
10. **#136 is not connected.** With no seam, the desk records `unconnected` and relies on the #119 observed-role and #132 `evidence_role` checks. Rejection and regression evidence cannot be distinguished until #136 provides an `EffectEvidence`. The `Assessment` shape (role match, rejection, regression, each with `unknown`) is a proposal for the #136 owner to accept or change.
11. **Text and choice subjects carry no pin** (carried from #134). A lapse or open question pauses them, but no numeric rule is checked against their values.

## Proposed public controls for stage 2

This is a proposal only. It is not a protocol, and nothing here is frozen. Before any target run, a separate commit must freeze the protocol, the harness and the contract tests, together with the decisions on the gaps above. Earlier protocols and results stay unchanged. The prereg-3 independent system freeze stays separate.

| Check | Control on each public synthetic target | Positive control after it |
| --- | --- | --- |
| K1 | Full path: original failure, admission, two reproductions, approval and promotion, with bindings at all four stages and one promotion | none (this is the positive) |
| K2 | Dispatch withheld for `ambiguous`, `dispute`, `expired` and `stale`, with 0 port calls and typed reasons | the same plan proceeds after the authorized answer |
| K3 | Dispatch refusals: an unbound order, the #127 v3 mutation catalogue and request lookalikes, with 0 port calls | the same order runs once |
| K4 | An edited reproduction refused as `assisted` at approval and promotion, and an edited value refused as a planned input | unedited reproductions approve |
| K5 | Legacy runs (raw pipeline, v2-only order) refused as `unbound` at admission and approval | combined runs admit and approve |
| K6 | A dispute at admission, approval and promotion | after confirmation, the same runs promote once |
| K7 | Expiry between approval and promotion | corrected re-approval, rebuilt candidate, new reproductions promote |
| K8 | #132 controls C01–C24 and probes P01–P15 through the combined desk, with the stage and reason compared with the recorded #132 results and any difference attributed to gap 3 | the untouched twin promotes once |
| K9 | Evaluator-owned effect checks injected through the pipeline only, and the learner never given them | effect-covered templates verify |
| K10 | Earlier manifests, protocols and results unchanged; two passes identical | |

Role and rejection controls through the seam are left out until #136 is connected.

## Checks run

On 2026-12-17, offline, on one host:

- `uv run --frozen python -m pytest -q tests/test_p04_combined_path_contracts.py`: 18 passed, 116 subtests passed.
- `ruff format`, `ruff check` and `ty check` on the new package and test file: clean.
- Hand mutations, not recorded:
    - with the clearance findings removed, 3 tests failed (dispute at admission, dispute at approval, expiry at promotion);
    - with the edit check in `_provenance` removed, the assisted original-failure test and one assisted subtest failed.
- A boundary test re-hashes the latest manifest of every layer used (discovery, numeric discovery, replay 1.1, clarification 1.1, decision expiry 1.1, promotion 1.1, resilient replay, operator edit 3, refusals 1.1, governed replay 1.1). All match.

## Merge note

This work branch merged the local reviewed #134 governed replay commit `db42c9e` into `c359d0a` with a merge commit. History was not rewritten, and the merge tree was `533e3d03e57b0baacc059216957d6873684da529`, as expected.

## Not done in stage 1

- No freeze, protocol, measurement or evidence, and no public target run.
- No navigation entry. `mkdocs.yml` is outside this task's files.
- No independent or private material, and no acceptance cases.
- No changes to any frozen file. Nothing was pushed.
