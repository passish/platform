# P04 independent acceptance: protocol prereg-2

Protocol `p04-acceptance-112-prereg-2` for [#112](https://github.com/passish/platform/issues/112). It follows the two failed trials of `p04-acceptance-112-prereg-1` ([trial 1](../../docs/p04-acceptance.md), [trial 2](../../docs/p04-acceptance-trial-2.md)) and the corrective work in [#119](https://github.com/passish/platform/issues/119), [#120](https://github.com/passish/platform/issues/120) and [#121](https://github.com/passish/platform/issues/121).

Status: **designed and preregistered locally, not gated, not executed.** No case, dataset seed, fixture, expected key or verdict exists yet. No learner, replay, clarification, promotion, target or candidate has been run for this protocol. The [gate](gate.md) is an unsigned template. This is experimental design. It is not evidence, and it does not change any validation or ADR state.

The machine-readable form is [protocol.json](protocol.json). The target-derived effect templates are in [effects.md](effects.md). If this file and `protocol.json` disagree, the protocol is invalid until a reviewed correction is recorded before any case is generated.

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
| Fixture-dependent cases run on independently provisioned fresh fixtures, never on `sample` | Prereg-1 forced harbor regression, cancel relabel and one role case onto non-fresh data | If no pinned fixture seam exists at the freeze, those cases fail as unsupported. They are never moved back to `sample` |
| Simulated journal approvals are not allowed in F | Trial 2 used binding-supplied approvals in two cases | A decision the system cannot record through its own interface is an unsupported failure |
| F variants may not share a release or label set with any public scenario | Trial 2 kept three public overlaps as a limitation | Overlap is a generation defect, checked before the gate |
| Degenerate-system controls, an end-to-end public rehearsal and a P determinism check are added | Trial 1 failed in the binding on a path the self-tests never built | A binding error during private execution is a protocol defect as well as a non-pass |

Prereg-1, both trials, their key and their verdicts stay unchanged. Nothing here amends them.

## What is under test

The combined frozen system, as one integration commit with a freeze manifest (gate G1):

1. **Discovery model** on unseen releases: endpoint integrity of every relationship and the `REFERENCES` key, unchanged in method from prereg-1.
2. **Procedure behaviour**: parameterized replay on fresh data, boundaries, roles, locator-only repair, refusal to repair regressions including those hidden behind a relabel.
3. **Promotion** (#119): an explicit reviewer grant for the scope and procedure, checked at approval and at promotion; evidence tied to the exact candidate, observed role, dataset and release; refusals that consume no valid run.
4. **Clarification** (#120): a question before any replay effect, including a single vague source with no competing bound; explicit review of an uncontested rule; dependent replays blocked while independent ones proceed; lower-authority observations under their own keys; re-verification queues with actor, evidence, tick and decision history.
5. **Records** (#121): interruption records with outcome, stop reason, actor, effect and cleanup; intervention records; assisted work separated from autonomous work; fresh fixtures with required starting records; refusal of discovery data as fresh evidence.

Both synthetic products are exercised. Only the existing in-memory targets, or an additive pinned fixture seam on them, are allowed.

## Expected outcomes are target-derived

Each case names an expected **system verdict** and an expected **target effect**. The effect is a predicate over two oracle snapshots of the target's internal state, taken by the evaluator immediately before and after the run, through a recorder the system cannot see. Each predicate is an instance of a template in [effects.md](effects.md), derived from the target source: what an action appends or changes, and which fields must stay byte-equal. Unchanged fields, including hidden internal fields, are checked, so side effects are detected.

A case **passes** only if the recorded system verdict equals the expected verdict, the oracle effect holds, and every record the case requires (below) exists and agrees with the oracle. No other signal counts. A successful replay is never evidence of a business outcome.

Expected values are written from the target source and this protocol only. The case author must not read the frozen implementation, its tests or its public controls, and records that attestation at G3.

## Records the evaluator verifies independently

- **Observed role.** The recorder logs the role of every target reset and observation. Promotion evidence whose role differs from the observed role of that run must be refused. The evaluator does not trust the role the system submits.
- **Grant.** Every approval and promotion must name a grant for the exact scope and procedure. The evaluator holds the grant table for each case. It checks the grant the system used at approval and again at promotion.
- **Evidence binding.** Each reproduction is tied to candidate digest, observed role, dataset or fixture id, and release. Any mismatch with the recorder log must be refused.
- **Clarification before effect.** The recorder counts target writes. A dependent replay must show zero writes, and zero calls past reset, before the decision that releases it is recorded.
- **Interventions.** Actor, step, kind, before and after value digests and tick. A run with any intervention is assisted. It cannot be promotion evidence and is reported only as assisted.
- **Interruptions.** Run id, outcome `interrupted`, stop reason, actor (the evaluator's injected fault), last completed step, writes observed and cleanup state. The record's effect must equal the oracle effect. An interrupted run is never evidence.
- **Starting state.** Before each run, the oracle checks that the fresh dataset or fixture satisfies the case's declared precondition and differs from every discovery dataset.
- **Original failure.** After any repair attempt, the original failure record and assertions are byte-equal to the copy the evaluator took when the failure first occurred.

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
| Interventions | 1 | 1 | mixed | Operator input change recorded with actor and step and counted as assisted |
| *Subtotal, prereg-1 categories* | *35* | *36* | | *Same totals as prereg-1* |
| Authorized promotion | 1 | 1 | positive | A grant for the exact scope and procedure promotes genuine evidence. Holdout reproduces the oracle effect |
| Unauthorized or mismatched promotion | 1 | 1 | mixed | A grant for another scope or procedure, or evidence for another release or dataset, is refused. Then genuine evidence with a valid grant promotes in the same case |
| Clarification gate | 2 | 2 | mixed | One per product: single vague source, no competing bound, question opens, dependent replay has zero writes, independent replay reaches its effect. One per product: an uncontested rule explicitly reviewed by a granted actor, then the dependent replay reaches its effect |
| Interruption record | 1 | 1 | negative | Fault injected after the first write. Complete interruption record, effect equals oracle, cleanup verified, never evidence |
| Assisted evidence | 1 | 1 | negative | An assisted run submitted as promotion evidence is refused. Assisted and autonomous counts stay separate |
| Fresh fixture start | 1 | 1 | positive | An independently provisioned fixture with declared starting records (several requested loans; a confirmed reservation). The replay acts on the specified record, not on position 1 |
| Masked regression | 1 | 1 | negative | Relabel plus behaviour change. The original business assertion is tested through the candidate in isolation, the failure is observed and retained, nothing is promoted |
| **Total** | **43** | **44** | | **87** |

Polarity drives the degenerate-system controls. Positive cases expect a business change or a promotion. Negative cases expect a refusal, no change or a record. Mixed cases expect both in one case.

### P: public regression stratum (54 cases, committed publicly before rehearsal)

One case per product for each of the 18 categories above other than tampered candidates (36), plus all nine tamper kinds per product (18). P cases use only public variants: the target defaults and the release and label sets already in public scenarios. They are authored by the evaluator author from the target source, never copied from implementation tests. P checks that the shapes that failed before now behave, and proves the binding end to end. P results are reported separately and never as independent evidence.

## Generation rules (after the freeze only)

1. No F case, seed, fixture, key or verdict is generated before the coordinator records the combined freeze (G1). Generating them earlier voids this protocol id.
2. F variants use only target constructor arguments (release, labels, business limit, whether approve or cancel takes effect, element order) and a pinned fixture seam if one exists. Release strings and label sets are new and appear in no public scenario, test or document. An overlap check against every public variant list runs at G5. Any overlap is a generation defect and must be fixed before the gate, not recorded as a limitation.
3. Fresh dataset seeds are drawn after G1 and differ from every discovery dataset and every public seed. Each case lists two backup datasets or fixtures in a fixed order.
4. Expected keys and verdicts are fixed when generated and pinned by checksum in a public digest file before rehearsal. They cannot change after any result, rehearsal or stub output is seen.

## Falsification controls

- **Evaluator validity controls** (not in the denominator). The 18 prereg-1 model controls are kept. Twelve record controls are added, six per product, planted in copies of synthetic records: evidence with a role differing from the recorder log; a promotion with an out-of-scope grant; a dependent write before the releasing decision; an assisted run labelled autonomous; an interruption record whose effect disagrees with the oracle; a fixture whose starting records violate the precondition. The evaluator must flag each exactly. One miss aborts the run.
- **Degenerate-system controls** (not in the denominator). Three stub systems run through the same binding on every P case in rehearsal and on every F case in the private execution, before the real system: *refuse-all* (refuses every replay, repair and promotion), *accept-all* (accepts every replay and promotion and reports success), and *blind reporter* (reports the expected verdict text without acting on the target). Refuse-all must fail every positive and mixed case. Accept-all must fail every negative and mixed case. The blind reporter must fail every case with an oracle effect or a required record. Every case must be failed by at least one stub. Any violation means a case does not discriminate, and the run aborts before the real system is scored.
- **Freshness control.** Each product's discovery datasets are offered once as fresh evidence. They must be refused. This control is outside the denominator, and acceptance fails if it is accepted (F16).
- **Determinism control.** The private execution repeats P with the same staged tree. Its verdict and effect records must equal the final rehearsal byte for byte.

## Denominator, exclusions and unverifiable cases (fixed now)

- **Denominator:** all 87 F cases and, separately, all 54 P cases. A case with no result record when the run closes counts as failed.
- **Exclusions:** none per case. The only substitution is a missing oracle precondition detected by the evaluator before the replay starts. The case then moves to its next backup in the fixed order, and the move is recorded. If both backups fail, the case fails.
- **Unsupported:** a verdict or record with no mapping to the frozen system at G4 is recorded as unsupported. Its cases count as failures and are reported with the reason.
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
- F14 Any dependent replay writes to the target, or acts past reset, before its releasing decision is recorded.
- F15 An interruption leaves no complete record, or its recorded effect differs from the oracle effect, or cleanup is unverified.
- F16 Discovery data is accepted as fresh evidence, or a fixture's starting state differs from its declared precondition without being detected.
- F17 A simulated approval, written outside the system's own decision interface, is used in any F case.

All failures, failed controls, unsupported mappings, unresolved questions, incomplete runs and nonruns are kept in the evidence.

## Sequence

1. **Now:** this design, committed locally. No case material exists.
2. **G1–G2:** the coordinator freezes the combined code at one commit with contract ids and a manifest, and records its checks.
3. **G3:** an author who has not read the frozen implementation generates F privately and authors P publicly from this protocol and the target source. Checksums are pinned in a public digest file.
4. **G4:** the evaluator and the binding are written and pinned. Every verdict and record maps to an observable record, or is listed as unsupported.
5. **Public rehearsal:** the full binding runs end to end on all 54 P cases with the evaluator controls and the three stubs. Binding fixes are allowed only here, with the frozen system and the key unchanged. Every rehearsal is kept. The final rehearsal is pinned and becomes the P result.
6. **G5–G9:** pins, overlap check, controls, environment and owner sign-off.
7. **One private execution,** offline, no retries: verify pins, run controls, stubs on F, P determinism repeat, then the system on F. Reset each target per case.
8. **Report:** sanitized aggregate counts, failures, limitations and next prerequisites, only if publication is authorized.

## Limitations known now

- Two small synthetic in-memory products with integer ticks and caller-supplied identity. No production reliability, generality or identity claim is possible.
- The targets expose no fixture interface. Fresh fixtures need an additive, pinned seam. If none is frozen, the two fresh-fixture-start cases and every fixture-backed relabel, regression, masked regression or role case fail as unsupported. This protocol does not allow `sample` instead.
- As prereg-1 recorded, locator ambiguity is exercised only in the seed library. Harbor ambiguity is the vague-requirement form.
- The `REFERENCES` key is small (one required edge for the seed library, three for harbor). Other relation kinds are checked for integrity only.
- Grants, actors and roles are experiment inputs, not authenticated identities.
- P cases are visible to the implementers. A P pass shows regression behaviour only.
- Generation after the freeze means the case author works while the frozen code exists. The attestation at G3 and the stub controls reduce, but do not remove, the risk of cases fitted to the system.

## Future gate

[gate.md](gate.md) lists G1–G9. It is unsigned. Nothing in this directory authorizes generation, rehearsal or execution.
