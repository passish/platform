# #92 post-run business checks

Refs [#92](https://github.com/passish/platform/issues/92), [#85](https://github.com/passish/platform/issues/85) and [#80](https://github.com/passish/platform/issues/80). The method, results and limits are in [P03 post-run business checks](../../docs/p03-hybrid.md). This directory is an isolated experiment. It is not part of the default build, CI or deployment. It uses the standard library only.

| Path | Side | Purpose |
|---|---|---|
| `p03hybrid/visible.py` | Detector | Rebuilds the candidate-visible history from a host record's runner envelopes |
| `p03hybrid/checks.py` | Detector | Detector `p03-hybrid-detector-1`: checks, uncertainty, mutation flags |
| `p03hybrid/requirements-v1.json` | Detector | The public #85 task requests and action interface, nothing else |
| `freeze-1.json` | Both | Digests of the frozen detector files and `tests/test_p03_hybrid.py` |
| `evaluator/compare.py` | Evaluator | Scores the model report and the detector output separately with the unchanged #85 bridge |
| `evidence/` | Evaluator | Curated comparisons: no page-derived values, no local paths |

```sh
uv run --frozen python -m pytest tests/test_p03_hybrid.py tests/test_p03_hybrid_compare.py
uv run --frozen python -I experiments/p03-hybrid/evaluator/compare.py --runs RUN_DIR \
  --label LABEL --original experiments/p03-agent/evidence/paired-instructions-20261216.json \
  --out experiments/p03-hybrid/evidence/LABEL.json
```

`RUN_DIR` is a private, read-only trial directory outside the repository. Changing a frozen file makes `compare.py` refuse to run. A new detector revision needs a new freeze file and a new label.
