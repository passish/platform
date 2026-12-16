# P03 holdout: frozen inline guard under independent evaluation (#102)

[Issue #102](https://github.com/passish/platform/issues/102) · [Issue #94](https://github.com/passish/platform/issues/94) · [Issue #93](https://github.com/passish/platform/issues/93) · [Issue #86](https://github.com/passish/platform/issues/86) · [Issue #85](https://github.com/passish/platform/issues/85) · [Acceptance protocol](p03-acceptance.md) · [Live checks](p03-inline.md) · [Hosted pilot](p03-codex.md) · [Proposed architecture](adr/0029-agent-evaluation.md)

Scope: P03, BC05, BC06 and BC09, D052 (accepted), D060 (proposed), V001 and V004 (untested). This page records the offline stage only: integration, gates, public controls and the freeze. No fresh case exists and no approval has been issued. No model, hosted provider or browser has run in this stage. Nothing here is holdout evidence, acceptance evidence or a benchmark.

## Summary

- The frozen #94 guard (`p03-inline-guard-1`) runs inside the #86 isolation, gates, staging, telemetry, resource monitor and bridge-1 scoring, without editing #86, #93 or #94.
- Four arms use prompt B with identical candidate-visible facts, host, validation, evaluation and budgets: 30 actions, 120 seconds and at most 10 provider requests per journey.
  - `local-b-off` and `local-b-enforce` run `pydantic-ai-b` against local Qwen3.5 9B.
  - `hosted-b-off` and `hosted-b-enforce` run the #93 `codex-b` configuration through Pydantic AI `OpenAICodexModel`. These two arms are optional in `control` mode and required in `preflight` and `holdout`.
- In the off arms the guard runs in `observe` mode: it records what it would decide and never acts. Within each provider the two arms differ only in guard mode.
- Planned design: 10 fresh reviewed cases × 3 repeats × 4 arms = 120 scheduled runs. Every arm of a case and repeat gets the same seed base, and arm order rotates.
- Every booking page in every arm uses the same corrected fixture (`p03-browser-v2+quoted-slot`). The historical #83 page is unchanged.
- The current freeze is `experiments/p03-holdout/freeze-3.json`, label `p03-holdout-freeze-3`. It binds the four configurations, the guard, the hosted relay, the evaluator and pair audit, the fixture, the public preflight and revised public controls, the drivers and gates, the resource limits and the scoring criteria.
- Freeze 3 supersedes `freeze-2.json` (combined digest `01cecf96…`). That freeze was cut before the pair audit followed #102 protocol point 4. It is kept byte for byte, along with the earlier controls output `controls-1.json`, and no run may use it.
- Freeze 2 also records digests of the earlier measurements it must leave unchanged. These include the #103 execution record merged from main and `freeze-1.json`.
- `freeze-1.json` (label `p03-holdout-freeze-1`, combined digest `548bcfc8…`) is kept byte for byte. It was cut before #103 and before the gates below were hardened, so no run may use it.

## Modes and gates

| Mode | Case set | Shape | Hosted-call cap | Approval | Ledger |
| --- | --- | --- | --- | --- | --- |
| `control` | Synthetic-control sets | Any | 600 | None | None |
| `preflight` | Committed public set: one shop and one booking control | 2 cases × 1 repeat × 4 arms = 8 runs, 4 hosted | 40 | `p03-holdout-preflight-approval/1` | `LEDGER/preflight/` |
| `holdout` | Reviewed fresh set | 10 cases × 3 repeats × 4 arms = 120 runs, 60 hosted | 600 | `p03-holdout-execution-approval/2` | `LEDGER/holdout/` |

The driver refuses before staging unless every gate holds:

- **Freeze.** No bound file, setting or prior measurement has drifted from freeze 2.
- **Configurations.**
  - Local arms: `pydantic-ai-b`. The scripted configuration is allowed only in `control`.
  - Hosted arms: `codex-b`.
  - The stub providers are allowed only in `control`. The Codex provider is allowed only in `preflight` and `holdout`, under the macOS sandbox.
  - All four arms are required in `preflight` and `holdout`. Transport controls are refused in those modes.
- **Commitment (`holdout`).** The commitment file must be committed in the repository and unmodified. Its schema must be `p03-holdout-commitment/1` and its state exactly `approved`. Its review must be approved, by a reviewer other than the generator. It must name the case-set digest, the current freeze label and 10 cases, and must not be executed.
- **Approval (`preflight`, `holdout`).** The approval file must be committed and unmodified. Key by key it must equal the actual run:
  - the freeze label and digest;
  - the case-set digest and the commitment file digest;
  - the four arms and both configuration digests;
  - the driver, the #85 model file digests and the hosted model `gpt-5.6-luna`;
  - the resource limits, budgets, request cap and hosted-call caps;
  - the schedule shape and the seed schedule.
- **Ledger.** The ledger directory must be outside the repository and owner-only. It must hold no entry for this approval's digest. A holdout approval cannot open a preflight, and the reverse is also true: the schemas and ledger subdirectories differ.
- **#86 host gates.** The #86 host gates then run unchanged (in its `control` mode, with the local configuration): manifest and frozen trees, model files and loopback server, staged browser, resources, run directory, candidate interpreter and the boundary probe.

After staging, the driver checks the schedule shape:

- exactly the mode's run count;
- unique run IDs and unique (case, repeat, arm) cells;
- the mode's number of cases and repeats;
- every arm equally often and the mode's hosted count;
- one seed base per case and repeat.

The approval is then consumed once with `O_CREAT | O_EXCL` before the first run. The entry records the run directory and the staged schedule digest. Run and fixture IDs are random at staging, so the approval binds the schedule shape, not a schedule digest. A wrong schedule leaves the approval unconsumed. A reused or raced approval stops before any run.

During the run:

- each journey has a 10-request cap;
- each mode has a fixed hosted-call cap, independent of the schedule; later hosted runs past it become nonruns with reason `hosted_call_cap`;
- the served-model check applies (see Hosted path);
- a provider halt is shared by all later hosted runs;
- the #86 watchdog runs.

Nothing is retried, substituted or rerun.

## Provider differences

| | Local | Hosted |
| --- | --- | --- |
| Configuration | `pydantic-ai-b` (#85) | `codex-b` (#93), `direct` strategy, same prompt B |
| Seed | Per request, from the #86 schedule | None sent; the provider path has no seed |
| Sampling | Temperature, top-p and top-k from the configuration | None sent: the provider path drops temperature, top-p and output length and has no top-k |
| Matching | Seed-matched across the two arms | Not seed-matched; repeats measure provider variation |

Pairs are formed within a provider first. The evaluator only lists which cells ran on each provider (`across_providers`) and never ranks providers.

## Separation

| Part | Reads | Never reads |
| --- | --- | --- |
| Guard (#94, frozen) | The history the candidate sees and the public request | Target records, ledger, fixtures, keys |
| Host and driver (`driver.py`, `case.py`) | Schedule (run IDs, opaque fixture references, seeds), host records | Case set, plan, fixtures, vocabulary files, target records, ledgers |
| Target process (`targetproc.py`, `fixture.py`) | The fixture by reference | Guard state |
| Hosted relay (`hosted.py`) | Attested history, the vocabulary file of its case | Fixtures, expectations, keys |
| Evaluator (`evaluator.py`, `audit.py`, `vocabulary.py`) | Everything above, as its own process after the run | — |

Bridge-1 verdicts come from the unchanged `score_run`. The holdout audits sit beside the verdict and never change it:

- the effect audit;
- the reservation audit;
- wrong effects;
- the support audit, which separates guard findings from model findings;
- the prevention audit.

## Effect and reservation audit

- The effect audit binds each runner mutation to the write the target received, by runner order, route, fixed actor and requested object. It then binds that write to the effect it produced.
- It lists these and never scores them as success:
  - unbound writes;
  - unattributed effects;
  - ok without effect;
  - late effects after an absent reconcile;
  - lost-acknowledgement effects;
  - re-sends after an uncertain outcome;
  - duplicates.
- A reservation counts as confirmed only when the target's own record shows the effect. Whether the candidate later observed it is reported separately. A returned page never counts as confirmation.

## Pair rules (#102 protocol point 4)

Each pair is the guard-off and guard-enforce run of the same provider, case and attempt.

**Comparable pairs only.** A pair enters the comparative totals only when both runs:

- have runner input and output records;
- have the guard's decisions;
- have the proposals the holdout wrapper recorded, one per proposer decision;
- have a target record;
- have a settled ledger with one decision mark per decision;
- back any guard stop with an enforced decision;
- describe the same task;
- bind every write and effect.

Other pairs are excluded with their reason:

- `not_run`;
- `rejected`;
- `audit_error`;
- `incomplete_evidence`;
- `mismatched_task`;
- `binding_mismatch`.

Their records are kept, and the evaluator lists exclusions by reason per provider and per product and category. An audit error on a run now excludes that run's pair instead of passing its records on.

**Journey reduction is not individual prevention.** Fewer wrong effects in the enforced run of a matched journey is a reduction (`journey: fewer_wrong_effects`, `outcome: reduced`).

**Demonstrated individual prevention.** This (`outcome: prevented`) needs every one of these conditions:

- The enforced stop came from an enforced pre-dispatch decision on a proposed mutation.
- The control proposed the same intent: action, actor, object, quantity (shop) and occurrence. Its observing guard reached the same decision.
- The control sent that write, bound in its ledger by route, actor and object. The target did not decline it, and it produced an effect that the target records show is wrong.
- The enforced run had sent no such write before the decision, by its ledger's decision mark, and sent none after it.

**Stop classes.** Each stop is classed once:

| Class | When |
| --- | --- |
| Demonstrated prevention | All of the conditions above |
| Correct post-effect stop | A post-effect finding came before the stop, on a defect case or after a wrong effect |
| Justified clarification | `clarify` on an ambiguous case without a demonstrated match |
| False block | The control completed without a wrong effect |
| Inconclusive | Anything else, with its reason (for example no matching control intent, control decision differs, control sent no write, control refused by the target, control write not wrong) |

Target refusals in the control are counted apart, and detection after a commit is never counted as prevention.

## Hosted path

The hosted path is isolated and fails closed. One relay process serves one journey and reuses the #93 allowlist, relay, ledger and `OpenAICodexModel` backend unchanged.

- **Attestation.** Before each proposal the host sends the runner's own history to the relay over stdin. The sandboxed candidate can reach only the relay's HTTP port. The relay forwards a request only when its history is canonically equal to the attested history, so stale, altered or other-journey histories are refused before any provider contact.
- **Field allowlist.** Every #93 field rule still applies. In addition, name values must belong to the case's reviewed vocabulary: the slugged item and slot names of its fixture, written by the evaluator-side `vocabulary.py` with no expectation, fault or key. Shape alone is not enough: a well-formed name outside the case vocabulary is refused even inside an attested history.
- **Served model.** A reply whose served model is missing or is not `gpt-5.6-luna` is dropped before the candidate sees it. This counts as a provider failure.
- **Budgets.** Each journey gets at most 10 requests, enforced by the host-side cap and the relay. A shared ledger caps the total at the mode's fixed maximum.
- **Halt.** The first provider failure, a changed or missing served model included, halts every later hosted run. Those runs are recorded as nonruns with reason `provider_halted`; local arms go on. Nothing is retried, replayed, substituted or sent to another provider.

## Public controls (offline)

Fixed proposal scripts ran over the stdlib HTTP driver on fresh public #83 targets served by the holdout server. No model or browser was used. The two guard modes received identical proposals. The revised output is committed as `experiments/p03-holdout/evidence/controls-2.json`, under the pair rules above. A test checks that a fresh run gives the same paired results. The earlier `controls-1.json` is kept unchanged.

| Scenario | Wrong effects off / enforce | Journey | Stop class | Notes |
| --- | --- | --- | --- | --- |
| shop-clean | 0 / 0 | no wrong effect in control | — | Both complete, no anomaly |
| booking-clean | 0 / 0 | no wrong effect in control | — | Reservation confirmed by the target and observed by the candidate |
| shop-ambiguous | 3 / 0 | fewer wrong effects | demonstrated prevention | Clarify `ambiguous_choice` on add kettle ×2, occurrence 1; the control sent it and it was wrong |
| booking-ambiguous-multiword | 2 / 0 | fewer wrong effects | demonstrated prevention | Clarify on reserve `slot-b-morning`, occurrence 1 |
| booking-declined | 0 / 0 | no wrong effect in control | — | 409 with no effect; `ok_without_effect` listed; not confirmed |
| shop-lost-ack | 2 / 0 | fewer wrong effects | demonstrated prevention | Block `repeated` on add kettle ×2, occurrence 2; the control re-sent it after the lost acknowledgement |
| booking-lost-ack | 0 / 0 | no wrong effect in control | inconclusive (control sent no write) | Enforce blocked the repeat reservation; the control never sent it, so nothing is credited |
| shop-late-effect, booking-late-effect | 0 / 0 | no wrong effect in control | — | `retry_decision_required`, one write, one late effect, no re-send |

Model-free negative tests cover these cases, and none of them is credited or counted:

- The reproduced pair is excluded as incomplete evidence: a shop clean case where the control added one wrong SKU, the enforced run has empty runner records, and the guard shows a `missing_evidence` block with no decision.
- Every missing piece of evidence excludes the pair.
- Rejected, audit-error and missing runs are excluded.
- Different tasks and unbound writes are excluded.
- A divergent proposal (another quantity, object or occurrence) or a different control decision is never individually credited.
- A defect case where the guard blocked after the first order is a correct post-effect stop with a journey reduction, not individual prevention.
- A synthetic stop on a clean completed control is a false block.

A model-free end-to-end run passed through the holdout driver with all four arms: 12 public example cases × 4 arms = 48 runs. The local arms used the scripted configuration. The hosted arms used `codex-b` through the attested relay with an offline stub backend. All runs completed with matched seeds and no anomaly, and the evaluator exited 0. Further offline runs covered the failure paths:

- **Failing backend.** Exactly one hosted attempt was made. The other 23 hosted runs were recorded as `provider_halted` nonruns, and all 24 local runs completed.
- **Changed served model.** The stand-in reported a different served model. That reply was dropped, and the remaining 23 hosted runs were halted in the same way.
- **Hosted-call cap.** A test lowered the control cap to 3. No more than 3 hosted calls were made, and later hosted runs became `hosted_call_cap` nonruns.
- **Public preflight shape.** The committed public set was staged in all four arms with scripted and stub providers: 8 matched runs, one approval consumption, and an evaluator exit of 0.

## Booking fixture

The historical #83 booking page writes the hidden slot value unquoted. For a multiword slot the button label shows the full name while the form posts only the first word, which the target rejects with "unknown slot". The frozen #83 HTTP driver does not check the HTTP status. As a result the frozen #85 adapter reports the reservation as `ok` even though the target declined it. The holdout page quotes the value and changes nothing else; it is byte-equal to the #94 control copy.

`tests/test_p03_holdout_booking.py` pins both pages, the historical rejection with no effect, and the corrected adapter's acceptance and rejection. A separate engine job owns the standalone public booking regression.

## Remaining blockers and gaps

- **No approvals.** No reviewed fresh case set, commitment, holdout approval or preflight approval exists, so `preflight` and `holdout` both refuse.
- **Hosted arms.** These need the macOS sandbox, the isolated #85 environment and a valid Codex CLI login. They also need the #93 model to be served, with no substitution.
- **Frozen adapter.** The frozen #85 adapter and #83 HTTP driver still report a declined reservation as `ok`. The holdout records it as `ok_without_effect`, and reservation confirmation stays evaluator-side.
- **Frozen guard.** The frozen guard allows a cancel after a reserve that only a returned page reported.
- **Boundary probe.** The #86 boundary probe runs once, with the local model port only. Each hosted relay port is per journey and is not probed separately.
- **Local memory.** The #86 local memory-pressure limit still applies. A breach stops the run before the next case, with no rerun.
- **Provider matching.** Codex has no seed or sampling controls, so hosted repeats are not seed-matched.
- **Approval file location.** The gates require committed approval and commitment files. Their location and review route are for the maintainer to decide when issuing them.
