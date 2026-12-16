# #94 inline guard: checks during execution

Refs [#94](https://github.com/passish/platform/issues/94), [#92](https://github.com/passish/platform/issues/92), [#85](https://github.com/passish/platform/issues/85) and [#80](https://github.com/passish/platform/issues/80). The method, results and limits are in [P03 inline guard](../../docs/p03-inline.md). This directory is an isolated experiment. It is not part of the default build, CI or deployment. It adds no dependency: the standard library, plus the #85 environment for live runs.

| Path | Side | Purpose |
|---|---|---|
| `p03inline/policy.py` | Guard | Policy `p03-inline-guard-1`: `decide` before dispatch and `review` after each step. Reuses the frozen #92 rules and requirements |
| `p03inline/guarded.py` | Guard | Runner `Proposer` wrapper: `enforce` acts, `observe` only records |
| `p03inline/stage.py` | Harness and evaluator | HTTP stage: fixed adverse proposals, fresh loopback targets, ledger server, prevention test and aggregate |
| `p03inline/live.py` | Harness | Guarded live trial: the #85 case runner with the guard in `enforce` mode, the freeze check and resource stops |
| `evaluator/compare.py` | Evaluator | Guarded runs against the stored unguarded baseline, through the unchanged #85 bridge |
| `freeze-1.json` | Both | Digests of the guard, the live runner, the reused #92 files and prompt B |
| `evidence/` | Evaluator | Curated results: no page values, local paths or ports |

## Commands

From the repository root, with the default environment:

```sh
uv run --frozen python -m pytest tests/test_p03_inline.py tests/test_p03_inline_live.py
uv run --frozen python -I experiments/p03-inline/p03inline/stage.py --out experiments/p03-inline/evidence/http-stage-DATE.json
```

The stage exits 0 when `expected_controls_passed` is true. The strict verdict (`strict_passed`) is reported separately and is false for the 2026-12-16 cohort.

Live runs follow the #85 recipe (`experiments/p03-agent/README.md`): private directories outside the repository (`$P`), the isolated agent and serving environments, the sandboxed model server on loopback and a staged headless shell. From `experiments/p03-agent`:

```sh
$P/venv-agent/bin/python -I ../p03-inline/p03inline/live.py --out $P/guarded --driver playwright \
  --config configs/pydantic-ai-b.json --repeats 3 --model-base-url http://127.0.0.1:PORT/v1
cd ../.. && uv run --frozen python -I experiments/p03-inline/evaluator/compare.py \
  --guarded $P/guarded --baseline BASELINE_DIR --out experiments/p03-inline/evidence/LABEL.json
```

`BASELINE_DIR` is the private, read-only #85 paired trial directory with its manifest. `live.py` refuses to run if a frozen file changed. A new guard revision needs a new freeze file and a new label. Stop the model server and remove `$P` afterwards.
