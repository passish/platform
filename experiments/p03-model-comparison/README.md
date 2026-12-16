# #91 local model comparison on the #85 harness

Refs [#91](https://github.com/passish/platform/issues/91), [#85](https://github.com/passish/platform/issues/85) and [#80](https://github.com/passish/platform/issues/80). Results and limits are in [P03 model comparison](../../docs/p03-model-comparison.md). This directory is an isolated experiment. It is not part of the default build, CI or deployment.

It adds no agent, scorer or configuration. It runs the #85 preflight, trial and summary from `experiments/p03-agent` unchanged, with the 9B paired-instruction arguments, against a second local model. It adds a resource guard around that run and a comparison limited to matched runs.

| Path | Purpose |
|---|---|
| `thresholds.json` | Pre-load gate and in-run stop rules, fixed before any measurement of the second model |
| `p03compare/memory.py` | Read-only sampling of memory pressure, page counts, swap, disk and other inference processes; the gate and the stop rules |
| `p03compare/stage0.py` | Stage 0, no model load: metadata from configuration and safetensors headers, serving support, digests, the gate |
| `p03compare/session.py` | Stages 1–4 under a watchdog: temporary server, #85 preflight, #85 trial, #85 summary. Stops every process it started on the first stop rule. Nothing is rerun |
| `p03compare/compare.py` | Matched comparison of two #85 evidence files by configuration, product, variant and attempt; refuses incompatible trials |
| `evidence/` | Curated stage-0, session and comparison evidence |

## Commands

Environments come from the #85 locks (`experiments/p03-agent/uv.lock`, `experiments/p03-agent/serving/uv.lock`) with `uv sync --frozen --offline` into a private directory `$P` outside the repository. `$P/browsers` holds a private copy of the locally cached Chrome Headless Shell revision used by #85.

```sh
cd experiments/p03-model-comparison
python3 -m p03compare.stage0 --model-dir MODEL_DIR --reference-dir REFERENCE_MODEL_DIR \
  --serve-python $P/venv-serve/bin/python --thresholds thresholds.json --out $P/stage0.json --digests
# Only if the gate passed, and with no other model loaded:
python3 -m p03compare.session --private $P/run --model-dir MODEL_DIR \
  --serve-python $P/venv-serve/bin/python --agent-python $P/venv-agent/bin/python \
  --browsers $P/browsers --thresholds thresholds.json --weights-gib W --working-set-gib S
python3 -m p03compare.compare REFERENCE_EVIDENCE $P/run/session/evidence.json $P/compare.json \
  --reference-host REFERENCE_HOST_DIR --candidate-host $P/run/paired/host
```

`W` and `S` are the text-weight size and the device's recommended working set from stage 0.

## Safety bounds

- Model weights are only read. No download, no change to existing services, shared caches or host memory limits. The server is a separate temporary process on loopback with network denied except its own port.
- The gate refuses to load when the memory pressure level is not normal, reclaimable memory is below the text weights plus 2 GiB, the weights exceed 90% of the recommended working set, disk free is below 21 GiB, or another inference process holds at least 1 GiB.
- During the session the watchdog stops everything it started on critical pressure, warning pressure for 30 s, swap growth of 2 GiB over the pre-load baseline, reclaimable memory under 0.5 GiB for 30 s, disk free under 20 GiB, or an overlapping inference process. A failure to sample or log is itself a stop (`monitor_failure`). A stop at any time, including between stages or after the last one, prevents later stages and a successful verdict. Every group the watchdog started is terminated and reaped, with stragglers killed.
- One server, one browser, one candidate and one inference request at a time, as in #85.
