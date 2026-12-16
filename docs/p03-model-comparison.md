# P03 local model comparison: 35B A3B and 9B (#91)

[Issue #91](https://github.com/passish/platform/issues/91) · [Agent calibration](p03-agent.md) ([#85](https://github.com/passish/platform/issues/85)) · [Plan #80](https://github.com/passish/platform/issues/80#issuecomment-7761408995) · [Protocol](https://github.com/passish/platform/issues/85#issuecomment-7762201614) · [Validation](validation.md#v004-agent-evaluation) · [Dependency policy](adr/0024-dependency-freedom.md)

Scope: P03, BC05 and BC09, D052 and D061, V001 and V004. This page records an isolated experiment on one shared host on 2026-12-16. It is public calibration, not acceptance. D061 stays proposed and V001 and V004 stay untested. No configuration is ranked or promoted.

## Outcome

**No 35B inference took place.** The pre-load memory gate refused every time it was checked, so the model was never loaded. 0 of 48 planned model runs exist, so there are no matched pairs and nothing is compared. The reason is a host resource limit measured against thresholds fixed in advance. It is not a property of the model, the harness or the protocol.

The guard, the staged session, the matched comparison and their tests are ready, and the stage-0 evidence below can be reproduced. A run needs a host, or a quieter state of this host, that passes the same gate unchanged.

## What exists

The experiment is in `experiments/p03-model-comparison/` with its README. Offline tests are in `tests/test_p03_model_comparison.py`. It adds no agent, scorer, configuration or prompt. It runs the #85 preflight, trial and summary from `experiments/p03-agent` unchanged.

| Part | Purpose |
|---|---|
| `thresholds.json` (`p03-model-comparison-guard/1`) | Pre-load gate and in-run stop rules, committed before any measurement of the 35B model |
| `p03compare/memory.py` | Read-only sampling of the kernel pressure level, page counts, swap, disk and the physical footprint of other inference processes; the gate; the stop rules |
| `p03compare/stage0.py` | Checks that load no model: configuration and safetensors headers, serving support, file digests, the gate |
| `p03compare/session.py` | Gate, temporary server, settle, #85 preflight, #85 trial, #85 summary, each under one watchdog |
| `p03compare/compare.py` | Matched comparison of two #85 evidence files |

### Pre-registered gate and stop rules

The gate must pass immediately before the server starts. Every rule is a reason to refuse:

- the kernel memory pressure level is not normal;
- reclaimable memory (free, inactive, speculative and purgeable pages) is below the text weights plus 2 GiB;
- the text weights exceed 90% of the device's recommended GPU working set;
- disk free is below 21 GiB;
- another inference process (`mlx_lm`, oMLX, Ollama, llama.cpp, vLLM, LM Studio) has a physical footprint of at least 1 GiB.

Reclaimable memory deliberately excludes compressible anonymous memory. `mlx-lm` 0.32.2 raises the process's wired limit to the recommended working set at server start, so resident weights cannot be compressed or swapped. Everything else on the host must then fit in what is left.

During the session a watchdog samples every 2 s. It stops the current stage's process group and the server on: critical pressure; warning pressure for 30 s; swap growth of 2 GiB over the pre-load baseline; less than 0.5 GiB free, speculative and inactive memory for 30 s; disk free below 20 GiB; or an overlapping inference process. A stopped stage is recorded with its reason, and nothing is rerun.

Guard failures and teardown:

- **The guard itself failing.** If the watchdog cannot sample or cannot write its log, the run is no longer guarded. That is a stop (`monitor_failure`), recorded with the stage it happened in and the exception type, and it terminates the workload. If the baseline sample fails, the session records a refusal and starts nothing.
- **A stop at any time.** A stop is recorded even when it lands between stages or races a process start. A process registered after a stop is terminated at once, and no later stage starts.
- **No false success.** The session's verdict is `completed` only when every stage returned `ok` and no stop occurred. This holds even if the stop came after the last stage.
- **Reaping and stragglers.** A process group is signalled only while its leader is registered and not yet reaped, under the same lock as reaping, so a reused process ID is never signalled. When a leader exits, anything left in its group is killed before the leader is reaped and unregistered.
- **Timeouts and termination.** On a timeout, a stop or any other exception, the group gets SIGTERM and then SIGKILL after a grace period.

An earlier version of the watchdog thread exited silently when sampling raised after the baseline. It left no stop reason and the workload kept running. That defect was found in review after the gate checks below. It could not affect them, because each refused before the watchdog started.

The physical footprint comes from `top`, because a model server's resident set size does not include its GPU buffers. #85 recorded 64–94 MiB RSS for a server whose footprint was about 6.3 GB.

### Matched comparison

`compare.py` matches runs by configuration, product, variant and attempt. A run present in only one trial is listed and never compared. It refuses the comparison if the trials differ in any configuration digest, instruction digest or inference setting (except the loopback URL), in the bridge or its key, in bounds, repeats, driver, sandbox, Playwright, Pydantic AI, OpenAI client or browser version. Differences in harness source digests are reported, not refused, because the 9B trial ran at an earlier commit (below).

Each measure is reported separately for each model and configuration, never combined:

- target completion from target state, and completion-claim disagreements;
- missing reports, proposer stops as recorded and reclassified, runner stops;
- defects matched where the fixture displays the evidence (`defect`) and where it does not (`incomplete`, with the bridge's `unobservable_expected`);
- ambiguities flagged, missed, unresolved or reported as defects, and runs with mutations under ambiguity;
- unsupported, unmatched (false), duplicate and reported findings;
- case wall time, model requests, input and output tokens, the largest request latency, browser failures, contract failures and raw telemetry values.

Following #85, a recorded `invalid_output` whose request reached the 60 s cap is also counted as `inference_timeout`, and the recorded value is kept. Applied to the 9B records, this reclassifies one A run (60,006 ms), as #85 reports.

## Matched protocol

The planned 35B trial duplicates the 9B paired-instruction trial:

- `p03agent.trial --driver playwright --repeats 3 --config configs/scripted.json --config configs/pydantic-ai-a.json --config configs/pydantic-ai-b.json`, timeout 5000 ms, sandbox on;
- 2 products × 4 variants × 3 repeats × (scripted control, A, B), so 72 runs: 48 model runs and 24 scripted, with the same rotation and seed schedule `p03-agent-seeds-1`;
- 30 actions and 120 s per case, a 60 s cap per request, one browser, one candidate and one inference request at a time;
- a temporary `mlx-lm` 0.32.2 (MLX 0.32.5) server with the flags the 9B server used (`--max-tokens 512`, `--chat-template-args {"enable_thinking":false}`, `--prompt-cache-size 1`, `--allowed-origins http://127.0.0.1`), the same sandbox profile and the same offline environment variables.

Harness provenance:

- **9B measurement.** The 9B trial ran at `6114ee3`.
- **35B gate checks.** These ran on this branch at the #85 head `80b6be3`. Between `6114ee3` and `80b6be3`, `host.py` and `paths.py` load the #84 correlation module by file path, and `trial.py` restores `TMPDIR` before the evaluator. `candidate.py`, `adapter.py`, `targetproc.py`, the configurations, prompts, bridge and key are byte-identical.
- **Branch now.** The branch is rebased onto the merged #95 (`4fdb062`), which changed the harness again after both of the above:
    - The candidate now classifies a failed request through its exception chain. A request timeout is recorded as `inference_timeout` instead of `invalid_output`. This changes only the recorded stop reason, which `compare.py` already reclassifies for the 9B records.
    - The candidate environment sets `PYDANTIC_AI_NO_BANNER=1`.
    - Exit-status reporting in `host.py` changed, along with type annotations.
    - Message construction, configurations, prompts, the bridge, the key, `targetproc.py` and both dependency locks are unchanged (checked with `git diff 80b6be3 4fdb062`).
- **Comparing a future run.** A 35B run at the merged head would therefore carry different harness source digests from the 9B trial. `compare.py` reports them under `source_differences` and does not refuse. The recorded stop reasons should be compared with the reclassified 9B values.

Behavioural equivalence for proposals was not tested separately.

## Stage 0: the artifacts, without loading

Recorded in `experiments/p03-model-comparison/evidence/preflight-20261216.json`. Configuration, template and tokenizer files and safetensors headers were read, and every file was hashed. No model directory was written.

| | 9B (reference) | 35B A3B |
|---|---|---|
| Directory | `Qwen3.5-9B-MLX-4bit` | `Qwen3.6-35B-A3B-UD-MLX-3bit` |
| Generation (name, template) | Qwen3.5 | Qwen3.6 |
| `model_type`, architecture | `qwen3_5`, dense | `qwen3_5_moe`, mixture of experts: 256 experts, 8 routed per token plus a shared expert |
| Layers (linear, full attention) | 32 (24, 8) | 40 (30, 10) |
| Hidden size, KV heads | 4096, 4 | 2048, 2 |
| Quantization | 4-bit affine, group 64, uniform | 3-bit affine base, group 64, mixed: 117 tensors at 3, 123 at 4, 2 at 6, 270 at 8 bits |
| Weights: all, vision tower, text | 5.54, 0.85, 4.69 GiB | 16.18, 0.83, 15.35 GiB |
| Licence or model card file | none | none |

- Confounders. Any outcome difference would mix generation, architecture (dense or mixture of experts, depth, width), quantization method and bit width, and conversion. None can be attributed to parameter count. "35B A3B" is the artifact's name, and active parameters per token were not measured.
- Provenance. The 35B chat template contains the comment `Unsloth fixes - developer role, tool calling`, and the directory name contains `UD`. Together these suggest a third-party dynamic quantization, but the conversion source is not recorded locally. As with the 9B artifact, the licence and provenance are unknown here.
- Chat template. The templates differ: the 35B template merges a leading system and developer message and changes tool-call argument handling. For the candidate's message shape (one system message with the A or B instruction text, then one user message, generation prompt, thinking disabled), both templates render identical text and identical token IDs. This was checked with the tokenizers only. The full candidate history messages were not rendered.
- Serving support. The installed `mlx-lm` 0.32.2 has a `qwen3_5_moe` module that drops vision weights when loading. It was not exercised.
- Device. Apple M3, 24 GiB unified memory, recommended GPU working set 17.76 GiB. The 35B text weights are 86% of it, which is inside the 90% rule. With the weights resident, 8.65 GiB would remain for the operating system and every other workload.

## Gate results

| Check (EET) | Other model loaded | Pressure | Reclaimable | Required | Wired | Compressor | Swap used | Disk free | Result |
|---|---|---|---|---|---|---|---|---|---|
| 10:20, live control | 9B server (#85) | normal | 5.20 GiB | 17.35 GiB | 8.71 GiB | 5.27 GiB | 5.57 GiB | 66.4 GiB | refused: reclaimable, overlapping inference |
| 10:48, stage 0 | none | normal | 7.35 GiB | 17.35 GiB | 3.81 GiB | 5.08 GiB | 5.53 GiB | 65.7 GiB | refused: reclaimable |
| 10:50, session gate after #85 and #93 released the slot | none | normal | 8.20 GiB | 17.35 GiB | 3.69 GiB | 4.25 GiB | 5.51 GiB | 64.3 GiB | refused: reclaimable; no process started |

Other users' applications and agent sessions were running throughout. They were not stopped, reconfigured or inspected beyond aggregate counters. The first row is also the live negative control: the gate identified the 9B server as an overlapping inference process. That check also exposed a defect, where a refused session tried to join a watchdog thread it had never started. It was fixed, and a test now covers it.

Swap used was already 5.5 GiB of 7 GiB allocated. Loading 15.35 GiB of wired weights would have forced roughly 8 GiB more of other workloads into compression or swap. The 2 GiB swap-growth rule would very likely have stopped the run during load. The gate prevents that pressure on other users' processes instead of detecting it after the fact.

## Not verified

Because the model was not loaded, none of the following exist for the 35B model: served identity and system fingerprint, seed behaviour, whether `enable_thinking: false` is honoured in generation, load time, memory footprint, latency, tokens, the isolation probe against its server, the #85 host controls under this session, and every outcome measure. The scripted control was not rerun either: the session runs it inside the trial, after the gate.

## Private records

Stage-0 results, gate session records and the per-sample memory logs are kept outside the repository in a private directory (mode 0700) with SHA-256 digests. The location was given to the coordinator and to #92 directly. The records contain synthetic fixture data and aggregate host counters only. No model output exists.

## Checks run

- `tests/test_p03_model_comparison.py`: 47 offline tests in the default environment, with no model, browser or system counter. They cover:
    - `vm_stat`, swap and `top` parsing;
    - foreign-inference detection, excluding the session's own server, small processes and unrelated commands;
    - aggregate-only public samples;
    - each gate rule, and the session refusing at the gate without starting any process;
    - each stop rule, including sustained-versus-brief warning pressure and starvation;
    - the watchdog terminating a registered process group on critical pressure and leaving a quiet run alone;
    - a sampling or logging failure after the baseline, recorded as `monitor_failure` with its stage and terminating the workload;
    - a baseline failure that starts nothing;
    - a stop racing a process start;
    - a stop between stages, which prevents the next stage;
    - a stop during a stage that exits 0, which still fails the stage;
    - a stop after the last stage, which is never a success;
    - stragglers killed and the leader unregistered on exit, with no signal after reaping;
    - cleanup of a timed-out group;
    - escalation from SIGTERM to SIGKILL;
    - server and trial arguments against the 9B trial record;
    - stage-0 header and metadata reading without writes;
    - the comparison reproducing the #85 per-case notation and published totals on the 9B evidence;
    - refusal on each tampered configuration, inference setting, key, repeat count, bound, sandbox flag and duplicate run;
    - unmatched runs listed and not compared;
    - separate counting of a changed measure;
    - timeout reclassification.
- Mutation checks: each of 12 deliberate breaks made a test fail. The 11 watchdog regressions also fail against the previous watchdog. The breaks were: no check for a stop between stages; a late stop reported as success; stragglers not killed on exit; a stop racing registration ignored; warning pressure without the sustain window; no swap-growth stop; own server counted as foreign; starvation never reset; bridge differences ignored; inference settings ignored; process groups not killed; vision weights counted as text.
- Live: the gate with the 9B server loaded, stage 0, and the full session, which refused at its gate with no server, browser or candidate started.
- Ruff check and format over the experiment and the test file. ty over the test file. Repository `make check` steps:
    - After rebasing onto `4fdb062`, these passed: Ruff check and format, ty, the boundary check, `check_docs.py`, the full pytest suite (1140 passed, 266 skipped for PostgreSQL, after the watchdog fix), the Zensical strict build and the site check.
    - Frontend steps: not run. The host has Bun 1.3.5, the repository pins 1.4.5, and no frontend file changed.

## Limits

- One host and one model artifact. The thresholds are a judgement for a shared 24 GiB host. They were fixed before measuring the 35B model and were not changed after it was refused.
- Reclaimable memory is a conservative estimate. macOS might have compressed other workloads well enough to fit the weights, but the gate exists so that this is not tested on other users' processes.
- The guard reads counters every 2 s. A fast spike between samples is not seen, and the pressure level is the kernel's own classification.
- Even if a run had happened: 3 repeats on 8 public cases, and a comparison confounded by generation, architecture and quantization, as above.

## Hand-off

Coordinator-owned: navigation, ADR, validation state, roadmap and traceability. To produce the 48 runs, the owner can choose a host or time where the unchanged gate passes (about 17.4 GiB reclaimable with no other model loaded), or a smaller artifact as a separate, newly declared comparison. Changing the thresholds after this observation would need a recorded reason.

## Rollback

Remove `experiments/p03-model-comparison/`, `tests/test_p03_model_comparison.py` and this page. Nothing else changes.
