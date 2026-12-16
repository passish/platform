# #81 runner experiment: typed action and observation contract, Python and Rust

Refs [#81](https://github.com/passish/platform/issues/81) and [#80](https://github.com/passish/platform/issues/80). The contract, results, provisional recommendation and limits are in [P03 runner boundary and language comparison](../../docs/p03-runner.md). This directory is an isolated experiment. It is not part of the default build, CI, the product runtime or any deployment. It uses only synthetic data, offline replay and a deterministic proposer. No model is used.

| Path | Content |
|---|---|
| `python/p03_runner/` | Python implementation, standard library only. It has `domain` (policy), `run` (loop and ports), `proposer`, `replay`, `contract` (wire) and `cli` modules. |
| `python/run_replay.py` | Entry point: `python -E -s run_replay.py [--repeat N] CASE_FILE` |
| `rust/` | Rust implementation with the same module split. It uses `serde_json`, and `serde` without derive. `Cargo.lock` is committed and `rust-toolchain.toml` pins 1.100.1. |
| `cases/valid/`, `cases/invalid/` | Matched replay inputs, shared by both implementations |
| `cases/expectations.json` | Hand-written outcome or error for every case. The runners never read it. |
| `bench.py` | Runs conformance, startup, warm-cost and peak-RSS measurement for both implementations |
| `evidence/results-2026-12-16.json` | Contract v1 results, measured at head 0977aad and preserved unchanged |
| `evidence/results-2026-12-16-v2.json` | Contract v2 results, the disconnected build and the dependency license summary. Neither evidence file contains paths. |

The contract is `p03.runner.v2`. Exit codes: 0 for an outcome, 2 for a contract error, 64 for usage and 66 for an unreadable file. The command line never reads more than one byte past the 64 KiB limit. Build Rust outputs outside the repository with `CARGO_TARGET_DIR`. The repository ignores no `target/` directory. `tests/test_p03_runner.py` checks the Python implementation offline. It also compares the Rust binary byte for byte when `P03_RUST_RUNNER` points to one.
