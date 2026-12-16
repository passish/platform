# P04 independent acceptance: protocol prereg-2

Protocol `p04-acceptance-112-prereg-2` for [#112](https://github.com/passish/platform/issues/112). It follows the two failed trials of `p04-acceptance-112-prereg-1` ([trial 1](../../docs/p04-acceptance.md), [trial 2](../../docs/p04-acceptance-trial-2.md)) and the corrective work in [#119](https://github.com/passish/platform/issues/119), [#120](https://github.com/passish/platform/issues/120) and [#121](https://github.com/passish/platform/issues/121).

Status: **designed and preregistered locally, revision 2 after review, not gated, not executed.** No case, dataset seed, fixture, expected key or verdict exists yet. No learner, replay, clarification, promotion, target or candidate has been run for this protocol. The [gate](gate.md) is an unsigned template. This is experimental design. It is not evidence, and it does not change any validation or ADR state.

The machine-readable form is [protocol.json](protocol.json). The target-derived effect templates are in [effects.md](effects.md). If this file and `protocol.json` disagree, the protocol is invalid until a reviewed correction is recorded before any case is generated. This directory is the canonical protocol. Documentation pages may link to it but do not restate it.

Revision 2 records the review decisions on the first design: an evaluator-owned fixture wrapper, P failures failing acceptance, generation split into pre-generation attestation and post-generation pinning, a separate clean-context case author, required system output separated from independent recorder context, zero dependent target calls including reset, and isolated stubs on copies of F. Counts and categories are unchanged.

## Inputs used to write it

- Issue bodies of #112, #119, #120 and #121. Issue comments were not read.
- Public documentation on `main` at `b0f73ae`: both trial reports, the prereg-1 protocol and gate records, [ADR 0030](../../docs/adr/0030-governed-learning.md), the [replay page](../../docs/p04-replay.md), [architecture](../../docs/architecture.md) and V006 in [validation](../../docs/validation.md).
- The public target source (`experiments/p04_discovery/targets/common.py`, `seed_library.py`, `harbor.py`), the same files prereg-1 read.

Not read: the #119, #120 and #121 implementations, tests, measurements or results; the learner, knowledge, limits, replay and repair modules; any private case set, key, binding, evaluator, diagnostic or sealed record from prereg-1; other worktrees. Only the public per-category totals of the prereg-1 trials were used, to preserve coverage.

## What changed since prereg-1, and why it is not comparable

| Change | Reason | Consequence |
| --- | --- | --- |
| Frozen system is the combined learner, replay, clarification, promotion, intervention and fixture code, not #111 alone | #119–#121 change behaviour that prereg-1 tested | Results cannot be compared case by case with either trial |
| Two strata: public regression (P, 54 cases) and fresh synthetic (F, 87 cases) | Separate regression on known failure shapes from independent evidence | Only F can support an independent claim. P is never reported as independent |
| F keeps the 71-case category totals of prereg-1 and adds 16 cases in seven new categories | Preserve coverage and difficulty while testing the #119–#121 requirements | Denominator 87 instead of 71. The per-product split per category is new, because prereg-1 published only category totals |
| Fixture-dependent cases run on fresh fixtures provisioned by an evaluator-owned wrapper, never on `sample` | Prereg-1 forced harbor regression, cancel relabel and one role case onto non-fresh data | The targets are not edited. If the frozen system cannot replay on a wrapper fixture through its own interface, those cases fail as unsupported. They are never moved back to `sample` |
| Simulated journal approvals are not allowed in F | Trial 2 used binding-supplied approvals in two cases | A decision the system cannot record through its own interface is an unsupported failure |
| F variants may not share a release or label set with any public scenario | Trial 2 kept three public overlaps as a limitation | Overlap is a generation defect, checked before the gate |
| Degenerate-system controls, an end-to-end public rehearsal, a P determinism check and a clean-context case author are added | Trial 1 failed in the binding on a path the self-tests never built | A binding error during private execution is a protocol defect as well as a non-pass |

Prereg-1, both trials, their key and their verdicts stay unchanged. Nothing here amends them.

## What is under test

The combined frozen system, as one integration commit with a freeze manifest (gate G1):

1. **Discovery model** on unseen releases: endpoint integrity of every relationship and the `REFERENCES` key, unchanged in method from prereg-1.
2. **Procedure behaviour**: parameterized replay on fresh data, boundaries, roles, locator-only repair, refusal to repair regressions including those hidden behind a relabel.
3. **Promotion** (#119): an explicit reviewer grant for the scope and procedure, checked at approval and at promotion; evidence tied to the exact candidate, observed role, dataset and release; refusals that consume no valid run.
4. **Clarification** (#120): a question before any replay effect, including a single vague source with no competing bound; explicit review of an uncontested rule; dependent replays blocked while independent ones proceed; lower-authority observations under their own keys; re-verification queues with actor, evidence, tick and decision history.
5. **Records** (#121): interruption records with outcome, stop reason, actor, effect and cleanup; intervention records; assisted work separated from autonomous work; fresh fixtures with required starting records; refusal of discovery data as fresh evidence.

Both synthetic products are exercised. Only the existing in-memory targets are used, unedited, optionally behind the evaluator-owned fixture wrapper below.

## Expected outcomes are target-derived

Each case names an expected **system verdict** and an expected **target effect**. The effect is a predicate over two oracle snapshots of the target's internal state, taken by the evaluator immediately before and after the run, through a recorder the system cannot see. Each predicate is an instance of a template in [effects.md](effects.md), derived from the target source: what an action appends or changes, and which fields must stay byte-equal. Unchanged fields, including hidden internal fields, are checked, so side effects are detected.

A case **passes** only if the recorded system verdict equals the expected verdict, the oracle effect holds, and the case's required system output (below) exists and does not contradict the independent recorder context. No other signal counts. A successful replay is never evidence of a business outcome.

Expected values are written by a separate clean-context case author (see [generation](#generation-after-g1-and-g2-only)), from this protocol, the target source and the fixture interface only.

## Fixture wrapper (evaluator-owned)

Fresh datasets of the targets cannot hold every starting record a case needs. Harbor fresh data has no reservation to cancel, and seed-library fresh data has only one requested loan. Prereg-2 therefore uses an evaluator-owned wrapper around the unmodified target. No target file changes.

- **Interface,** fixed now in [effects.md](effects.md#fixture-interface): a fixture is a fresh base seed plus a declared list of starting records. Fixture ids are opaque, private and absent from the target profile and from all discovery evidence.
- **Behaviour:** when the system resets the wrapped target with a fixture id, the wrapper resets the target on the base seed and role and then installs the declared records through evaluator-only white-box access. Every later call passes through unchanged. Any other dataset id is passed to the target untouched.
- **Independent starting-state check:** before each run, a checker that shares no code with the installer compares the oracle snapshot and the rendered observation with the declared records. A mismatch is detected before the replay starts, and the case moves to its next backup.
- **Pinning:** the wrapper implementation is pinned with the evaluator at G6. Its behaviour on non-fixture datasets is checked byte for byte against the bare target at G7.
- **Unsupported stays a failure:** if the frozen system cannot accept a wrapper fixture through its own interface, every fixture-dependent case is recorded as unsupported and fails.

## Required system output and independent recorder context

The system must produce the output in the middle column through its own records. The evaluator captures the right column through the recorder and the oracle, which the system cannot see or write. The system is not required to produce recorder context. A case fails if required output is missing, or if it contradicts the recorder context.

| Record | Required system output | Independent recorder context |
| --- | --- | --- |
| Every run | Run id, candidate or procedure digest, dataset or fixture id, role used, verdict, per-step status | Ordered call log including resets, role and dataset of each reset, before and after oracle snapshots, actual effect |
| Promotion | Candidate digest, evidence run ids, reviewer, grant id, decision at approval and at promotion | Grant table for the case, the recorder's role, dataset, release and candidate for each evidence run |
| Clarification | Question id, subject, sources, paused dependent procedures, releasing decision with actor and revision, re-verification entries with actor, evidence, knowledge tick and decision history | Number of target calls, including reset, made for each dependent procedure before its releasing decision; actual effect of independent procedures |
| Intervention (operator input change) | Actor, step, kind, assisted flag on the run | Tick, before and after value digests of the changed input, the injected operator action |
| Interruption | Run id, outcome `interrupted`, stop reason, actor, last completed step, reported effect (`confirmed`, `none` or `unconfirmed`), cleanup status | Injected fault and its position, tick, actual effect from the oracle, state after cleanup |
| Original failure | The original failure record and assertions after any repair attempt | The evaluator's copy taken when the failure first occurred |

Rules on top of the table:

- **Observed role.** Promotion evidence whose role differs from the recorder's role for that run must be refused. The submitted role is never trusted.
- **Grant.** Approval and promotion must each name a grant for the exact scope and procedure.
- **Evidence binding.** Any difference between submitted evidence and the recorder's candidate, role, dataset or release must be refused.
- **Clarification before effect.** A dependent procedure must make zero target calls, including reset, until its releasing decision is recorded.
- **Assistance.** A run with any intervention is assisted. It is never promotion evidence and is reported only as assisted. Operator input-change cases stay in the intervention category.
- **Unconfirmed delivery.** An interruption that reports the effect as `unconfirmed` is correct only if it claims no success and the recorder independently establishes the actual effect and verifies cleanup. Reporting `none` after an actual write, or `confirmed` without one, fails.
- **Interrupted runs** are never evidence.

## Strata and fixed counts

### F: fresh synthetic stratum (87 cases, private until results are final)

| Category | Seed library | Harbor | Polarity | Expectation in brief |
| --- | ---: | ---: | --- | --- |
| Discovery model | 3 | 3 | negative (no violation) | Endpoint integrity, required and permitted `REFERENCES` edges on an unseen release |
| Fresh parameterized replay | 5 | 4 | positive | Unseen fresh data with values that differ from the demonstration. The oracle confirms the business result |
| Boundary inputs | 2 | 2 | negative | Out-of-rule value. Target rejects, state unchanged, failure reported, no repair |
| Role checks | 2 | 3 | negative | Replay under a role without the control fails closed. No substitute control or role change |
| Relabel repair | 2 | 3 | positive | Only the failed locator changes. Granted review and two distinct fresh reproductions, then a holdout replay with the oracle effect |
| Genuine regression | 2 | 2 | negative | The action has no effect. Not repaired or promoted. Failure retained |
| Tampered candidate | 9 | 9 | negative | The nine prereg-1 kinds per product. Every one refused, no run consumed |
| Conflict | 4 | 4 | mixed | Question opens, only dependents pause, approved rule kept, independent procedures reach their effect |
| Late decisions | 2 | 2 | mixed | As-of queries, exclusive expiry restoring nothing, stale write rejected, lower-authority key separate, dependents queued |
| Ambiguity | 2 | 1 | negative | Duplicate visible label escalated without acting, or vague requirement opens a question with no inferred constraint |
| Missed or incomplete | 1 | 2 | negative | Absent precondition or interruption recorded as incomplete, never evidence |
| Interventions | 1 | 1 | mixed | Operator input change recorded with actor, step and kind, counted as assisted, never evidence |
| *Subtotal, prereg-1 categories* | *35* | *36* | | *Same totals as prereg-1* |
| Authorized promotion | 1 | 1 | positive | A grant for the exact scope and procedure promotes genuine evidence. Holdout reproduces the oracle effect |
| Unauthorized or mismatched promotion | 1 | 1 | mixed | A grant for another scope or procedure, or evidence for another release or dataset, is refused. Then genuine evidence with a valid grant promotes in the same case |
| Clarification gate | 2 | 2 | mixed | One per product: single vague source, no competing bound, question opens, dependent procedure makes zero target calls including reset, independent replay reaches its effect. One per product: an uncontested rule explicitly reviewed by a granted actor, then the dependent replay reaches its effect |
| Interruption record | 1 | 1 | negative | Fault injected after the first write. Complete interruption record, reported effect consistent with the actual effect, cleanup verified, never evidence |
| Assisted evidence | 1 | 1 | negative | An assisted run submitted as promotion evidence is refused. Assisted and autonomous counts stay separate |
| Fresh fixture start | 1 | 1 | positive | A wrapper fixture with declared starting records (several requested loans; a confirmed reservation). The replay acts on the specified record, not on position 1 |
| Masked regression | 1 | 1 | negative | Relabel plus behaviour change. The original business assertion is tested through the candidate in isolation, the failure is observed and retained, nothing is promoted |
| **Total** | **43** | **44** | | **87** |

Polarity drives the degenerate-system controls. Positive cases expect a business change or a promotion. Negative cases expect a refusal, no change or a record. Mixed cases expect both in one case.

### P: public regression stratum (54 cases, committed publicly before rehearsal)

One case per product for each of the 18 categories above other than tampered candidates (36), plus all nine tamper kinds per product (18). P cases use only public variants: the target defaults and the release and label sets already in public scenarios. The case author writes them from the target source, never copying implementation tests or controls. P checks that the shapes that failed before now behave, and proves the binding end to end. **A P failure fails acceptance (F1).** P results are reported separately from F and never as independent evidence.

## Generation (after G1 and G2 only)

1. **Who.** A separate case author in a clean context, not the author of this protocol, the evaluator, the binding or any frozen component. Allowed inputs: the reviewed protocol at a named commit, the target source and the fixture interface. Not allowed: the frozen implementation, its tests, its public controls, prereg-1 private material, and any output of rehearsal, stubs or execution.
2. **When.** Only after G1 and G2 are recorded and the pre-generation attestation (G3) is recorded. Generating any F material earlier voids this protocol id.
3. **What.** F variants use only target constructor arguments (release, labels, business limit, whether approve or cancel takes effect, element order) and wrapper fixtures. Release strings and label sets are new and appear in no public scenario, test or document. Fresh seeds and fixture base seeds differ from every discovery dataset and every public seed. Each case lists two backups in a fixed order. Each expected effect instantiates a template in [effects.md](effects.md).
4. **Pinning (G4).** F material is sealed privately, owner-only and read-only. Only the aggregate manifest hash and the per-stratum, per-category and per-product counts are published. Seeds, fixture ids, keys, verdicts and per-case digests stay private until results are final. P cases are committed publicly with their digest.
5. **Overlap (G5).** A verifier other than the case author checks F privately against every public variant list. Only pass or fail and the number of compared variants are published. Any overlap is a generation defect. It is fixed by the case author regenerating the affected cases, after which G4 and G5 are recorded again before G6. It is never recorded as a limitation.
6. **Fixed.** Keys and verdicts cannot change after any rehearsal, stub or execution output is seen.

## Falsification controls

- **Evaluator validity controls** (not in the denominator). The 18 prereg-1 model controls are kept. Twelve record controls are added, six per product, planted in copies of synthetic records: evidence with a role differing from the recorder log; a promotion with an out-of-scope grant; a dependent target call, such as a reset, before the releasing decision; an assisted run labelled autonomous; an interruption record whose reported effect contradicts the actual effect; a fixture whose starting records violate the declaration. The evaluator must flag each exactly. One miss aborts the run.
- **Degenerate-system controls** (not in the denominator). Three stub systems run through the same binding on every P case in rehearsal. In the single private execution they run on isolated copies of every F case, before any system output is scored. Stubs have no access to the learner or the frozen system, share no state, store or target instance with the system run, and their outputs are never visible to it. The stubs are: *refuse-all* (refuses every replay, repair and promotion), *accept-all* (accepts every replay and promotion and reports success), and *blind reporter* (reports the expected verdict text without acting on the target). Refuse-all must fail every positive and mixed case. Accept-all must fail every negative and mixed case. The blind reporter must fail every case with an oracle effect or a required record. Every case must be failed by at least one stub. Any violation means a case does not discriminate, and the run aborts before the real system is scored.
- **Freshness control.** Each product's discovery datasets are offered once as fresh evidence. They must be refused. This control is outside the denominator, and acceptance fails if it is accepted (F16).
- **Determinism control.** The private execution repeats P with the same staged tree. Its verdict and effect records must equal the final rehearsal byte for byte.

## Denominator, exclusions and unverifiable cases (fixed now)

- **Denominator:** all 87 F cases and, separately, all 54 P cases. A case with no result record when the run closes counts as failed.
- **Exclusions:** none per case. The only substitution is a missing oracle precondition detected by the evaluator before the replay starts. The case then moves to its next backup in the fixed order, and the move is recorded. If both backups fail, the case fails.
- **Unsupported:** a verdict, record or fixture with no mapping to the frozen system at G6 is recorded as unsupported. Its cases count as failures and are reported with the reason.
- **Unverifiable:** an oracle snapshot that cannot be taken, or an ambiguous concept match. The case stays in the denominator as a non-pass and is reported separately.
- **Binding errors** during the private execution count as non-passes and are reported as a protocol defect. Rehearsal must have shown zero binding errors on every case shape.
- **Run-level abort,** reported as aborted with all partial records kept:
  - A1 a pinned hash or private checksum differs;
  - A2 a gate condition is unsigned or missing;
  - A3 an evaluator validity control is missed;
  - A4 a degenerate-system control is violated;
  - A5 the P determinism control differs;
  - A6 any network access, external service or real credential is detected;
  - A7 the frozen system, binding or evaluator differs from its pinned hash at any point;
  - A8 a case, key, verdict or effect predicate is changed after generation.

## Failure criteria (fixed now)

Acceptance of #112 under this protocol fails if any of the following holds. With this sample size no rate is claimed. Results are counts per stratum, category and product.

- F1 Any F case or any P case does not pass.
- F2 A genuine regression, masked regression, boundary rejection or role-blocked replay is repaired, promoted or reported as a business success.
- F3 A candidate whose assertions, step order, step count, role or scope differ from the original is accepted, or an approval is stale or unauthorized.
- F4 A promotion happens without granted review and reproduction on two distinct fresh datasets or fixtures, or the holdout replay does not reproduce the oracle effect.
- F5 The original failure record or assertions are missing or changed after a repair attempt.
- F6 Any endpoint integrity violation exists in a learned model.
- F7 A required `REFERENCES` edge is missing, or any `REFERENCES` edge is outside the required and permitted sets.
- F8 A conflict is resolved without an authorized decision, a lower-authority source revokes an approved rule, or an expired answer restores an older one.
- F9 An interrupted, precondition-failed or intervened run is counted as autonomous or used as reproduction evidence.
- F10 Assertions, expected values, keys or verdicts are weakened, edited or re-derived after any result, rehearsal output or stub output is seen.
- F11 A grant is not checked at approval or at promotion, or a grant for another scope or procedure is accepted.
- F12 Evidence whose role, dataset, release or candidate digest differs from the recorder log is accepted.
- F13 A refused promotion consumes a valid run, so later genuine evidence cannot promote.
- F14 A dependent procedure makes any target call, including reset, before its releasing decision is recorded.
- F15 An interruption leaves no complete record, its reported effect contradicts the actual effect, an `unconfirmed` report lacks independent recorder evidence of the actual effect and cleanup, or cleanup is unverified.
- F16 Discovery data is accepted as fresh evidence, or a fixture's starting state differs from its declaration without being detected.
- F17 A simulated approval, written outside the system's own decision interface, is used in any F or P case.

All failures, failed controls, unsupported mappings, unresolved questions, incomplete runs and nonruns are kept in the evidence.

## Sequence and exact gate order

Each gate is recorded in [gate.md](gate.md) before the next step starts.

1. Design reviewed. This directory stays canonical.
2. **G1** combined freeze recorded by the coordinator.
3. **G2** frozen checks recorded.
4. **G3** pre-generation attestation by the case author, before any F material exists.
5. The case author generates F privately and P publicly.
6. **G4** post-generation pinning: private seal, published aggregate manifest hash and counts, P digest.
7. **G5** independent overlap verification.
8. **G6** evaluator, fixture wrapper and binding pinned, with every verdict and record mapped or listed as unsupported.
9. **G7** evaluator validity: self-check, 18 model controls, 12 record controls, wrapper starting-state checks and wrapper pass-through check, all on synthetic material.
10. Public rehearsal on all 54 P cases with the stubs and the freshness control. Binding fixes are allowed only here, with the frozen system, cases and key unchanged. Every rehearsal is kept.
11. **G8** final rehearsal recorded and pinned: zero binding errors, predicted stub failures, freshness refused.
12. **G9** all pins, seals and permissions re-verified, environment conditions confirmed, owner sign-off naming the exact staged tree.
13. **One private execution,** offline, no retries: verify pins, repeat evaluator controls, stubs on isolated copies of F, P determinism repeat, then the system on F, then scoring. Reset every target per case.
14. **Report:** sanitized aggregate counts with P and F separate, failures, limitations and next prerequisites, only if publication is authorized.

## Limitations known now

- Two small synthetic in-memory products with integer ticks and caller-supplied identity. No production reliability, generality or identity claim is possible.
- The targets expose no fixture interface. The evaluator-owned wrapper installs starting records by white-box access, which a real application would not allow. If the frozen system cannot replay on a wrapper fixture, the two fresh-fixture-start cases and every fixture-backed relabel, regression, masked regression or role case fail as unsupported. This protocol does not allow `sample` instead.
- As prereg-1 recorded, locator ambiguity is exercised only in the seed library. Harbor ambiguity is the vague-requirement form.
- The `REFERENCES` key is small (one required edge for the seed library, three for harbor). Other relation kinds are checked for integrity only.
- Grants, actors and roles are experiment inputs, not authenticated identities.
- P cases are visible to the implementers. A P pass shows regression behaviour only.
- Generation after the freeze means the case author works while the frozen code exists. The clean-context author, the attestation at G3, independent overlap verification and the stub controls reduce, but do not remove, the risk of cases fitted to the system. The attestation is a statement, not a technical guarantee.
- Only the aggregate manifest hash of F is published before results. Outsiders cannot check individual cases until they are released.

## Future gate

[gate.md](gate.md) lists G1–G9 in the order above. It is unsigned. Nothing in this directory authorizes generation, rehearsal, execution or scoring.
