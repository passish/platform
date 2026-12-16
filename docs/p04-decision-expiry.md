# P04 decision expiry for dependent replay and re-verification (#129)

[Issue #129](https://github.com/passish/platform/issues/129) · [Issue #120](https://github.com/passish/platform/issues/120) · [Issue #112](https://github.com/passish/platform/issues/112) · [ADR 0030](adr/0030-governed-learning.md) · [Clarification](p04-clarification.md) · [Fresh-data replay](p04-replay.md) · [BC03](contexts/bc03.md) · [BC04](contexts/bc04.md) · [BC05](contexts/bc05.md)

Scope: P04, BC03 to BC05. This page records an offline, deterministic experiment run on one host on 2026-12-16. It is experimental evidence. It is not product code or release evidence. No model, browser, network, account, private case, acceptance case, evaluator, shared service or external effect was used. The targets, actors and rules are public synthetic examples, so the results say nothing about unseen applications. That remains the job of #112.

## Summary

- The ADR 0030 claim journal already supports an exclusive expiry tick, and it omits a key whose latest revision has expired instead of falling back to an older one. The #120 clarification interface did not expose expiry. The frozen `Knowledge` also reads decisions at a fixed far horizon (`10**9`), so any decision with an expiry would look expired there even while it is still in force.
- This experiment adds a separate, versioned decision interface, `experiments/p04_decision_expiry` (contract `p04-decision-expiry-1`). It leaves the learner, plan, replayer, claim journal and #120 interface unchanged.
- `Decisions` records authorized, revision-checked approvals and corrections. A decision may have an exclusive expiry. Decisions go to the ledger's own instance of the unchanged journal, with effective, recorded and expiry ticks. Frozen knowledge supplies scope, authority grants, assertions and learner conflict questions, and never receives a decision.
- At expiry no superseded revision revives. The dependent assertions are queued for re-verification, and the audit log gets an `expired` entry. All prior revisions, actors and evidence are kept.
- The ledger implements the #120 `PreReplay` interface without changing it. Plans pinned to an expired or superseded decision are refused. Rebuilt plans for a subject whose decision has lapsed are paused. Both happen before any target call, and plans that do not depend on the subject still proceed.
- Result: all nine pre-set checks (E1 to E9) passed on both targets on the first measurement run after the freeze. No deviation was needed.
- Revision 1.1 fixes a gap found in review with the public contract helpers. Revision 1 detected a lapsed decision only through numeric pins, so a plan whose text or choice subject had an expired decision proceeded to the target. Revision 1.1 checks every plan subject. Re-running the unchanged protocol gave byte-identical results. See [measurement revisions](#measurement-revisions).

## Public API

`experiments/p04_decision_expiry/model.py` holds the domain values:

```python
@dataclass(frozen=True, slots=True)
class Limits:  # protocol values: max_lifetime=64, max_backdate=8 (ticks)
    max_lifetime: int = 64  # bounds expires - effective
    max_backdate: int = 8  # bounds recorded - effective; effective is never after recorded

@dataclass(frozen=True, slots=True)
class Decision:  # one approved revision of decision:<subject>
    subject: str
    revision: int
    rule: Rule  # the #120 Rule, reused unchanged
    actor: str
    effective: int
    recorded: int
    expires: int | None  # in force for effective <= t < expires
    evidence: tuple[str, ...]

class Conflict(ValueError): ...  # names subject, read and current revision; nothing changed
class Trigger(StrEnum):  # decision, correction, expiry, lower-authority
class Action(StrEnum):  # approved, corrected, expired, feedback, retained
class Outcome(StrEnum):  # approved, corrected, feedback
# Reverification, Entry, Answer and Retained are frozen records; see model.py.
```

`experiments/p04_decision_expiry/ledger.py` holds the use cases:

```python
class Decisions:
    def __init__(self, knowledge: Knowledge, limits: Limits | None = None) -> None: ...
    scope: Scope; now: int; limits: Limits; queue: tuple[Reverification, ...]; log: tuple[Entry, ...]
    def grant(self, actor: str, subject: str) -> None: ...
    def advance(self, ticks: int) -> tuple[Reverification, ...]: ...
    def approve(self, subject: str, rule: Rule, *, actor: str, read: int,
                effective: int | None = None, expires: int | None = None,
                evidence: tuple[str, ...] = ()) -> Answer: ...
    def correct(...same parameters...) -> Answer: ...
    def observe(self, requirement: Requirement, *, evidence: tuple[str, ...] = ()) -> Retained: ...
    def as_of(self, subject: str, *, effective: int, recorded: int) -> Decision | None: ...
    def in_force(self, subject: str) -> Decision | None: ...
    def revision(self, subject: str) -> int: ...
    def history(self, subject: str) -> tuple[Decision, ...]: ...
    def pin(self, subject: str) -> Constraint: ...
    def decide(self, plan: Plan, request: Request) -> ReplayDecision: ...  # PreReplay
```

The ledger's rules are:

- **Time**: one integer clock. Every write records at `now + 1`. `advance` passes time without a write. Moving the clock past the `expires` tick of a subject's latest revision queues the dependent assertions once, with trigger `expiry` and no actor. It also logs `expired` at the `expires` tick itself, even when a longer `advance` crosses it.
- **Validation**: subject, rule, actor, revisions, ticks and evidence are checked as strict types (`True` and `1.0` are rejected). Effective time must lie in `[at - max_backdate, at]`, where `at` is the recording tick. `expires` must be after `at`, and `expires - effective` must be at most `max_lifetime`. All of these checks run before any mutation, including the clock.
- **Authority**: only an actor granted the subject (or `*`) in the frozen knowledge decides. Any other answer is kept as `feedback:<subject>:<actor>` and decides nothing.
- **Revisions**: `read` must equal the latest recorded decision revision, whether expired or not. Otherwise `Conflict` is raised and nothing changes. `approve` needs no decision in force (never decided, or lapsed). `correct` needs one in force and must change the rule or the expiry.
- **Lower authority**: `observe` takes a #120 `Requirement` of kind `inferred` or `observed`. It keeps the statement under `<kind>:<subject>:<source>` and never writes the decision key. If a decision is in force and the statement's rule differs from it, the dependent assertions are queued with trigger `lower-authority`.

`decide` uses the unchanged #120 types (`Gate`, `Hold`, `HoldReason`, `ReplayDecision`) and works with the unchanged `guarded_run`. It is pure and reads the decisions in force at `now`:

- `refuse` with `pin` when decision pins are malformed, missing, duplicated or extraneous. The checks are the same as #120 revision 1.1.
- `refuse` with `scope` when the request or plan scope differs.
- `refuse` with `stale` when a pin differs from `Decisions.pin(subject)`. This covers a plan pinned to a superseded or expired revision.
- `pause` with `review` on `decision:<subject>` at the lapsed revision when the latest decision has expired. From revision 1.1 this applies to every subject in `plan_subjects(plan)`, including text and choice subjects that carry no numeric pin. `pause` with `conflict` when the frozen learner holds an open question.
- `proceed` otherwise. A subject that was never decided does not block. A decision in force on a text or choice subject only lets the plan proceed: no numeric bound is ever applied to a text or choice value, because the frozen plan pins and checks numeric slots only. `reverify` lists queued assertions for the plan's subjects.

`HoldReason` has no `expired` member and was not changed. An expired decision is reported as `review` on `decision:<subject>` at the expired revision, and `Decisions.history` and the log carry the expiry itself.

`view.py` defines `DecisionView(Knowledge)`, a read-only adapter for the frozen replayer. It overrides only `decision` and `decision_revision` to answer from the ledger at `now`, so the frozen admission check `constraint(view, subject)` equals `Decisions.pin(subject)`. Its own base state stays empty.

`mapping.py` has typed mappers. `repin(plan, decisions) -> Plan` pins every numeric slot subject to the decision in force now. `bound_assertion(draft, plan, slot) -> Assertion` anchors the protected assertion to a demonstrated input. The remaining mappers produce JSON evidence records (`decision_record`, `reverification_record`, `entry_record`, `answer_record`).

## Freeze

| Contract | Commit | Content |
| --- | --- | --- |
| `p04-decision-expiry-1` | `d7667a0` | Model, ledger, replay adapter, mappers, scenario, harness and `protocol.json` with the limits and checks E1 to E9. `freeze.json` pins them by hash, together with the claim and procedure contracts. Learner, replay and #120 interface files are checked against their own manifests. Contract tests used a hand-built plan and a generic port double only. |
| `p04-decision-expiry-1.1` | `217f41b` | `decide` in `ledger.py` checks every plan subject for a lapsed decision, plus the probes in `regressions.py`. The additive manifest `freeze-1.1.json` pins the unchanged `freeze.json`, `protocol.json` and `evidence/results.json` by hash. It records the new file hashes and lists the changed file. The protocol, limits and checks are unchanged. |

Before any #129 code was written, the frozen learner and planner were run once on the unchanged #120 demonstrations to read the plan slot shapes and assertion keys. No #129 code ran on a target before the freeze. The first measurement after `d7667a0` needed no deviation.

### Measurement revisions

Revision 1 checked lapsed decisions only by comparing each numeric pin with `Decisions.pin`. The coordinator reproduced the gap with the public contract helpers. They granted the owner a text subject, approved a rule on it with `expires=3`, advanced 2 ticks and built a text-slot plan. The subject was in `plan_subjects`, the ledger had accepted the decision and it had expired, yet `decide` returned `proceed`.

Revision 1.1 changes only `decide`. After the pin checks, it looks at every subject in `plan_subjects(plan)` without a numeric pin. If that subject has a recorded decision revision and none is in force now, it adds a `review` hold on `decision:<subject>` at the latest revision. A subject that was never decided, or whose decision is in force, adds no hold.

`regressions.py` holds 9 probes against the public API that both revisions share. They use a hand-built plan, a generic port double and no synthetic target. They ran once on an archive of `c8d3d99` with `regressions.py` overlaid, and on revision 1.1. Both results are in `evidence/remeasurement-1.1.json`.

| Probe | Revision 1 | Revision 1.1 |
| --- | --- | --- |
| text subject, decision lapsed, no pin | proceeded; 2 port calls | paused (`review`); 0 port calls |
| choice subject, decision lapsed, no pin | proceeded; 2 port calls | paused (`review`); 0 port calls |
| numeric subject, decision lapsed (control) | paused; 0 port calls | paused; 0 port calls |
| text or choice never decided (2 controls) | reached the port | reached the port |
| text or choice decision in force (2 controls) | reached the port | reached the port |
| text decision re-approved after lapse (control) | reached the port | reached the port |
| unrelated text subject while another lapsed (control) | reached the port | reached the port |

The remeasurement re-ran protocol `p04-decision-expiry-1` on revision 1.1. The serialized result had the same SHA-256 as the recorded `evidence/results.json` (`2fb3ca88…1807`), and E1 to E9 still pass. Neither public target has a decision on a text or choice subject, so the gap did not affect the recorded measurement. The public signatures are unchanged.

## Method

Each target runs one session on public synthetic data. It reuses the frozen #120 case unchanged (demonstrations without numeric statements, subject, slot, owner, intruder, observer and rules). It adds an invented peer owner with the same authority and a lifetime of 6 ticks. The sequence is:

1. The dependent plan proceeds before any decision exists.
2. The owner approves revision 1 without expiry. The peer's answers naming revision 0 or using `approve` are rejected.
3. A disagreeing lower-authority observation is retained, and the plan proceeds.
4. Inputs one tick beyond each limit are rejected.
5. The peer corrects to revision 2 with `expires = recorded + 6`.
6. Plans are tried at the last tick before expiry and at the expiry tick, along with the independent plan.
7. An agreeing observation and an unauthorized answer arrive after expiry.
8. The owner re-approves at both limits, backdated to `max_backdate` with lifetime `max_lifetime`.
9. Negative controls run.

Every attempt goes through the evaluator-owned recorder from #111. Effects are counted from target records and recorder events, never from the replay record or the gate decision.

## Results

| Check | A (seed library) | B (harbor desk) |
| --- | --- | --- |
| E1 exclusive expiry: passes at tick 8, not in force at tick 9 = `expires`; one `expiry` entry | pass | pass |
| E2 no revival; history of revisions 1 and 2 kept; late as-of reads | pass | pass |
| E3 stale and lapsed plans held before any target call | pass | pass |
| E4 independent plan proceeds and writes at the tick the dependent plan is paused | pass | pass |
| E5 same-authority conflict after approval rejected without change; peer correction at revision 1 accepted | pass | pass |
| E6 lower-authority observation retained and queued, decision kept; after expiry it approves nothing | pass | pass |
| E7 limits: `+1` rejected without change, both edges accepted | pass | pass |
| E8 negative controls | pass | pass |
| E9 two passes identical, frozen files unchanged | pass | pass |

On each target there were 11 attempts. Six were held: 2 refused as stale (pinned to revision 1 after the correction, and to revision 2 after expiry), 3 paused with `review` on `decision:<subject>` at revision 2 (after expiry, after an observation and after feedback), and 1 refused for scope. All six recorded zero recorder events, zero writes and unchanged target records. The other five proceeded and passed with exactly one write each, including the independent plan at tick 9.

Each target's queue holds five entries in this order, shown as trigger/decision revision: `decision`/1, `lower-authority`/1, `correction`/2, `expiry`/2 (tick 9, no actor) and `decision`/3. The log records approve, retain, correct, expire, retain, feedback and approve in tick order, with actor, effective, expiry and evidence.

Measured limits, with values fixed in the protocol (`max_lifetime` 64, `max_backdate` 8):

- a lifetime of 65 and a backdate of 9 were rejected with the clock, log, queue, history and pin unchanged;
- the re-approval recorded at tick 12 with effective 4 and expiry 68 was accepted as revision 3, and the rebuilt plan passed.

The late re-approval also shows the as-of behavior. As known at tick 11, revision 2 applied at tick 4. As known at tick 12, revision 3 applies from tick 4. At tick 3, revision 2 still applies.

The negative controls were:

- an unauthorized answer after expiry is feedback only;
- an expiry equal to the recording tick is rejected;
- a `Requirement` of kind `approved` cannot be built;
- the journal rejects an observed claim on the decision key;
- the frozen knowledge holds no decision;
- a request from the other target's scope is refused.

The evidence is in `experiments/p04_decision_expiry/evidence/results.json`. Reproduce it from the repository root:

```sh
uv run --frozen python -m experiments.p04_decision_expiry.run
uv run --frozen python -m experiments.p04_decision_expiry.regressions
uv run --frozen python -m pytest -q tests/test_p04_decision_expiry.py tests/test_p04_decision_expiry_measurement.py
```

## Limitations for #112

- Time is one integer clock that the caller advances. There is no wall-clock time, time zone, scheduler or persistence. Expiry is detected only when the clock moves, by `advance` or by a write.
- A decision cannot be recorded already expired, and it cannot have a future effective time. Late knowledge is limited to backdating within `max_backdate`.
- A backdated re-approval can fall inside an expired revision's former window. As-of reads then change for recorded cutoffs at or after the re-approval, which is the intended bitemporal reading. The earlier `expired` audit entry stays unchanged.
- The pre-replay interface is the #120 one, so an expired decision is reported as `review` rather than a dedicated reason. Readers must consult `Decisions.history` or the log to tell a lapse from a first review.
- A subject that was never decided does not block replay. Only a decision that existed and then lapsed pauses dependent plans.
- Text and choice subjects carry no pin, because the frozen plan pins numeric slots only. A lapsed decision on them pauses the plan (revision 1.1). However, a plan built before a text or choice decision was corrected is not refused as stale. Its value is never checked against the rule either: the ledger accepts a numeric `Rule` on any subject, but nothing applies that bound to text or choice input.
- The non-numeric gap was found after the first measurement. The 1.1 probes are generic. They are not measured on the public targets, which have no text or choice decision.
- The re-verification queue is append-only history. Nothing settles a queued assertion after a passing replay, so `reverify` keeps listing it.
- This interface does not open #120 questions. Vague or conflicting statements are retained and queue re-verification, but they do not pause replay unless the frozen learner opened a conflict. Combining it with the #120 question workflow is not measured.
- Rules are one numeric bound per subject. Actors, authority and evidence identifiers are trusted caller input, as ADR 0030 states for the experiment. There is no authentication or concurrency control beyond the optimistic revision check.
- `DecisionView` subclasses the frozen `Knowledge` so that the unchanged replayer can be used. Only its two decision reads are meaningful.
- The run did not use the replay verifier's business-effect expectations. A pass here means the frozen replayer reported `passed` and the recorder saw exactly one write.
