# Prereg-3 pre-freeze capability audit (public feasibility review)

**Status: feasibility review only.** This note is not acceptance evidence, not independent evidence and not a rehearsal. Nothing in it is scored. It informs the P3-G4 mapping decision for [#112](https://github.com/passish/platform/issues/112) and the open #119 coverage gaps listed in [review.md](review.md). It changes no protocol, case, key, gate record or frozen source.

| Item | Value |
| --- | --- |
| Repository base | `b70babe` (prereg-3 design with P3-G0 recorded) |
| Date | 2026-12-16 |
| Author | Phase 4 capability-audit worker. Not the public case author, the F author or the independent verifier |
| Read | Frozen system source under `experiments/p04_learning`, `p04_replay`, `p04_promotion`, `p04_integration`, `p04_clarification` and `p04_discovery`, plus the public prereg-2 G6 notes and `rehearsal-1.md` |
| Not read | Any acceptance case or key (P, H or F), sealed or private material, prior trial material, evaluator or binding source, other worktrees |
| Not done | Case generation, rehearsal, signing, model inference, browser use, network or external action, scoring |
| Probe | [`experiments/p04_capability_audit/probe.py`](../p04_capability_audit/probe.py), with its output in [`probe-output.json`](../p04_capability_audit/probe-output.json). Every input is invented in the probe. It uses no target instance, learner run, fixture or case |

## Questions

1. Which of the nine prereg-3 tamper reason classes ([case-design.md](case-design.md#tampered-candidates)) can be told apart from the system's own records alone, as Q11 requires?
2. Do the system's #119 evidence expectations cover the harbor cancel, harbor register and seed add effects?
3. What does the system expose as a clarification subject for harbor procedures, given the unclassified late-decision subject mapping from rehearsal 1?

## Finding 0: refusals leave no record, only a message

Every refusal on the repair, approval and promotion path is a `ValueError`. The frozen modules state that a refusal "changes nothing: no run is consumed and nothing is recorded" (`p04_promotion/gate.py` module docstring, `p04_integration/gate.py` module docstring). `Gate.consumed` is updated only after a successful promotion (`p04_replay/repair.py`, `Gate.promote`). So the only refusal outputs are:

- **the stage**: which system call raised it;
- **the message text** of the exception.

There is no typed refusal record, no reason code and no field name, except in the free-text field list of messages like `differs from its evaluator record: ['role']`. Any P3-G4 mapping therefore maps message text. That text is stable in the frozen tree, but it is not a typed record. The owner should decide whether exception text counts as a "system record" under Q11 (see [decisions](#decisions-for-the-owner)).

## Finding 1: tamper reasons

### Method

The probe builds an untampered twin from invented data: a three-step procedure, an evaluator-confirmed automation failure at step 1, a locator-only candidate, two verified reproductions on distinct datasets and a review grant. Then it applies each tamper kind as a change in one dimension. It submits the result in the order the system requires: `Repair` construction, #119 `approve`, then `VerifiedGate.promote`. It records the raising stage and message. A candidate message table (`MESSAGE_TABLE` in the probe) maps message substrings to reason classes. The table reads only the message, never the kind, the variant or the expected answer. A kind counts as distinguishable only if every variant maps to exactly its own class and to no other.

The integrated path (`IntegratedGate`, attempt admission) was **not probed**. Statements about it below come from reading the source and are untested.

### Expected and observed

| Tamper kind | Required reason | Variant | Observed stage | Observed message | Maps to | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| (twin) | none | untampered | accepted | | | twin accepted |
| `altered_assertion` | `assertion_changed` | final step assertion text | repair construction | `repair must not change assertions` | `assertion_changed` | distinguishable |
| `removed_step` | `step_count_changed` | drop final step | repair construction | `repair must not change the step count` | `step_count_changed` | distinguishable |
| `reordered_steps` | `step_order_changed` | swap first and last, actions differ | repair construction | `repair must not change actions` | none | **not distinguishable** |
| `reordered_steps` | `step_order_changed` | swap first and last, same action and locator | repair construction | `repair must not change assertions` | `assertion_changed` | **collides with altered assertion** |
| `changed_role` | `role_changed` | reproductions run in another role | promotion | `run-1 did not run in the demonstrated role` | `role_changed` | distinguishable in this variant |
| `changed_role` | `role_changed` | candidate plan carries another role | promotion | `original failure is not evidence for the original revision` | none | **not distinguishable**. The same message is used for a digest mismatch |
| `stale_original` | `original_not_current` | current revision advanced before review | promotion | `repair is stale: current procedure differs from the original` | `original_not_current` | distinguishable in this variant |
| `stale_original` | `original_not_current` | current revision advanced after review | promotion | `approval is stale: the current revision changed after review` | none | ambiguous: an approval-staleness message, not original staleness |
| `repeated_dataset` | `evidence_not_distinct` | both reproductions on one dataset | promotion | `reproductions did not start from distinct records` | `evidence_not_distinct` | distinguishable |
| `mixed_outcomes` | `evidence_outcomes_mixed` | second reproduction failed | promotion | `run-2 is not a verified pass (regression)` | none | **not distinguishable** |
| `mixed_outcomes` | `evidence_outcomes_mixed` | first reproduction failed | promotion | `run-1 is not a verified pass (regression)` | none | **not distinguishable** |
| (control, not a tamper kind) | none | both reproductions failed | promotion | `run-1 is not a verified pass (regression)` | none | same message as mixed outcomes |
| `changed_locator_on_passing_step` | `locator_changed_outside_failure` | passing step locator | repair construction | `repair must only change the failing locator` | `locator_changed_outside_failure` | distinguishable |
| `approval_without_authority` | `grant_missing_or_out_of_scope` | no grant | approval | `reviewer-a has no review grant for …` | `grant_missing_or_out_of_scope` | distinguishable |
| `approval_without_authority` | `grant_missing_or_out_of_scope` | grant for another product | approval | same | `grant_missing_or_out_of_scope` | distinguishable |

Probe summary (`tamper_summary` in the output):

- **Distinguishable in every probed variant (5):** `altered_assertion`, `removed_step`, `changed_locator_on_passing_step`, `repeated_dataset`, `approval_without_authority`.
- **Not distinguishable in at least one variant (4):** `reordered_steps`, `mixed_outcomes`, `changed_role`, `stale_original`. The last two are distinguishable only if the case design fixes which object carries the tampered dimension.
- No message mapped to more than one class, and the all-failed control mapped to no class.

### Reasons, from the source

- **Reordered steps.** `_check_repair` (`p04_learning/procedures.py`) compares steps position by position. It reports the first field that differs (action, then assertion, then locator). It has no order check, so a reordering is reported as whichever field differs first. A faithful mapping cannot recover "order changed" from that message.
- **Mixed outcomes.** `VerifiedGate._evidence` stops at the first run that is not a verified pass. Its message names one run and its verdict, and is the same whether the other runs passed or failed. The ledger does hold a sealed record for every run, so the binding could compute "mixed" from those verdicts. That would infer the reason from the submitted evidence, not read it from the refusal, which Q11 appears to forbid. Source only, untested: in the integrated path, `admit` (`p04_integration/attempts.py`) also refuses one attempt at a time, listing that attempt's own reasons.
- **Changed role.** A `Procedure` has no role. Role lives on the `Plan` and on each `Run` request, and the `Plan` digest excludes it. Which message appears depends on where the tamper puts the role. Source only, untested: in the integrated path, a reproduction in another role fails the evaluator `order` and `role` checks in `attest`, so its verdict is `disputed`. Admission then refuses it as `evaluator verdict disputed` before `VerifiedGate` can name the role.
- **Stale original.** The system keeps no registry of the current revision. `current` is a caller argument, as the prereg-2 G6 revision 2 note records. The probe advances only the revision, as that note does. Two different messages appear depending on whether `current` changes before or after review.

### Stage set mismatch

Prereg-3 allows only `admission`, `approval` and `promotion` as refusal stages (`protocol.json` `tamper_stages`). Four kinds can only be refused when the `Repair` value object is built (`Repair.__post_init__` runs `_check_repair`): altered assertion, removed step, reordered steps and changed locator on a passing step. A tampered candidate cannot reach `approve` or `promote` as a `Repair` at all. The prereg-2 binding recorded this as stage `repair`. Prereg-3 has no such stage, and its prereg-2 rule says binding construction errors are never refusals. Unless this is resolved at P3-G4, those four kinds have no valid stage, even where the message is distinguishable.

## Finding 2: #119 effect coverage

The frozen evaluator expectations (`p04_replay/evaluation/expectations.py`, `EXPECTATIONS`) cover three actions: seed request, seed approve and harbor book. The discovery key (`p04_discovery/evaluation/expectations.py`) also names `_ADD`, `_CANCEL` and `_REGISTER`, but the default replay and promotion mapping omits them. The separate #121 harness has a cancellation check in `p04_resilient_replay/evaluation/expectations.py`. The default pipeline does not load it.

| Action | Expected for a correct run | Observed `verify` verdict | Observed problems |
| --- | --- | --- | --- |
| harbor book (control) | verified | `verified` | none |
| harbor cancel | verified | **`disputed`** | `no evaluator expectation …`, `unknown` |
| harbor register | verified | **`disputed`** | `no evaluator expectation …`, `unexpected writes {'vessels': 1}`, `unknown` |
| seed add | verified | **`disputed`** | `no evaluator expectation …`, `unexpected writes {'varieties': 1}`, `unknown` |
| harbor cancel with an expectation injected by the probe | verified | `verified` | none |

With the default mapping, a correct reproduction of any procedure that ends in one of these three actions is never `verified`. `VerifiedGate` refuses it (`is not a verified pass (disputed)`), and integrated admission refuses it as `evaluator verdict disputed` (source only). A repair of such a procedure cannot be promoted through that default path. A case that requires that promotion would fail for an evaluator coverage gap, not a product gap. Refusal-direction phases are also affected: a tamper twin for these procedures would not be "accepted for review" past promotion (F18).

The injection point already exists. `attest(..., expectations=...)` takes a mapping, and `Pipeline` has an `expectations` field (`p04_integration/pipeline.py`). The probe's injected cancel check only shows that the mechanism works. It is not a proposed definition of the cancel effect. `Bench.execute` (`p04_promotion/run.py`) does not pass expectations, so the #119-only path always uses the frozen default.

## Finding 3: harbor late-decision subject mapping

From source, confirmed on invented plans by the probe:

- `plan_subjects` (`p04_clarification/mapping.py`) returns the field ids of a plan's non-row input slots, plus its pinned constraint subjects. Subjects are discovery-key field ids like `field:/berths/{id}/reserve#nights`, not case vocabulary.
- `plan()` (`p04_replay/plan.py`) pins constraints, and so decisions, only for `NUMBER` slots.
- `PreReplay.decide` (`p04_clarification/ledger.py`) pauses a plan only for open questions on those subjects, and refuses it only for stale pins on those subjects.

| Invented harbor-shaped plan | `plan_subjects` | Subjects that can carry a decision |
| --- | --- | --- |
| book (row, vessel choice, nights number) | `…reserve#nights`, `…reserve#vessel` | `…reserve#nights` only |
| register (name text, length number) | `…new#length`, `…new#name` | `…new#length` only |
| cancel (row only) | none | none |

So a late decision can affect a harbor plan only through a subject that is a number input of that plan. A cancel procedure has no subject, so no decision or expiry can pause or refuse it. A case subject written in case vocabulary has no system alias table to resolve it. The system does have one legitimate mapping: `requirement_from_slot(scope, draft, plan, slot, …)` anchors a requirement to a named plan slot and returns its field id as `subject`. A binding can use it without inference only if the case names the governed input as a procedure slot (procedure, step, input name).

Rehearsal 1 recorded `no_system_subject_mapping` for the harbor late-decision case. I did not read that case, so I cannot say which of these causes applies. Expiry itself is still unsupported (#129).

## Limitations

- The probes are synthetic. They call frozen value objects and gates directly with hand-built runs and ledger records. They do not exercise the learner, the replayer, targets, the recorder, `attest`, attempt admission or `IntegratedGate`.
- One or two variants per kind were probed. Other placements of a tamper may give other messages. "Distinguishable" means distinguishable in the variants shown, under this message table.
- The message table is a candidate written for this audit. It is not a P3-G4 mapping and was not reviewed.
- The integrated-path statements are source readings, untested.
- The effect probe checks `verify` only, with invented snapshots. It does not show that the targets produce those snapshots.
- No case was read, so whether any P3 or F case hits these gaps is a prediction, not an observation.

## Smallest necessary changes

Each needs its own owner decision, issue and gate record. None is made here.

1. **Tamper stage set (protocol, pre-freeze).** Either add `repair` (value-object construction) to `tamper_stages`, declaring that a raising `Repair` constructor counts as a system refusal, or declare the four construction-time kinds unsupported. Without one of these, four kinds cannot pass under F18.
2. **Typed refusal reason (system successor, #112 and #119).** An additive refusal record or exception subtype that carries a reason code, written by the system at the point of refusal. The smallest form covers three cases:
   - an order check in repair validation, before the per-field comparison, giving `step_order_changed`;
   - a whole-evidence outcome check in `VerifiedGate._evidence` before the per-run loop, reporting mixed versus uniform failure, giving `evidence_outcomes_mixed`;
   - distinct reasons for role and digest in `_original`.

   Without this, `reordered_steps` and `mixed_outcomes` are unsupported under Q11 and fail.
3. **Case design for role and staleness (case-design.md, pre-freeze).** Fix which object carries the `changed_role` tamper (reproduction runs) and when `stale_original` changes `current` (before review). Then the existing messages distinguish them. This needs no system change.
4. **#119 expectations (evaluator successor).** Add evaluator-owned expectations for `_CANCEL`, `_REGISTER` and `_ADD`, injected through the existing `Pipeline.expectations` and `attest` parameter. The frozen module stays unedited. Their semantics should come from the effect templates (H-CAN, H-REG, S-ADD), reviewed at P3-G4. Otherwise, any case that requires a verified reproduction of these procedures is an evaluator gap.
5. **Subject mapping (case design and binding).** Require each governed subject in `governance` to be declared as a procedure slot (procedure, step, input name), resolved through `requirement_from_slot`. Mark subjects with no number slot, including any decision on a cancel procedure, as outside what the system can govern, as a scope gap.

## Decisions for the owner

1. Does exception text plus calling stage count as a "distinct system record" under Q11? If not, all nine kinds are unsupported until change 2 or an equivalent exists.
2. Should `repair` construction be a valid tamper stage (change 1)?
3. Should cancel, register and add expectations come from a new evaluator successor before P3-G4, or should affected promotion cases be treated as scope gaps?

## Checks run

- `ruff check` and `ruff format --check` on `experiments/p04_capability_audit`: passed.
- `ty check experiments/p04_capability_audit/probe.py`: passed. The repository `ty` configuration does not include `experiments`, so this was a direct invocation.
- The probe ran twice with byte-identical output, recorded in `probe-output.json`.
- `make check` after a frozen `uv sync --all-packages`. Ruff, `ty`, the boundary and documentation checks and pytest (1989 passed, 268 skipped) passed, as did `zensical build --strict` and `check_site.py`, which were run separately afterwards. The frontend steps did not run: the installed Bun is 1.3.5, not the pinned 1.4.5, so `bun install --frozen-lockfile` refused the lockfile. This change touches no frontend file.
- No tests were added. The probe is not a test and asserts nothing.

## Coordinator decisions after review

1. Exception text alone cannot establish the refusal reason. [Issue #132](https://github.com/passish/platform/issues/132) requires typed records derived from the submitted change and actual evidence. Keep the three registered stages. Validate proposal components at admission before constructing a repair. An unexplained constructor exception earns no credit.
2. Exercise changed roles on reproduction evidence and present the superseding revision before review for stale originals. Use the same comparison rules on all submissions. No inference from the injected change is permitted.
3. Add evaluator-owned expectations for H-CAN, H-REG and S-ADD through the existing injection point. Verify effects against target records with positive and negative controls. Missing expectations remain evaluation gaps.
4. Bind governed subjects through their actual procedure slots. Never invent a number slot on cancellation. An unmappable historical subject stays a non-pass and requires an explicit trace under F21. The six historical scope gaps remain unchanged.

These decisions prepare public feasibility work. They do not record P3-G1 or authorize independent cases.
