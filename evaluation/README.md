# Standalone reference flows, revision reference-v1

Tracking: [#2](https://github.com/passish/platform/issues/2), partial foundation for
[#14](https://github.com/passish/platform/issues/14) and
[#17](https://github.com/passish/platform/issues/17). Scope: O101 / REQ-0101,
O116 / REQ-0116, BC09 / P03, D052 and V004. This implements deterministic fixture
mechanics only. Maintainer acceptance and V004 product/agent validation remain pending.
See the [requirements](../docs/requirements/o101-o116.md),
[BC09 boundary](../docs/contexts/bc09.md), [D052 decision](../docs/adr/0013-reconciled.md),
[V004 protocol](../docs/validation.md) and [traceability](../docs/traceability.md).
The earlier `evals/corpus.json` is a specified-only accounting example and is unchanged;
this separate revision adds executable shop and booking products.

Run with the existing frozen environment (no new dependencies):

```sh
uv run --frozen python -m evaluation shop-a
uv run --frozen python -m evaluation shop-b
uv run --frozen python -m evaluation booking-a
uv run --frozen python -m evaluation booking-b
uv run --frozen python -m pytest tests/test_reference_fixtures.py
```

Each command emits sorted JSON containing only revision, case ID, operation trace
and final observed state. No clocks, random generators, network, model calls,
credentials, databases or platform imports are used. Data is entirely synthetic;
slot IDs have no real calendar meaning. Prices are integer minor units with no tax,
discount, payment or currency conversion behavior. Each command constructs fresh
state; `Shop.reset()` and `Booking.reset()` restore data and ID counters in memory,
retaining the selected seeded mode. No reset writes outside the process. Changing
inputs, fault behavior or expectations requires a new corpus revision.

| Case | Flow | Independent expected outcome | Seed |
| --- | --- | --- | --- |
| shop-a | Catalog → add two mugs → checkout → inventory | Total 2400; mug stock 1; empty cart | None |
| shop-b | Same operations | Same intended outcome | Receipt adds 100 minor units |
| booking-a | Availability → reserve slot-09 → cancel → availability | Both slots available; cancelled record retained | None |
| booking-b | Same operations | Same intended outcome | Cancellation retains occupied slot |

`data/v1.json` contains inputs. `reference.py` implements the products and bounded
scripted journeys. `evaluator/answers-v1.json` holds manually specified intended
final states and defect IDs; it is never imported by the products or observation
CLI. Tests compare against these independent literals and exercise actual mutation,
atomic stock rejection, conflicts, invalid inputs, repeated cancellation, reset,
copy isolation and reproducibility. Seeded defects intentionally violate the
intended outcome and must remain detectable.
The [dedicated tests](../tests/test_reference_fixtures.py) are acceptance evidence
for these mechanics, separate from the pending V004 experiment.

The evaluator calls `evaluator.scoring.score(case_id, revision, findings,
completed=...)` with a candidate's distinct defect IDs and an explicit completion
flag. Known IDs are `incorrect-total` and `cancelled-slot-unavailable`; unknown IDs
are false positives, including IDs belonging to another case. Duplicate IDs count
once. Completed runs count expected-but-unreported defects as false negatives;
incomplete runs count these as unresolved, retain any reported true/false positives,
and increment the inconclusive denominator. Clean completed controls and incomplete
controls have different statuses. Reports with unknown cases, revisions, invalid
finding IDs or ambiguous completion are rejected. There is no aggregate pass rate;
counts and denominators remain visible. A caller must establish completion from
execution evidence; the scorer does not independently authenticate a submitted flag
or judge free-text evidence quality.

Answer keys and scoring code belong to the evaluator. Candidate observations must
be stored separately and never used to regenerate keys. For a future candidate
runner, expose only the reference interaction interface and observations; exclude
`evaluator/` and fixture tests from its filesystem and deny modification of the
fixture implementation. This checkout is a developer fixture, not an isolation
sandbox or a held-out benchmark: its publicly inspectable seeded modes are unsuitable
for measuring agent performance. No evaluated agent or model runs in this change.

No registration/API/MCP, browser, persistence, real concurrency, payment, calendar,
deployment or end-to-end stack behavior is verified here. No production contracts,
locks, CI or product code change. Platform integration and full independent
evaluation remain separate work; rollback is removal of this standalone directory
and its dedicated test module. Existing ADR policy applies; no new platform
architecture or accepted policy is introduced.
