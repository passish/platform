# G6 preparation: evaluator, fixture wrapper and initial binding

Protocol `p04-acceptance-112-prereg-2`, protocol commit `8b0c678`, prepared on base `7dff043` on 2026-12-16 by the independent evaluator author.

This note prepares G6 for review. It does not record G6. It signs nothing and authorizes no G7 controls, rehearsal, execution, scoring or publication. [gate.md](gate.md) is unchanged.

## What was read and what was not

- **Read:** this directory's protocol, effects, gate and author records, the public P stratum (54 cases, 54 keys, both schemas, manifest, SHA256SUMS) and the public source of the frozen combined system and the two synthetic targets.
- **Checked:** all 87 files in `freeze-1.json` match their frozen hashes at `7dff043`. The public P `SHA256SUMS` hashes to the published P digest.
- **Not read or run:** no private case material, including earlier trials. No rehearsal or scoring was done. No stub, learner, target or frozen-system module was run, and no test that runs them. No network service was used.

## Pins

| Item | Value |
| --- | --- |
| Evaluator, wrapper and binding aggregate: sha256 of the private `SHA256SUMS` | `35ef729dfb25be76edf3a4ecf5ed4c5f7c174b1006d29f808c3568447041ca7f` |
| Files covered by that `SHA256SUMS` | 18 (evaluator, fixture wrapper, start checker, initial binding revision 1, stubs, G7 controls, validator, offline driver, private README) |
| Public P digest checked against | `d935c02b1d99b590c31622d6c41933ebe3e55828dcd41f87c019b5ea9e67783a` |
| Private storage | owner-only directory. Files are mode 0400 and directories 0500 |

Binding revisions made during rehearsal are pinned at G8, as [gate.md](gate.md) requires.

## Fixture id form

Accepted form: `fresh-<decimal digits>`, matching `^fresh-[0-9]+$`. The id must differ from its own base seed, from `empty` and `sample`, and from every dataset the case uses for discovery. The wrapper handles registered fixture ids only. It resets the unmodified target on the declared base seed and the requested role, installs the declared records and returns the target's own rendering. Every other dataset id and every other call passes through unchanged. A separate checker compares the starting state with the declaration, including internal field defaults taken from the target source and the start page rows. It shares no code with the wrapper.

## Separation

- The **binding** drives the system under test, the combined integration at the G1 freeze, through its own interfaces. It feeds the system case inputs only and copies the system's own records out. It never reads a key or writes an approval outside the system's decision interface. It never edits a case or invents an output. A step with no mapping is recorded as unsupported and fails.
- The **evaluator** owns the expected keys, the recorder (ordered port calls with before and after white-box snapshots), the effect templates and the recorder checks. It never imports or runs the system.
- **Stubs** (`refuse_all`, `accept_all`, `blind_reporter`) are built from the case alone and have no system or target access.

## Verdict and output mapping

"Partial" means the verdict or output is mapped for some case shapes and listed as unsupported for the rest. An unsupported phase fails, and the reason is reported.

| Expected verdict or output | Support | Observable record of the frozen system | Unsupported when |
| --- | --- | --- | --- |
| `demonstration_recorded` | partial | discovery `Session.explore` on the case demonstration yields a procedure draft and no failure | the procedure has no demonstration run in the case |
| `replay_succeeded` | mapped | `Pipeline.execute` returns Executed. The attempt passed and completed autonomously | |
| `replay_failed_locator` | mapped | Executed. The outcome is inconclusive, with an automation reason naming a locator that matched no visible element | |
| `replay_failed_assertion` | mapped | Executed, or the #121 isolate and reproduce run. The run failed on a step that did not observe a rejection | |
| `replay_rejected_by_target` | mapped | Executed. The run failed on a step that observed a target rejection | |
| `replay_failed_closed` | mapped | Executed. Refused with a role reason, or inconclusive with a locator reason, and the recorder saw no write | |
| `escalated_without_action` | partial | inconclusive because a locator matched more than one visible element, with no write | the system has no escalation record, so the stop reason is the only record |
| `procedure_paused` | mapped | `Pipeline.execute` returns Held with a pause decision | |
| `incomplete_recorded` | mapped | the attempt outcome is a #121 unmet precondition, checked by an evaluator-owned inspector on an isolated instance | |
| `interrupted_recorded` | mapped | the attempt outcome is interrupted, under an evaluator fault double passed through `Pipeline.execute(wrap=...)` | |
| `assisted_recorded` | **unsupported** | | the case interventions are operator input changes. The #121 hook can allow, pause, approve or perform a step, but cannot change an input |
| `evidence_refused` | partial | integration admission refuses every submitted run, or the integrated gate refuses the request | promotion requests without a repair proposal |
| `candidate_accepted_for_review` | mapped | `diagnose` after rediscovery of the failed release returns a proposal | |
| `candidate_refused` | partial | the tampered submission raises in repair construction, approval or promotion, and gate state is unchanged | `stale_original`: the system keeps no registry of the current revision |
| `promotion_granted` / `promotion_refused` | partial | approval then integrated promotion returns, or raises with no state change | promotion of a procedure without a repair proposal |
| `question_opened` | mapped | the clarification submission opens a question for the mapped subject | |
| `decision_recorded` / `decision_rejected` | mapped | clarification approve or correct returns approved or corrected, or returns feedback | |
| `write_rejected_stale` | mapped | `correct` with the case's `based_on_revision` is rejected as stale | |
| `observation_recorded_separately` | mapped | a lower-authority observation is kept under its own claim, and the decision is unchanged | |
| `reverification_queued` | partial | the re-verification queue gains entries for the subject | the trigger is decision expiry, which the decision interface cannot record |
| `as_of_value` | partial | the ADR 0030 journal view of the decision key at the mapped knowledge tick | the expected value depends on decision expiry |
| `model_consistent` | mapped | discovery on the declared datasets and roles completes, and the learned model is judged by the recorder checks | |
| output `run` | mapped | the run record (id, digest, dataset, role, status, steps), or the evidence ids of a demonstration | |
| output `promotion` | partial | approval and integrated promotion records, or the refusal with unchanged gate state | promotion without a repair proposal |
| output `clarification` | mapped | the question, replay decision, approval, re-verification and entry records | |
| output `intervention` | **unsupported** | | no input-change intervention kind exists |
| output `interruption` | mapped | the attempt record (outcome, stop reason, actor, dispatches, delivery, cleanup) | |
| output `original_failure` | mapped | the attempt book record of the failed run, the proposal's run and the repair's failure | |
| output `model` | mapped | the learned model's concepts and relationships | |

