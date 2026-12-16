# P04 governed replay: one decision history for questions and expiry (#134)

[Issue #134](https://github.com/passish/platform/issues/134) · [Issue #120](https://github.com/passish/platform/issues/120) · [Issue #129](https://github.com/passish/platform/issues/129) · [Issue #112](https://github.com/passish/platform/issues/112) · [ADR 0030](adr/0030-governed-learning.md) · [Clarification](p04-clarification.md) · [Decision expiry](p04-decision-expiry.md) · [Integration](p04-integration.md) · [BC03](contexts/bc03.md) · [BC04](contexts/bc04.md) · [BC05](contexts/bc05.md)

Scope: P04, BC03 to BC05. This page records an offline, deterministic experiment run on one host on 2026-12-17. It is experimental evidence. It is not product code, release evidence or an acceptance result. No model, browser, network, account, private case, acceptance case, evaluator, shared service or external effect was used. The targets, actors and rules are public synthetic examples, written by one author, so the results say nothing about unseen applications. That remains the job of #112.

## Summary

- #120 and #129 each read a different decision history. #120 `Clarifications` writes decisions to the frozen `Knowledge`, which reads them at a fixed far horizon and has no expiry. #129 `Decisions` keeps its own journal with exclusive expiry but opens no questions. A caller that picks either gate alone misses the other gate's holds. Both misses were reproduced on both targets (G10).
- This experiment adds `experiments/p04_governed_replay` (contract `p04-governed-replay-1`). It changes no earlier file. `GovernedDecisions` keeps statements, feedback, disputes, decisions and questions in one ADR 0030 journal on one clock. The frozen `Knowledge` supplies scope, authority grants, assertions and learner conflict questions only.
- A typed pre-replay interface, `GovernedPreReplay.clear`, returns a `Clearance` whose `Reason` keeps apart what both earlier interfaces merged: `expired`, `dispute`, `learner` and `diverged`. An explicit mapper narrows a `Clearance` to the unchanged #120 `ReplayDecision`, so the existing integrated pipeline and gate apply the same holds at replay, repair review and promotion without any change.
- An equal-authority disagreement after approval stays attributable. It is kept under its own key, overrides nothing and pauses dependent plans until an authorized answer. That answer either confirms the decision, in which case valid pins and evidence stay valid, or writes a new revision.
- Result of the first measurement after the freeze: on both targets, 12 of the 13 pre-set checks passed and **G8 failed**. The failure is in one frozen as-of expectation, not in the ledger. See [G8 failure](#g8-failure). It is kept as recorded. No revision was made.

## Public API

### `interface.py`

```python
class Reason(StrEnum):
    # pause: ambiguous, review, conflict, dispute, expired, learner
    # refuse: stale, scope, pin, diverged

@dataclass(frozen=True, slots=True)
class Hold:
    subject: str; key: str; revision: int; reason: Reason

@dataclass(frozen=True, slots=True)
class Clearance:
    gate: Gate  # the unchanged #120 Gate: proceed, pause, refuse
    procedure: str; digest: str; tick: int
    subjects: tuple[str, ...]; holds: tuple[Hold, ...]; reverify: tuple[str, ...]

class GovernedPreReplay(Protocol):
    def clear(self, plan: Plan, request: Request) -> Clearance: ...

def to_replay_hold(hold: Hold) -> experiments.p04_clarification.gate.Hold: ...
def to_replay_decision(clearance: Clearance) -> ReplayDecision: ...
```

The mapper copies the gate unchanged and maps fields one by one. Only the reason narrows: `dispute` and `learner` become `conflict`, `expired` becomes `review` (as in #129), and `diverged` becomes `stale`. An import-time check requires a mapping for every `Reason`.

### `history.py`

```python
class GovernedDecisions:
    def __init__(self, knowledge: Knowledge, limits: Limits | None = None) -> None: ...
    # properties: scope, now, limits, queue, log
    def grant(self, actor: str, subject: str) -> None: ...
    def advance(self, ticks: int) -> tuple[Reverification, ...]: ...
    def submit(self, requirement: Requirement, *, evidence=()) -> Retained: ...
    def approve(
        self, subject, rule, *, actor, read, seen, effective=None, expires=None, evidence=()
    ) -> Answer: ...
    def correct(
        self, subject, rule, *, actor, read, effective=None, expires=None, evidence=()
    ) -> Answer: ...
    def dispute(self, subject, rule, *, actor, read, evidence=()) -> Answer: ...
    def as_of(self, subject, *, effective, recorded) -> Decision | None: ...
    def in_force(self, subject) -> Decision | None: ...
    def revision(self, subject) -> int: ...
    def history(self, subject) -> tuple[Decision, ...]: ...
    def pin(self, subject) -> Constraint: ...
    def question(self, subject) -> Question | None: ...
    def open_question(self, subject) -> Question | None: ...
    def questions(self, subject) -> tuple[Question, ...]: ...
    def statement(self, key) -> Claim: ...
    def clear(self, plan, request) -> Clearance: ...  # GovernedPreReplay
    def decide(self, plan, request) -> ReplayDecision: ...  # #120 PreReplay, via the mapper
```

The following are reused unchanged: `Rule`, `Requirement` and `plan_subjects` from #120, and `Decision`, `Limits` and `Conflict` from #129. `model.py` adds `Question` with `QuestionKind` (`ambiguous`, `review`, `conflict`, `dispute`, `expired`), `Trigger`, `Action`, `Entry`, `Reverification`, `Answer` and `Retained`.

### `view.py` and `mapping.py`

- `HistoryView(Knowledge)` overrides only `decision` and `decision_revision`, answering from `GovernedDecisions.pin` at the current tick. The frozen replayer's admission check and the frozen repair gate's pin checks therefore read the same history as `clear`. Every measured attempt recorded `constraint(view, subject) == pin(subject)`.
- `repin(plan, history) -> Plan` pins each numeric slot subject to the history now. The record mappers (`clearance_record`, `question_record`, `entry_record`, `reverification_record` and `answer_record`) produce JSON evidence only. `decision_record` is the #129 mapper.

## Rules

- **One clock.** Every write records at `now + 1`, and `advance` lets time pass without a write. All type, limit, authority and revision checks run before any mutation, including the clock. A write on a subject whose own latest decision would lapse within that same step is rejected until the clock is advanced.
- **Statements.** An `inferred` or `observed` statement is kept under `<kind>:<subject>:<source>`. With no decision in force, it opens or revises `question:<subject>`. The question is `ambiguous` if any source is vague, `conflict` for differing rules and `review` for one rule. A source that restates replaces its earlier entry. With a decision in force, the statement decides nothing and opens no question. If it disagrees, it queues `lower-authority` re-verification. While a frozen learner question is open, the statement is retained only.
- **Authority.** Only an actor granted the subject (or `*`) in the frozen knowledge decides or disputes. Any other answer is kept as `feedback:<subject>:<actor>`, attributed and logged.
- **Answers.** `approve` answers the open question. `seen` must equal the question revision, otherwise `ValueError`. `read` must equal the latest decision revision, expired or not, otherwise `Conflict`. `correct` changes the decision in force when no question is open. A stale read raises `Conflict` and changes nothing.
- **Disputes.** `dispute` lets an equal-authority actor, other than the actor of the decision in force, name a different rule. It is kept under `dispute:<subject>:<actor>`, queues `dispute` re-verification and opens a `dispute` question. The decision stays recorded, and the pin and replay view still report it. An `approve` with the same rule, expiry and start confirms it with no new revision. Anything else writes a new revision.
- **Expiry.** A decision is in force for `effective <= t < expires`. When the latest revision lapses, no older revision revives. The dependent assertions are queued once (`expiry`, no actor), the log gets `expired`, and the question reopens. Its kind is `expired` until someone speaks, and `review` or `conflict` after that. The limits of #129 apply: `max_lifetime` 64 and `max_backdate` 8.
- **`clear`** is pure. It gives `refuse` for malformed pins (`pin`, the #120 1.1 checks), scope, a pin that differs from `pin(subject)` (`stale`) and a decision found in the frozen knowledge (`diverged`). It gives `pause` for an open question (its kind), a lapsed latest decision (`expired`) and a frozen learner question (`learner`). Otherwise it gives `proceed`. A subject that was never decided and has no question does not block.

## Freeze

| Contract | Commit | Content |
| --- | --- | --- |
| `p04-governed-replay-1` | `d884c68` | Model, interface, history, view, mappers, scenario, harness and `protocol.json` (limits, datasets, checks G1 to G13). `freeze.json` pins them, plus the contract test file, the claim and procedure contracts and the unmanifested `p04_integration` modules, by hash. The learner, replay, clarification, decision expiry, promotion and resilient replay files are checked against their own latest manifests. Contract tests used a hand-built plan and a generic port double only. No governed-replay code ran on a target before the freeze. |

The first measurement, committed as `85f90f9`, ran after the freeze with no change to any frozen file.

## Method

Each target runs three sessions on public synthetic data. They reuse the frozen #129 case, which itself reuses the #120 case: demonstrations without numeric statements, owner, intruder, observer, rules, peer and a lifetime of 6 ticks. The peer disputes with the #129 correction rule.

1. **Replay** (G1 to G10). A vague statement; a restated rule; stale, unauthorized and authorized answers; a concurrent stale correction and a peer dispute; a confirmation and a lower-authority observation; limit probes; the peer's correction with expiry; the expiry tick; a late observation and late feedback; a backdated corrected re-approval at both limits; negative controls; and finally a decision written directly into the frozen knowledge.
2. **Dispute at review and promotion** (G11). The integrated pipeline from `p04_integration`, the #111 relabel release, an original automation failure, `diagnose`, and two autonomous reproductions of the dependent candidate. Then a peer dispute, a confirmation, approval and promotion.
3. **Expiry at review and promotion** (G12). The same setup in a fresh session, with the first approval expiring after the reproductions. Then the corrected re-approval and a replay of the rebuilt candidate.

Every attempt goes through a counting port double (profile, reset and act) inside the evaluator-owned recorder from #111. Effects are counted from target records, recorder events and port calls, never from the replay record or the gate decision. The integrated gate and pipeline receive `GovernedDecisions` as their #120 `PreReplay`. The frozen replayer and repair gate receive `HistoryView`.

## Results

| Check | A (seed library) | B (harbor desk) |
| --- | --- | --- |
| G1 vague statement opens a scoped `ambiguous` question; dependent paused, independent passes at the same tick, other scope refused | pass | pass |
| G2 restated rule gives `review` rev 2; stale `seen` and `read` rejected without change; feedback attributed; approval rev 1; rev-0 plan stale; rebuilt plan passes | pass | pass |
| G3 concurrent stale correction raises `Conflict` without change; peer dispute kept and attributed, `dispute` question, rev 1 still pinned and viewed; plan paused, independent passes | pass | pass |
| G4 confirmation keeps rev 1, and the same rev-1 plan passes; disagreeing observation retained and queued, no question, plan passes and reports re-verification | pass | pass |
| G5 correction rev 2 with expiry; rev-1 plan stale; passes at tick 13, not in force at tick 14 = `expires`; one `expiry` entry; question reopens `expired`; no revival; history and as-of reads | pass | pass |
| G6 11 held attempts per target, each with 0 port calls (profile and reset included), 0 events and unchanged records; mapped decision equals the one `guarded_run` used | pass | pass |
| G7 independent plan passes at the ambiguous, dispute and expiry pauses | pass | pass |
| G8 late observation and feedback, limits, corrected backdated re-approval rev 3 and as-of reads | **fail** | **fail** |
| G9 negative controls, including `diverged` for a second history | pass | pass |
| G10 #129 `Decisions` alone proceeds while the question is open; #120 `Clarifications` alone proceeds on the rev-2 pin at the expiry tick | pass | pass |
| G11 dispute holds review and promotion; #119 alone would promote; after confirmation the same two runs promote once | pass | pass |
| G12 expiry holds review and promotion; no run consumed; corrected rev 2 lets the rebuilt candidate pass verified; old runs still refused | pass | pass |
| G13 two passes identical, every pinned file unchanged | pass | pass |

On each target there were 20 replay attempts. Eleven were held, each with zero port calls:

- 5 paused at a question: ambiguous; review after feedback; dispute; and review with `expired`, after the late observation and after late feedback;
- 1 paused as expired, with the question of kind `expired`;
- 3 refused as stale: pinned to revisions 0 and 1, and to revision 2 at expiry, which also carries `expired`;
- 1 refused for scope;
- 1 refused as `diverged`.

The other 9 proceeded and passed with exactly one write each. The queue on each target is, as trigger/decision revision, `decision`/1, `dispute`/1, `lower-authority`/1, `correction`/2, `expiry`/2 (no actor, at the expiry tick) and `decision`/3. The log is opened, revised, feedback, approved, disputed, confirmed, retained, corrected, expired, revised and approved, in tick order, each entry with actor, question revision and evidence.

### Review and promotion

- **Dispute.** The candidate's further replay was `Held(pause)` with 0 port calls. `approve_admitted` and `IntegratedGate.promote` both refused with `#120 now gives pause for the candidate: ['conflict:<subject>']`. Evaluator seals, the attempt book, the frozen gate's consumed ids, all promotion lists, the replayer's runs and the history were unchanged. A throwaway #119 `VerifiedGate` reading the same `HistoryView` would have promoted. After the owner confirmed, the same two runs were approved and promoted to revision 2 with the original failure kept. Promoting them again was refused (`run-0003 was already used for a promotion`).
- **Expiry.** At the expiry tick the further replay was `Held(refuse)` with 0 port calls. Review and promotion refused with `#120 now gives refuse` and holds `review`, `review` and `stale`. No run was consumed. Here #119 alone, with the same view, also refuses (stale pin), because the view and the history agree. After the owner's corrected approval (revision 2), the rebuilt candidate replayed through the pipeline, passed and was verified with pin revision 2. The earlier runs were still refused as stale and stayed unconsumed.

### G8 failure

G8 failed on both targets in one sub-condition. Every other G8 part passed:

- the late observation revised the question to `review` and queued nothing;
- late feedback decided nothing, and both late attempts stayed paused;
- a lifetime of 65 and a backdate of 9 were rejected without change;
- the corrected re-approval was recorded as revision 3 with effective = recorded − 8 and expiry = effective + 64;
- the rebuilt plan passed;
- revision 2 applied at the start tick as known one tick before revision 3 was recorded, and revision 3 applied there as known when it was recorded.

The failing probe expected revision 2 to apply one tick before revision 3's effective tick. The protocol author assumed the late feedback would write a claim and advance the clock. It repeated the intruder's earlier value, so it wrote nothing. Revision 3 was therefore recorded at tick 16 instead of 17, and its backdated start (tick 8) fell on revision 2's own effective tick. At tick 7, revision 1 (no expiry, effective from tick 4) was in force. The ledger returned revision 1, which is the correct bitemporal reading, as a read-only diagnosis on both targets confirmed. The frozen expectation was wrong for this geometry. The ledger was not changed.

The failure is kept as recorded. `tests/test_p04_governed_replay_measurement.py` asserts it and its cause. A protocol revision could derive the expected as-of value from the recorded history instead of fixing it. That would be a post-hoc change of a criterion. It needs a new contract id, a recorded deviation and an owner decision, and has not been made.

## Limitations for #112

- **Public, one-author controls.** The targets, rules and expectations are public, and one author wrote them. The controls show that the combined rules discriminate on these inputs. They give no rate and no independent evidence.
- **Narrowing through the #120 interface.** The existing integrated gate accepts only the #120 `PreReplay`. Its refusals name `review` for an expiry and `conflict` for a dispute. Callers that need the distinction must call `clear` and read the typed `Reason`. The narrowing is measured and asserted.
- **Clock.** One integer clock that the caller advances. There is no wall-clock time, scheduler, persistence or concurrency control beyond the optimistic revision checks. `clear` and the replay must happen at the same tick. Nothing prevents a caller from advancing the clock between them.
- **Writes at the subject's own expiry tick** are rejected until `advance` has crossed it. A decision cannot be recorded already expired or effective in the future.
- **Disputes.** Any authorized actor, including the disputer, can answer a dispute. A dispute open when the decision lapses becomes a `review` or `conflict` of the disputed rule. There is no quorum or separation of duties.
- **Learner questions.** A frozen learner conflict question pauses dependent plans, but it cannot be resolved through this history. Answering it through the frozen `Knowledge` writes a second history, which `clear` refuses as `diverged`. The measurement therefore uses demonstrations without numeric statements.
- **Feedback before freshness.** An unauthorized answer is kept as feedback before the question revision is compared, so a stale unauthorized answer is still attributed.
- **Text and choice subjects** carry no pin. A lapse or open question pauses them, but a numeric rule is never applied to their values, and a plan built before a text or choice correction is not refused as stale.
- **Re-verification** is append-only history. Nothing settles a queued assertion after a passing replay.
- **Trust boundary.** Actors, authority and evidence identifiers are trusted caller input, as ADR 0030 states for the experiment. The history, ledger, attempt book and record reader are in-memory and belong to the trusted evaluator. `HistoryView` subclasses the frozen `Knowledge`, and only its two decision reads are meaningful.

## Integration requirements

These are requirements for later work, recorded here, not implemented or measured.

- **#127 operator edits.**
    - An edit of a numeric input must be checked against `GovernedDecisions.pin` for its subject at the dispatch tick, not against the plan's earlier pin.
    - The edit must call `clear` again at the edit tick and refuse while any hold names the subject.
    - An edit must never write the decision key. If the edited value reflects a rule change, it should be a statement or a dispute in this history.
    - Edited attempts are assisted, so `admit` already refuses them at review and promotion. That composition has not been tested here.
- **#132 typed refusals.**
    - Admission, approval and promotion refusals should carry the typed `Clearance` (stage, `Reason`, subject, key, revision and tick) instead of the `#120 now gives …` message. The message loses `expired`, `dispute`, `learner` and `diverged`.
    - The integrated gate should accept `GovernedPreReplay` directly, or record `clear` next to its #120 decision.
    - Refusal records must bind to the history tick they read.
- **#112 and the prereg-3 freeze.** Freeze one history per scope as the only decision source for the replayer, repair gate and integrated gate. Reject any second store, which `diverged` detects only for the frozen `Knowledge`. Acceptance cases must come from an independent protocol. These public controls do not count toward it.

## Reproduce

From the repository root:

```sh
uv run --frozen python -m experiments.p04_governed_replay.run
uv run --frozen python -m pytest -q tests/test_p04_governed_replay.py tests/test_p04_governed_replay_measurement.py
```

The evidence is in `experiments/p04_governed_replay/evidence/results.json`.

## Follow-up 1.1: as-of evaluator with hand-derived expectations

`p04-governed-replay-1.1` is an authorized, additive follow-up. **Deviation:** it was designed after the G8 failure above had been observed. It does not edit the ledger, the original protocol or checks, their tests or their evidence. The original G8 stays failed. The original checks G1 to G13 are reported separately and verbatim, and G8 is never re-scored.

### Design

- `expectations-1.1.json` was derived by hand from four inputs: the scripted call order, the frozen limits (`max_backdate` 8, `max_lifetime` 64), the scenario lifetime (6) and the documented journal view rule. That rule selects, per key, the latest recorded revision with recorded ≤ R and effective ≤ E, and omits it if it has expired at E. Rules are named by scenario role (`approve`, `correction`), not by value. The file was frozen before the evaluator ran on either target. No expected value is computed from system history.
- `timeline.py` drives the ledger through a scripted sequence and returns only what it observed.
    - **T1** repeats the state-changing calls of the original replay study, in the same order.
    - **T2** is a distinct synthetic timeline. It changes one input: the late intruder answer names a new rule instead of repeating its earlier one, so the clock moves one tick and the re-approval shifts.
- `evaluate.py` compares observations with the expectations. It compares each as-of probe on coordinates, **revision identity** and rule value, and it also compares ticks, feedback entries and history fields.

### Checks

| Check | Content |
| --- | --- |
| H1 | The original evidence follows T1: log ticks 1–8, 14, 15 and 16, with revision 3 at effective 8, recorded 16 and expires 72. The standalone T1 script reproduces the original history, log and queue records exactly. |
| H2 | The repeated late feedback in T1 moves no tick and adds no feedback entry. The new feedback in T2 moves exactly one tick and adds one entry. |
| H3 | Every T1 value matches, including effective 7, recorded 16 → revision 1; effective 8, recorded 15 → revision 2; and effective 8, recorded 16 → revision 3. |
| H4 | Every T2 value matches: revision 3 at effective 9, recorded 17 and expires 73; effective 8 at recorded 16 and at recorded 17 → revision 2. |
| H5 | Expiry boundaries hold in both timelines: the last tick in force, exclusive expiry, no revival before the re-approval is recorded, and the re-approval's own expiry. So do recorded-time boundaries: the tick before and the tick of each recording. |
| H6 | Controls behave as specified (see below). |
| H7 | Two passes are identical, and every file pinned by `freeze-1.1.json` matches its hash, all original files included. |

The H6 controls are:

- probing one effective tick or one recorded tick early is detected;
- a revision swapped for another revision with the same rule (revision 1 for revision 3 at effective 8, recorded 16) is detected, while a rule-only comparator misses it;
- T1 expectations reject T2 observations, and T2 expectations reject T1 observations.

### Freeze and results

| Contract | Commit | Content |
| --- | --- | --- |
| `p04-governed-replay-1.1` | `6b9a12f` | `timeline.py`, `evaluate.py`, `expectations-1.1.json`, `protocol-1.1.json` and target-free comparator tests. `freeze-1.1.json` pins every original file, test and evidence file, plus the new files. |

The first evaluation after the freeze, committed as `1e9f4b7`, passed H1 to H7 on both targets with no mismatch. The original checks, reported separately, are unchanged: G1 to G7 and G9 to G13 pass, and **G8 fails**.

| Report | A (seed library) | B (harbor desk) |
| --- | --- | --- |
| Original `p04-governed-replay-1` G8 | **fail** (unchanged) | **fail** (unchanged) |
| 1.1 H1 to H7 | pass | pass |

### Limits of the follow-up

- The expectations were written by the same author after the failure was seen. The follow-up shows that the ledger's as-of reads match an independent hand derivation for these two scripted timelines. It is not independent acceptance and gives no rate.
- T2 varies only the late feedback. Other timing variations, such as a different lifetime, backdate or extra writes, are not covered.
- Replay, review and promotion are not re-measured. They stay as recorded by `p04-governed-replay-1`.

Reproduce from the repository root:

```sh
uv run --frozen python -m experiments.p04_governed_replay.evaluate
uv run --frozen python -m pytest -q tests/test_p04_governed_replay_asof.py tests/test_p04_governed_replay_asof_measurement.py
```
