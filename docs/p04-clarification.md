# P04 clarification and dependent replay pause (#120)

[Issue #120](https://github.com/passish/platform/issues/120) · [Issue #112](https://github.com/passish/platform/issues/112) · [ADR 0030](adr/0030-governed-learning.md) · [Bounded discovery](p04-discovery.md) · [Fresh-data replay](p04-replay.md) · [BC03](contexts/bc03.md) · [BC04](contexts/bc04.md) · [BC05](contexts/bc05.md)

Scope: P04, BC03 to BC05. This page records an offline, deterministic experiment run on one host on 2026-12-16. It is experimental evidence. It is not product code or release evidence. No model, browser, network, account, private case, shared service or external effect was used. The targets, requirements and rules are public synthetic examples, so the results say nothing about unseen applications. That remains the job of #112.

## Summary

- The frozen learner (`p04-discovery-learner-1.1`) opens a question only when at least two different numeric rules compete. A vague statement from one source therefore opened no question, and an uncontested rule was never explicitly reviewed. This revision adds a separate typed layer, `experiments/p04_clarification`, and leaves the learner, plan, replayer and claim journal unchanged.
- A source statement is a `Requirement` whose `rule` is absent when the text is vague. Every requirement on a subject without an approved decision opens a question. Vague text opens an `ambiguous` question, a single rule opens a `review` and differing rules open a `conflict`.
- Only an actor granted authority for the subject can approve. An approval names both the question revision and the decision revision it read. A stale value for either is rejected before any change. The decision is written to the same `decision:<subject>` key that the frozen plan and replayer read. Plans pinned to an older revision are therefore refused as stale by both the new gate and the frozen replayer.
- A later source with lower authority is retained under its own key (`observed:<subject>:<source>`). If it disagrees, the dependent assertions are queued for re-verification. The approved decision stays in force, and the journal rejects any attempt to write a non-approved claim to the decision key.
- A pure pre-replay decision pauses only plans that use a subject with an open question. Other plans on the same target proceed.
- Result: all eight pre-set checks (C1 to C8) passed on both targets on the first recorded run after the freeze.
- Measurement revision 1.1 fixed input-validation defects found by an independent reproduction. Re-running the unchanged protocol on the fixed implementation gave byte-identical results. See [measurement revisions](#measurement-revisions).

## Pre-replay interface

`experiments/p04_clarification/gate.py` holds the stable interface:

```python
class Gate(StrEnum):  # proceed, pause, refuse
class HoldReason(StrEnum):  # ambiguous, review, conflict, stale, scope, pin (1.1)

@dataclass(frozen=True, slots=True)
class Hold:
    subject: str
    question: str
    revision: int
    reason: HoldReason

@dataclass(frozen=True, slots=True)
class ReplayDecision:
    gate: Gate
    procedure: str
    digest: str
    subjects: tuple[str, ...]
    holds: tuple[Hold, ...]
    reverify: tuple[str, ...]

class PreReplay(Protocol):
    def decide(self, plan: Plan, request: Request) -> ReplayDecision: ...

def guarded_run(
    gate: PreReplay, replayer: Replayer, plan: Plan, app: Application, request: Request
) -> tuple[ReplayDecision, Run | None]: ...
```

`Clarifications.decide` implements `PreReplay`. It records no tick, writes no claim and never calls the target. A plan's subjects are its non-row slot fields plus its pinned constraint subjects. The decision is:

- `refuse` when the plan's decision pins are malformed, missing, duplicated or extraneous (revision 1.1);
- `refuse` when the request or plan scope differs from the knowledge scope, or a pinned decision revision is stale;
- `pause` when any subject has an open question, whether from this layer or a frozen learner conflict;
- `proceed` otherwise.

`reverify` lists queued assertions for the plan's subjects. A queued assertion does not block replay. `guarded_run` calls the frozen replayer only on `proceed`, so a paused or refused plan causes no reset and no action.

Mappers in `mapping.py` convert between the frozen claim value (`"max 3"`) and `Rule`, between a pinned `Constraint` and `Rule | None`, and from a plan slot to a `Requirement`. They also produce JSON evidence records. Each mapper has concrete input and return types and maps fields one by one.

## Freeze

| Contract | Commit | Content |
| --- | --- | --- |
| `p04-clarification-1` | `f95dc7e` | Model, gate, mappers, ledger, scenario, harness and `protocol.json` (checks C1 to C8). `freeze.json` pins them by hash, together with the claim and procedure contracts. Learner and replay files are checked against their own manifests. Contract tests used a hand-built plan and a generic port double only. |

| `p04-clarification-1.1` | `84dd60b` | Input validation in `model.py`, `gate.py` and `ledger.py`, plus the probes in `regressions.py`. The additive manifest `freeze-1.1.json` pins the unchanged `freeze.json`, `protocol.json` and `evidence/results.json` by hash. It records the new file hashes and lists the changed files. The protocol and the criteria are unchanged. |

The first measurement ran after `f95dc7e` and needed no deviation. Its results stay unchanged as a historical record.

### Measurement revisions

Revision 1.1 fixes defects that an independent reproduction found with the public test helpers:

- `approve` accepted `seen=True` and `seen=1.0` as question revision 1 and recorded a decision;
- after a valid approval, `decide` returned `proceed` for a plan with no decision pins at all.

Revision 1.1 makes these changes:

- **Revisions**: question and decision revisions must be strict integers (at least 1 and at least 0). A `bool`, `float` or text value is rejected before any change. The actor and evidence are checked at the same point.
- **Pins**: before any other check, `decide` requires every pin to be a well-typed `Constraint`. Its subject must be text and its revision a strict integer. Its bound and value must both be absent, or be a `Bound` and a strict integer. The pinned subjects must equal the plan's numeric slot subjects exactly once each, as #111 builds them, including pins at revision 0. Otherwise the plan is refused with reason `pin`, and the target is never called. Field types are checked before any equality comparison, so `True` or `1.0` cannot pass as revision 1, and `3.0` cannot pass as value 3.
- **Requirements**: `check_requirement` rejects a kind that is not a real `Kind` member, such as the text `"inferred"`. `submit` validates the whole requirement and builds the assertion before it writes anything. Revision 1 proposed the assertion and only then failed on the claim, leaving partial state.

`regressions.py` holds 18 probes against the public API shared by both revisions. They use a generic port double and no synthetic target. One is a positive control with valid pins, which must reach the port. Each probe records its outcome, the number of port calls and whether ledger, knowledge and replayer state stayed unchanged. The probes ran once on an archive of `f95dc7e` with `regressions.py` overlaid, and on revision 1.1. Both results are in `evidence/remeasurement-1.1.json`.

| Probe group | Revision 1 | Revision 1.1 |
| --- | --- | --- |
| `seen` as `True` or `1.0` | accepted; decision recorded | rejected; state unchanged |
| `seen` as text, `read` as `bool` or `float` | rejected | rejected; state unchanged |
| pins missing (after approval or at revision 0), duplicated, extraneous, or with `bool` or `float` fields | 8 probes reached the port (2 calls each) | refused; 0 port calls |
| pin that is not a `Constraint` | `AttributeError` | refused; 0 port calls |
| pin with a bound but no value | refused as stale | refused as `pin`; 0 port calls |
| kind given as text `"inferred"` | rejected after an assertion was created | rejected; state unchanged |
| kind `approved` | rejected | rejected; state unchanged |
| valid pins (control) | reached the port | reached the port |

The remeasurement re-ran protocol `p04-clarification-1` on revision 1.1. The serialized result had the same SHA-256 as the recorded `evidence/results.json`, and C1 to C8 still pass. The public signatures of `PreReplay.decide`, `guarded_run`, `Clarifications` and the mappers are unchanged. `HoldReason` gains the member `pin`.

## Method

Each target runs three sessions on public synthetic data:

1. **Vague**: the #110 journeys without numeric statements, plus a vessel-registration journey on target B. A vague statement from one source, then an approval, a correction and two lower-authority observations (one disagreeing, one agreeing).
2. **Review**: a single uncontested numeric statement, an answer from an actor without authority and then the owner's approval.
3. **Conflict**: the original #110 journeys with their competing statements, so the frozen learner opens its own question.

Every attempt goes through the evaluator-owned recorder from #111. Effects are counted from target records and recorder events, never from the replay record or the gate decision. The protocol lists one fresh dataset per phase.

## Results

| Check | A (seed library) | B (harbor desk) |
| --- | --- | --- |
| C1 vague single source opens an ambiguous question, with no decision or constraint | pass | pass |
| C2 dependent plan paused with no effect; independent plan proceeds and writes | pass | pass |
| C3 uncontested rule waits for explicit authorized approval | pass | pass |
| C4 stale answers rejected; approval at revision 1; stale plan refused; rebuilt plan passes | pass | pass |
| C5 correction revision checks; revision 2; stale plan refused; rebuilt plan passes | pass | pass |
| C6 lower-authority observation retained and queued; decision kept; replay proceeds | pass | pass |
| C7 negative controls | pass | pass |
| C8 two passes identical, frozen files unchanged | pass | pass |

On each target, 7 attempts were held: 3 paused for an open question and 4 refused as stale or out of scope. All 7 recorded zero recorder events, zero writes and unchanged target records. The other 7 attempts proceeded and passed with exactly one write each. The queue on each target holds three entries with trigger and decision revision `decision`/1, `correction`/2 and `lower-authority`/2. Each entry keeps its actor, evidence and tick. The log keeps every open, approval, correction and retained observation in tick order.

The negative controls were:

- resubmitting the same statement opens no new question revision;
- a request from the other target's scope is refused;
- approving a resolved question is rejected;
- a correction to the same rule is rejected;
- an observed claim cannot be appended to the approved decision key;
- a frozen learner conflict pauses its plan, and a statement added during that conflict opens no second question.

The evidence is in `experiments/p04_clarification/evidence/results.json`. Reproduce it from the repository root:

```sh
uv run --frozen python -m experiments.p04_clarification.run
uv run --frozen python -m experiments.p04_clarification.regressions
uv run --frozen python -m pytest -q tests/test_p04_clarification.py tests/test_p04_clarification_measurement.py
```

## Limitations

- Vagueness is supplied as a typed absent rule. Nothing infers it from natural language.
- The question kind depends on the sources that are still recorded. A source that later restates its rule replaces its earlier entry in the question.
- A statement added while a frozen learner conflict is open is retained, but it is not added to that conflict question.
- The re-verification queue is append-only history. This experiment does not settle a queued assertion after a passing replay, and `reverify` therefore keeps listing it.
- Rules are numeric bounds on one subject, because the frozen plan constraint understands only that form.
- Actors, authority and evidence identifiers are trusted caller input, as ADR 0030 states for the experiment. There is no authentication, persistence or concurrency.
- The run did not use the replay verifier's business-effect expectations. A pass here means the frozen replayer reported `passed` and the recorder saw exactly one write.
