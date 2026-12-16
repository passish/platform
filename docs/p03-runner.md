# P03 runner boundary and language comparison (#81)

Refs [#81](https://github.com/passish/platform/issues/81) and [#80](https://github.com/passish/platform/issues/80). P03, BC05 and BC09, D052 and D061, V001 and V004. Date 2026-12-16, baseline commit 2c1e5db.

This is an isolated experiment under `experiments/p03-runner/`. It is not part of the default build, CI, the product runtime or any deployment. It uses only synthetic offline replay. No model, browser, network target or database is involved, so it makes no claim about agent quality, browser behavior or model latency. D060 and D061 stay proposals and V001 and V004 stay untested. The result is a provisional recommendation for the coordinator. It is not an ADR.

## Boundary under test

| Role | Owns | Here |
|---|---|---|
| Orchestrator (BC06) | Missions, budgets, cancellation, retry decisions, recovery | Supplies the task envelope and receives the outcome. Only BC06 can decide to retry. |
| Proposer (agent) | Proposing one action at a time from the task and the last observation | `ScriptedProposer`: a fixed plan per goal. It stands in for an agent and uses no model. |
| Tool host | Product scope, permitted actions and remaining budget before execution | `authorize` in the domain module, called by the run loop before every action |
| Target adapter | Executing an authorized action and returning a typed observation | `ReplayTarget`: returns recorded synthetic observations by step |
| Evaluator (BC09) | Answer keys and verdicts | Not in the runner. The case expectations live in a separate file that the runner never reads. |

The proposer cannot authorize, retry or reconcile. A lost acknowledgement for a mutation makes the runner issue its own `reconcile` read for that operation, which the proposer may not propose. If the effect is `committed`, the run continues without repeating the mutation. If it is `absent`, the run stops with `retry_decision_required` and hands the decision back to BC06. If it is unknown, the run stops `blocked`. A cancelled or ambiguous mutation, or one with no observation at all, stops with the operation still pending.

## Contract p03.runner.v1

Input is one JSON array of at most 64 KiB and 64 envelopes. Every envelope has exactly `schema_version`, `run_id`, `case_id`, `product`, `attempt`, `step`, `kind` and `payload`. IDs are opaque and match `[a-z0-9][a-z0-9-]{0,63}`. The first envelope is the `task` at step 0. Each following envelope is an `observation` with a strictly increasing step, keyed by the action step it answers. `run_id`, `case_id`, `product` and `attempt` must match the task.

| Kind | Payload |
|---|---|
| task | `goal` (`purchase` for shop, `reserve_cancel` for booking), `target`, `allowed_actions` (1–8 unique product actions), `max_actions` (1–30), `max_elapsed_ms` (1–120000) |
| observation | `status` (`ok`, `rejected`, `unacknowledged`, `ambiguous`, `cancelled`), `elapsed_ms` (0–120000, synthetic), `facts` (at most 8; keys `[a-z][a-z0-9_]{0,31}`; values boolean, integer 0–1000000 or ID) |
| action (output) | `action`, `args`, `effect` (`read`, `mutation` or null), `operation_id`, `target` |
| decision (output) | `verdict`, `reason` (`unknown_action`, `out_of_scope`, `not_permitted`, `action_budget`, `time_budget` or null), `actions_remaining` |
| outcome (output) | `status`, `reason`, `actions_used`, `elapsed_ms`, `committed_operations`, `pending_operation`, `unused_observations` |

Outcome statuses are `completed`, `denied`, `budget_exhausted`, `target_rejected`, `needs_human`, `cancelled`, `interrupted`, `observation_lost`, `retry_decision_required` and `blocked`. Output is one canonical JSON object per line, with sorted keys and no spaces. Invalid input produces exactly one line, `{"error":{"code":…,"field":…,"index":…}}`, and exit code 2. Codes are `too_large`, `json`, `type`, `unknown_field`, `missing_field`, `schema_version`, `value`, `sequence`, `mismatch` and `too_many`.

The validation order is part of the contract, so both implementations report the same first error. The order is: object type, smallest unknown key, missing keys in declared order, then values in declared order. Header fields come before sequence and match checks, which come before the payload. Integers are JSON integer literals within 64-bit range, excluding `-0`. Booleans are not integers. Nesting deeper than 16 and strings that are not Unicode scalar values are `json` errors.

## Method

Both implementations mirror the same modules: domain policy, run loop with proposer and target ports, scripted proposer, replay adapter, wire contract and command line. Python uses only the standard library. Rust uses the standard library and `serde_json`. Each run reads one case file. `--repeat N` repeats parsing, validation, the run and encoding on the same bytes inside one process.

There are 51 committed cases plus one generated oversized input. The 16 valid cases cover completion, denial, both budgets, cancellation, ambiguity, target rejection, three reconciliation outcomes, interruption, lost reads, reconciliation running out of budget and unused observations. The 35 invalid cases cover every error code and the parser edge cases below. Every case has an independent, hand-written expectation in `cases/expectations.json`.

`bench.py` runs both implementations through the same harness:

- **Conformance:** compares stdout and exit codes for every case.
- **Startup:** median wall time over 31 cold process runs of one valid case, next to a bare process floor (`python -E -s -c pass` or `/usr/bin/true`).
- **Warm cost:** time per iteration from `(t(2000) − t(1)) / 1999`, over 5 rounds.
- **Peak RSS:** taken from `wait4`.

The harness ran three times in sequence, always measuring Python first.

## Results

Conformance: every case produced byte-identical output and the same exit code in all three runs.

Before the contract was tightened, probes found three divergences between the two JSON readers:

| Input | Python | Rust (serde_json 1.0.157) | Resolution |
|---|---|---|---|
| Array nesting depth 128 or more | Parsed, then rejected as `type` | `json`: the recursion limit is 128 | The contract sets a maximum depth of 16, checked by both |
| Lone UTF-16 surrogate escape | Accepted, then rejected as `value` | `json` | Python rejects strings that are not Unicode scalar values |
| `-0` | Integer 0 | Float, so `type` | `-0` is not an integer |

Duplicate object keys are not detected by either implementation, and both keep the last value. This gap stays open and is recorded as the valid case `duplicate-key-last-wins`.

Measurements were taken on one 8-core arm64 macOS host with CPython 3.15.3 and Rust 1.100.1. Ranges cover the three runs.

| Measure | Python | Rust |
|---|---|---|
| Process floor, median | 16.0–19.8 ms | 1.7–2.2 ms |
| Startup with one valid case, median | 32.1–39.1 ms | 2.5–3.3 ms |
| Peak RSS at startup | 17.5–17.7 MiB | 2.0 MiB |
| Warm: longest valid case (5 actions, 11 output lines), median per iteration | 85–91 µs | 25.6–28.8 µs |
| Warm: invalid case failing at the last envelope, median per iteration | 40.6–53.6 µs | 8.0–9.1 µs |
| Peak RSS after 2000 iterations | 17.5–17.6 MiB | 2.4 MiB |

| Cost | Python | Rust |
|---|---|---|
| New dependencies | None | 5 compiled crates (serde_json, serde_core, itoa, memchr, zmij), all MIT, Apache-2.0 or Unlicense options |
| Toolchain staged | Already in the stack | 471 MiB (minimal profile, rustfmt and clippy), 9.3 MiB crate registry |
| Build | None | Cold release build 4.6 s, incremental 0.9 s, debug 3.1 s; target directory 20–54 MiB |
| Artifact | 23.8 KB source | 608 KiB binary, 483 KiB stripped, linked only to libSystem |
| Non-blank, non-comment lines | 597 | 874 |
| Checks | Ruff, ty and pytest, already in `make check` | rustfmt, clippy `-D warnings` and cargo, none of them in CI |

The full numbers are in `experiments/p03-runner/evidence/results-2026-12-16.json`.

## Interpretation and provisional choice

In this replay, Rust spends about 3 to 7 times less CPU per run, starts about 10 to 15 times faster and uses about 15 MiB less memory per process. In absolute terms, the Python runner's warm cost for the longest valid case is about 0.09 ms for 5 actions. Under the pilot cap of 30 actions per case, that suggests well under 1 ms of runner CPU per case. This is an extrapolation, not a measurement. A single browser action or model call will likely take much longer, but this experiment did not measure either, so how much the runner contributes to total case time is still unknown.

Integration complexity favors Python. It imports directly into the existing control plane and its tests, adds no dependency and needs no new CI job. A Rust runner needs a second toolchain in development and CI, an ADR 0024 review of the five crates, and a process or FFI boundary to the Python control plane. It also needs ongoing conformance work: three parser divergences surfaced within one small corpus.

**Provisional recommendation:** keep the first runner in Python, behind this language-neutral contract, and keep the conformance corpus. This is evidence for the coordinator's decision, not an accepted decision.

Revisit this if any of the following holds:

- Measured #85 runs show the runner's own CPU or startup is a material share of case time.
- Runner processes are started per action, or at a fan-out where the roughly 15 MiB difference per process matters.
- Isolation requirements favor a single static binary.
- The contract must be served to non-Python hosts without the control plane.

Numerical thresholds should come from an approved #85 baseline, not from this replay.

**Migration impact:** because the contract is versioned JSON lines and the corpus pins outputs byte for byte, a later Rust runner could replace the Python one behind the same contract. The corpus would act as the gate. Keeping both implementations long term would duplicate the policy rules. Only one should be the product runner.

## Reproduce

From the repository root, with the frozen environment:

```sh
uv run --frozen python -m pytest tests/test_p03_runner.py
uv run --frozen python -E -s experiments/p03-runner/python/run_replay.py \
  experiments/p03-runner/cases/valid/shop-lost-ack-committed.json
```

For the Rust comparison, use a private toolchain directory outside the repository. Nothing is installed globally. `rust-toolchain.toml` pins 1.100.1.

```sh
export RUSTUP_HOME=$TMP/rustup CARGO_HOME=$TMP/cargo CARGO_TARGET_DIR=$TMP/target
rustup toolchain install 1.100.1 --profile minimal --component rustfmt --component clippy
cd experiments/p03-runner/rust && cargo fetch --locked && cargo build --release --offline --locked
cargo fmt --check && cargo clippy --offline --release -- -D warnings && cd -
P03_RUST_RUNNER=$CARGO_TARGET_DIR/release/p03-runner uv run --frozen python -m pytest tests/test_p03_runner.py
uv run --frozen python -I experiments/p03-runner/bench.py --python .venv/bin/python \
  --rust $CARGO_TARGET_DIR/release/p03-runner --out result.json
```

## Limits and untested directions

- One host, one operating system and one CPU architecture. Linux, containers and other machines are untested.
- Python was always measured before Rust, with no rotation. Wall times include the harness's process creation, and no CPU pinning or isolation was applied.
- Only synthetic replay was measured, with a deterministic proposer. There was no model, browser, real target, network I/O or concurrent runners. Model and browser latency, and the runner's share of a real case, are unmeasured.
- `cargo build --offline` succeeded from staged crates, but network access was not blocked. Disconnected operation under ADR 0024 has therefore not been demonstrated. The crates' license files and notices were read only from their `Cargo.toml` license fields. No full ADR 0024 review of the Rust dependencies was done.
- Duplicate JSON keys are still accepted by both implementations. Other parser behavior, such as very large inputs near the limit on other platforms and Unicode normalization, is untested beyond the committed cases.
- No PyO3 or subprocess integration with the control plane was built, so the integration costs above are assessed, not measured.
- The scripted proposer ignores observations. A proposer that reacts to observations, a held-out corpus and evaluator independence (#82) are out of scope.
- The Rust comparison is not part of `make check` or CI. Without `P03_RUST_RUNNER`, the pytest comparison skips.