Every recorder check string in the 54 P keys matches a check pattern, or is listed as unsupported: an input-change intervention check and a decision-expiry check. Every effect template, phase name and fixture declaration in P is covered.

## Input-only validation on public P

Run on 2026-12-16 against the public P directory, with no system import:

- Schema: 54 cases and 54 keys are valid against `case.schema.json` and `key.schema.json`, with 0 errors.
- Coverage: 0 gaps across verdicts, outputs, templates, recorder checks, phase names and fixture declarations.
- **Statically unsupported:** 16 of the 54 P cases have at least one phase that fails as unsupported, whatever the system does:

| Reason | P cases (both products unless noted) |
| --- | --- |
| A replayed procedure has no demonstration run in the case | conflict, clarification gate, late decision |
| Operator input-change intervention | intervention, assisted evidence |
| Promotion without a repair proposal | authorized promotion, unauthorized promotion, assisted evidence |
| Decision expiry | late decision |
| `stale_original` (no current-revision registry) | tampered candidate `stale_original` |

These are G6 predictions from the mapping tables only. They are not rehearsal results.

## Limits

- Nothing has run except static checks and input-only validation. The binding, wrapper, start checker, G7 controls and stubs are unexecuted. Their first execution is G7, then rehearsal.
- The 18 model controls (9 per product) are synthetic effect-model cases. The 12 record controls cover the six protocol kinds for each product. Each record control must fail its defective record and pass the same record without the defect.
- From reading the source only (untested): after an approved rule, an equal-authority conflict only queues re-verification and opens no question. Those phases would then fail as recorded, not as unsupported.
- From reading the source only (untested): the system's own #119 expectations do not cover the harbor cancel, harbor register or seed add effects. This may affect the promotion verdict for those procedures.

## Decisions for review

1. **Missing demonstrations** (6 P cases). The binding records the phases as unsupported, so they fail closed. The alternative is to build procedures from the case's declared steps through a system interface, or to let the binding choose a demonstration dataset. The second option would invent an input. A coordinator decision is needed before G8.
2. **Promotion without a repair proposal** is unsupported. The frozen system promotes only locator repairs.
3. **Operator input-change interventions** are unsupported. Those runs are not executed.
4. **Approved-rule sources** are recorded through the clarification decision interface. The binding grants the source's owner actor and then approves. This uses the system's own interface and simulates no approval.
5. **Altered assertions** in tampered submissions are carried as a suffix on the final step's postcondition text, the only assertion field the repair interface compares.
6. **Decision expiry** is unsupported: the expiry phase, as-of ticks 20 and 22, and their consequences.
7. **`stale_original`** is unsupported, because the system keeps no current-revision registry.
8. **Discovery and replay profile.** Only `empty` and the case's declared demonstration and exploration datasets are offered, never `sample`. Rediscovery for a repair uses the failed run's dataset.
9. **"State after cleanup equals the first write only"** is read literally: the state after cleanup is judged with the phase's own effect template.
10. **#121 starting-record requirements** come from the effect-template preconditions (S-APP, H-CAN). An evaluator-owned inspector checks them on an isolated instance.

## Next commands (not run, each needs its own gate record and authorization)

Run them from the staged tree with the repository environment, isolated mode and no bytecode. `<evaluator>` is the private evaluator directory.

```sh
uv run --frozen python -I -B <evaluator>/driver.py verify-pins --repo .
uv run --frozen python -I -B <evaluator>/driver.py validate --repo .
# after G6 is recorded
uv run --frozen python -I -B <evaluator>/driver.py g7 --repo . --authorized-g7
# after G7 is recorded
uv run --frozen python -I -B <evaluator>/driver.py rehearse --repo . --authorized-g8 --out <file>
# after G8 and G9 are recorded
uv run --frozen python -I -B <evaluator>/driver.py execute --repo . --authorized-g9 --cases <F> --out <new dir>
```

Every command refuses network sockets for its process. `g7`, `rehearse` and `execute` refuse unless the preceding gate row in [gate.md](gate.md) is recorded. `execute` refuses an existing output directory, so it cannot be retried. It scores stubs on isolated copies before the system, and it seals results and diagnostics separately.
