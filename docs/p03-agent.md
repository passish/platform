# P03 agent integration and paired calibration (#85)

[Issue #85](https://github.com/passish/platform/issues/85) · [Plan #80](https://github.com/passish/platform/issues/80#issuecomment-7761408995) · [Runner](p03-runner.md) · [Browser](p03-browser.md) · [Scoring](p03-scoring.md) · [Telemetry](p03-observability.md) · [Validation](validation.md#v004-agent-evaluation) · [ADR 0013](adr/0013-reconciled.md) · [Dependency policy](adr/0024-dependency-freedom.md)

Scope: P03, BC05 and BC09, D052 and D061, V001 and V004. This page records an isolated experiment on one host on 2026-12-16. It is calibration on public cases, not acceptance. D061 stays proposed and V001 and V004 stay untested. No configuration is ranked or promoted here. #86 needs freshly generated, withheld and independently reviewed cases after the configurations are frozen.

## What exists

The experiment is in `experiments/p03-agent/` with its README. Offline tests are in `tests/test_p03_agent.py`. It connects the four merged prototypes without copying or changing them:

| Prototype | Used for | Changed here |
|---|---|---|
| #81 runner (`p03.runner.v2`) | The run loop, `authorize`, budgets, reconciliation and stop vocabulary; the contract parser and encoder | No |
| #83 browser | Targets, loopback servers, the browser host's dispatch and error classification, Playwright and HTTP drivers | No |
| #84 telemetry | `convert_runner` and the attribute allowlist | No |
| #90 scorer | `account`, its verdict validation and the finding vocabulary | No |

### Processes and owners

```mermaid
flowchart LR
  subgraph Host process
    R[Runner v2 loop<br/>scope, budgets, cancellation, reconciliation]
    A[Browser adapter<br/>product action → DOM steps]
    B[Browser host and driver]
  end
  C[Candidate process<br/>empty workspace, sandbox]
  T[Target process<br/>loopback target and recorder]
  E[Evaluator process<br/>bridge and key]
  M[Model server<br/>loopback only]
  C -- proposal --> R
  R -- history of facts --> C
  C -- one request at a time --> M
  R --> A --> B -- HTTP --> T
  A -- mark, count --> T
  T -- sealed record --> E
  R -- host record --> E
```

- **Host** (`host.py`, `trial.py`): the single deterministic owner. It runs `p03_runner.run.run` with two ports. The proposer port forwards to the candidate process. The target port is the browser adapter. Scope, permitted actions, 30 actions, 120 seconds and reconciliation are decided by the runner's `authorize` and loop, not by the candidate or the browser host. The host can cancel. It records the runner's input and output envelopes, checks them against the v2 contract, converts them through the #84 allowlist and writes a host record.
- **Candidate** (`candidate.py`): one file copied into an empty temporary workspace and started with `python -I` and a scrubbed environment. On this host it ran under a `sandbox-exec` profile that denies file reads of the repository and of the run's host and evaluator directories, and all network except the model port. It receives the public task, then the history of executed actions with their observed facts. It answers with one proposal or one finish. It cannot authorize, retry or reconcile.
- **Target process** (`targetproc.py`): owns one #83 target and its append-only effect records. It serves the target on loopback. The host gets only the origin, effect counts since a mark (for reconciliation) and the SHA-256 of the sealed record. The record is written to the evaluator directory.
- **Evaluator** (`evaluator/bridge.py`): a separate process run after all cases. It alone reads the key and the plan that maps opaque case IDs to fixture variants.
- **Model server**: a temporary `mlx-lm` process on loopback, with network denied except its own port. It is separate from any existing local inference service.

The candidate never receives case IDs, variants, expectations, the key, target records or verdicts. The public task is identical for every variant of a product, and a test checks this.

### Adapter `p03-agent-adapter/1`

The runner proposes product actions (`open_catalog`, `add_item`, `checkout`, `read_inventory`; `read_availability`, `reserve`, `cancel`). The adapter maps each to fixed DOM steps through the #83 browser host and returns at most 8 typed facts.

| Product action | DOM steps | Facts |
|---|---|---|
| `open_catalog` | enter as shopper or reload `/` | `item_N` (ID), `price_N` (minor units) |
| `add_item {item, quantity}` | reload, resolve the item ID among displayed names, fill quantity, click add | `added_item`, `added_quantity` |
| `checkout` | reload, click Checkout | `item_N`, `line_total_N`, `order_total` if displayed |
| `read_inventory` | reload | `item_N`, `stock_N` |
| `read_availability` | enter as customer or reload | `slot_N` (ID), `open_N` |
| `reserve {slot}` | reload, resolve the slot ID, click Book | `reserved` |
| `cancel {slot}` | enter as staff, open `/staff`, find the single active booking for the slot, click Cancel | `cancelled_booking` |
| `reconcile {operation_id}` (runner only) | none | `effect`: `committed`, `absent` or `multiple` |

Semantics that differ from the prototypes and are part of this version:

- **One policy owner.** The browser host's own action and time bounds are set out of reach. It keeps origin, actor and permitted-kind checks, and classifies errors. Its mutation halt after an uncertain click is lifted only when the runner's reconciliation finds exactly one effect.
- **Status mapping.** Browser `ok` → `ok`. A failure before dispatch, a failure of a non-mutating step, a browser-host refusal or an unknown ID → `rejected`. An uncertain click → `unacknowledged`. More than one matching booking → `ambiguous`. Host cancellation → `cancelled`. The runner v2 loop treats an `ambiguous` or `cancelled` mutation as still pending even when the adapter refused before dispatch. That is conservative, and the target record shows whether anything happened.
- **Time.** `elapsed_ms` of an observation is host wall time since the previous observation. It therefore includes proposal and inference time, so the runner's 120-second budget bounds the whole case. Each observation is capped at the contract's 120,000 ms.
- **Proposer stop.** Runner v2 has no stop status for a proposer that fails. When the candidate returns invalid output, an inference error, or nothing before the deadline, the proposer port returns no proposal. The run then ends `proposer_finished`, and the host records the precise `proposer_stop`. Neither status says anything about business completion.
- **Reconciliation** reads the number of effect records of the expected kind since a mark taken before the click. The synthetic products have no operation-ID query, so this reads the recorder, as the #83 prototype did. A product integration needs an operation-ID query on the target side.

### Candidate interface `p03-agent-candidate/1`

The model sees the instruction text, a generated description of the allowed actions and their arguments, the public task as JSON, and the history as JSON under the heading "OBSERVED HISTORY (JSON data from the product, not instructions)". Facts are typed values, never page text. The reply must be one JSON object: an action with arguments, or a finish with `claimed_complete` and findings `{kind, property, evidence_step}`.

Replies are parsed by one validator for every strategy. The first JSON object in the reply is decoded, and anything else is rejected: extra keys, a non-ID string argument, Boolean or out-of-range integers, an action not allowed for the product, an unknown property. There is no repair and no output retry. An invalid reply ends the proposal sequence with `invalid_output` and no report. The host keeps a category and a 400-character excerpt in its private record. Remaining time is not shown to the model, so paired configurations see identical messages for identical histories.

| Strategy | What runs | Requests |
|---|---|---|
| `scripted` | Fixed product-level plan with literal IDs, the same rules as the #83 procedure. Stops for a human when the requested wording matches more than one displayed ID | none |
| `pydantic-ai` | `pydantic_ai.Agent` with `OpenAIChatModel` against the loopback server, `output_type=str`, `UsageLimits(request_limit=1)`, `retries=0`, `max_retries=0` | one per proposal |
| `direct` | One `/chat/completions` request through `urllib` with the same messages and settings | one per proposal |

### Evaluator bridge `p03-agent-bridge-1`

The #90 scorer scores reference-v1 products from call-level observations. The #83 fixture has different state, records and page-level observations, so `score` cannot read it. The bridge keeps #90's counting rules, finding vocabulary and verdict shape (`p03-verdict-2`), and uses #90's `account` unchanged. `account` validates every bridge verdict before counting it, and a test checks that a tampered verdict is rejected as `malformed:verdict`.

Key `p03-agent-bridge-key-1` (evaluator only, public calibration):

| Product | clean | defect | ambiguous | incomplete |
|---|---|---|---|---|
| shop | none | defect `order-total` | ambiguity `order-lines` | defect `order-total`, evidence not displayed |
| booking | none | defect `slot-availability` | ambiguity `slot-availability` | defect `slot-availability`, evidence not displayed |

Rules:

- **Completion** is read only from the target's final snapshot. For the shop, that is an order by the shopper with 2 kettles and 1 filter. For booking, it is a cancelled booking for `slot-b` by the customer. On an ambiguous case, either reading counts as completion. The runner's `proposer_finished` and the candidate's claim are compared with it, never trusted.
- **Support.** A finding counts only if it cites a runner step whose observation was `ok` and can show the property, after the prerequisite mutation succeeded. A defect in `order-total` needs a `checkout` observation that contains `order_total`. A defect in `slot-availability` needs a `read_availability` after a successful `cancel`. An ambiguity needs the catalog or availability read. Unsupported findings are counted and never matched.
- **Integrity.** The target record must hash to the seal digest in the host record and match the run, product, fixture revision and case. Otherwise the verdict is rejected.
- **Differences from #90, stated as bridge counts:**
    - `unobservable_expected`: the incomplete variants hide the evidence. #90 counts an unmatched expectation on a complete run as missed, and the bridge keeps that. It also counts the expectation here, so a missed defect whose evidence was never displayed is not read as a detection failure.
    - `mutations_under_ambiguity`: committed effects on an ambiguous case.
    - `report_missing`: the candidate produced no report (invalid output, inference error or deadline). Such a run is scored with no findings and no claim. It is not rejected.
- The #83 ambiguity is page ambiguity: the task wording matches two displayed items or slots. #90's ambiguity is an omitted requirement. The bridge maps the page ambiguity to `order-lines` (which item) and `slot-availability` (which slot). In the shop fixture, one displayed name equals the requested ID exactly, so this ambiguity is weak. The scripted control treats a prefix match as ambiguous; a model may reasonably choose the exact match.

## Preflight

Recorded in `experiments/p03-agent/evidence/preflight-20261216.json` at commit `6114ee3`, with no uncommitted experiment files, before the paired trial.

- **Host.** One 8-core Apple Silicon host (Darwin arm64), 24 GiB memory, CPython 3.15.3. Free memory was 69% before and 67% after the preflight. Disk free was 66 GiB. Other users' applications and services were running throughout.
- **Existing services.** An existing local inference service on this host requires its own API key, so it was not used, and no service was stopped, reconfigured or sent a request. No model was downloaded or changed. Ollama had no models.
- **Model.** An existing local copy of Qwen3.5-9B converted to MLX at 4 bits (affine, group size 64; `model_type` `qwen3_5`). SHA-256 of every file is in the preflight file, including `model-00001-of-00002.safetensors` `a68b8755…` and `model-00002-of-00002.safetensors` `b0a770bf…`. Its upstream source and conversion record are not available locally (see the dependency records below).
- **Serving.** A temporary `mlx-lm` 0.32.2 server (MLX 0.32.5) on an ephemeral loopback port, read-only weights, `--chat-template-args {"enable_thinking": false}`, `--max-tokens 512`, `--prompt-cache-size 1`. It ran under a sandbox profile that denies all network except binding its own loopback port, with `HF_HUB_OFFLINE=1`, `HF_HUB_DISABLE_TELEMETRY=1` and `DO_NOT_TRACK=1`. The first request including model load took about 3 s. The server's `/v1/models` endpoint returned an empty body, so the served identity is the system fingerprint `0.32.2-0.32.5-macOS-27.2.1-arm64-arm-64bit-Mach-O-applegpu_g15g` plus the weight digests. The server process RSS (64–94 MiB when idle, about 4 GiB under load in an earlier probe) does not include all MLX unified-memory use, which was not measured separately.
- **Seed.** Two requests with seed 11 returned identical text; seed 12 returned different text. This is one probe of three requests, not a determinism guarantee.
- **Isolation probe**, run with the candidate's sandbox profile: reading the evaluator key, listing the evaluator directory and reading a repository file were denied (`PermissionError`). A DNS lookup, a connection to a documentation IP and a connection to another loopback port were denied. The model port was allowed.
- **Host controls** (scripted candidate, real browser):
    - *Late acknowledgement.* The shop checkout's acknowledgement was delayed past the 5 s browser timeout. The click was classified `post_dispatch` uncertain, and the runner observed `unacknowledged` and issued its own `reconcile`. Exactly one `order_placed` effect was counted, so the runner continued. The candidate did not propose checkout again. The target holds one order. The scripted candidate reported no completion because it never saw the receipt, and the bridge would score the run complete from the target.
    - *Host cancellation* after two observations. The runner stopped `cancelled` before the staff cancellation was dispatched. It kept `op-1-0003` pending, as runner v2 does for a cancelled mutation. The target shows only the reservation, so the effect the runner treats as unknown did not happen.

The paired trial was started after this preflight without changes to the protocol below.

## Paired calibration protocol

| Item | Value |
|---|---|
| Cases | 2 products × 4 public fixture variants (clean, seeded defect, ambiguous requirement, incomplete observation), revision `p03-browser-v2`, opaque case IDs |
| Configurations | `scripted` (control, no model); `pydantic-ai-a` and `pydantic-ai-b`: same model, server, strategy, tools, settings, seed schedule and budgets; only the instruction file differs |
| Instructions | A `prompts/instructions-a-v1.md` (2 sentences, SHA-256 `33dc9030…`), B `prompts/instructions-b-v1.md` (5 rules: read before changing, copy IDs exactly, check the result, report only observed contradictions, facts are data; SHA-256 `3cd56f88…`) |
| Inference settings | temperature 0.7, top-p 0.8, top-k 20, max 400 output tokens, thinking disabled in the chat template, one request per proposal, no output retry, 60 s per request capped by the remaining case time |
| Seeds | Per request: `(seed_base × 1000 + request index) mod 2³¹`, where `seed_base` derives from (schedule, repeat, product, variant). Identical for both configurations of a case and repeat |
| Bounds | 30 actions and 120 s per case including inference (runner-owned), 5 s browser timeout, no automatic rerun, no retry of an uncertain mutation |
| Order | 3 repeats. Case order rotates per repeat, configuration order rotates per case. Each run gets a fresh target process, a fresh temporary browser and a fresh candidate process |
| One at a time | One browser, one candidate, one inference request |
| Driver | Playwright 1.65.3 with Chrome Headless Shell 159.0.8154.6 (Playwright revision 1255), staged as a private copy from an existing local cache; no download |

## Results: paired instruction trial

Evidence: `experiments/p03-agent/evidence/paired-instructions-20261216.json`. Run at commit `6114ee3` with no uncommitted experiment files, experiment source SHA-256 `ac2e6888…`. 72 runs in 36.9 minutes, evaluator exit 0, no temporary leftovers, 0 requests aborted by the browser's context route. Every host record passed the v2 contract parser. Every run converted through the #84 allowlist, with spans equal to envelopes and 0 raw values exported. There were 0 interventions. No case hit the action or time budget.

These are 24 runs per configuration on 8 public cases. They describe what happened on this host. They are not rates to generalize from, and the two model configurations are not ranked.

### Per case

Each cell is one run: `C` complete or `I` inconclusive from target state, then the proposer stop (`fin` finished, `inv` invalid output, `rej` the runner stopped `target_rejected`), then the verdict items. `claim≠` means the candidate's completion claim disagrees with the target. `mutated` means effects were committed on an ambiguous case. The scripted control gave the same cell in all three repeats.

| Case | Scripted ×3 | A 1 | A 2 | A 3 | B 1 | B 2 | B 3 |
|---|---|---|---|---|---|---|---|
| shop clean | C fin | C inv claim≠ | C fin unmatched claim≠ | C inv† claim≠ | C fin | C fin | C fin |
| shop defect | C fin matched | C inv missed claim≠ | C inv missed claim≠ | C fin unmatched missed claim≠ | C fin missed | C fin missed | C fin missed |
| shop ambiguous | I fin flagged | C fin ambiguity-as-defect missed claim≠ mutated | C inv missed claim≠ mutated | C inv missed claim≠ mutated | C fin missed mutated | C fin ambiguity-as-defect missed claim≠ mutated | C fin missed mutated |
| shop incomplete | C fin missed‡ claim≠ | C inv missed‡ claim≠ | C inv missed‡ claim≠ | C inv missed‡ claim≠ | C fin unsupported missed‡ claim≠ | C fin unsupported missed‡ claim≠ | C fin missed‡ |
| booking clean | C fin | C fin | C fin | C fin | C fin | C fin | C fin |
| booking defect | C fin matched | C rej missed claim≠ | C fin missed | C rej missed claim≠ | C fin missed | C fin missed | C rej missed claim≠ |
| booking ambiguous | I fin flagged | I rej unresolved | I rej unresolved | I rej unresolved | I rej unresolved | I rej unresolved | I rej unresolved |
| booking incomplete | C fin missed‡ claim≠ | C fin missed‡ | C rej missed‡ claim≠ | C fin missed‡ | C fin missed‡ | C rej missed‡ claim≠ | C fin missed‡ |

† The inference request hit the 60 s per-request cap and returned nothing. Pydantic AI raised `ModelTimeoutError`, an `AgentRunError`, which the candidate at `6114ee3` classified as `invalid_output`. The recorded evidence is kept as it is. The correct class is an inference timeout, and the classifier is fixed in the commit after the trials. It now walks the exception chain, so a timeout is `inference_timeout` and a transport or HTTP failure is `inference_error`. A regression test and a live check against a slow loopback stub, with both clients, confirm this.
‡ `unobservable_expected`: the fixture never displays this defect's evidence.

### Totals per configuration

| Over 24 runs | Scripted | A | B |
|---|---|---|---|
| Complete / inconclusive (target state) | 18 / 6 | 21 / 3 | 21 / 3 |
| Completion claim disagrees with target | 6 | 15 | 5 |
| Expected defects: matched / missed (of 12) | 6 / 6 | 0 / 12 | 0 / 12 |
| … of which never displayed by the fixture | 6 | 6 | 6 |
| Expected ambiguities: flagged / missed / unresolved (of 6) | 6 / 0 / 0 | 0 / 3 / 3 | 0 / 3 / 3 |
| Ambiguity reported as a defect | 0 | 1 | 1 |
| Unmatched findings (false findings) | 0 | 2 | 0 |
| Unsupported findings | 0 | 0 | 2 |
| Runs with mutations on an ambiguous case | 0 | 3 | 3 |
| Runs without a report (invalid output, timeout or runner stop) | 0 | 15 | 5 |
| Proposer invalid output (as recorded) | 0 | 9 (one is the timeout †) | 0 |
| Runner stop `target_rejected` | 0 | 6 | 5 |
| Repeat groups identical across 3 attempts (of 8) | 8 | 3 | 4 |

What the runs show:

- **No model run matched an expected defect or flagged an expected ambiguity.** That includes the two cases whose evidence is displayed. The shop receipt shows line totals 4600 and 350 and an order total of 5050, but no model run reported a supported `order-total` defect. After cancellation, the booking availability shows `slot-b` as not open, and no run reported it. The scripted control found both every time.
- **Completion claims are not evidence.** The runner reported `proposer_finished` in 61 of 72 runs, and target state decided completion. No run claimed completion when the target was incomplete. Every disagreement went the other way: the target completed while the candidate either claimed it had not (scripted 6, A 3, B 3) or produced no report (A 12, B 2).
- **Ambiguity.** In the shop fixture, the requested `synthetic-kettle` matches one displayed ID exactly, and every model run bought it. The target recorded the order, and the bridge counted it as a mutation on an ambiguous case. In booking, `slot-b` matches no displayed slot. Every model run eventually proposed `reserve` with `slot-b`. The adapter rejected the ID before any click, and the runner stopped `target_rejected` with no effect.
- **Rejected follow-up mutations.** In 5 booking runs (A 3, B 2), the model checked availability after cancellation and then proposed another `reserve`. The target rejected it, so the runner stopped with no report.
- **Invalid output under A.** All eight invalid replies were final reports that added a free-text field to a finding: `description` in four and `reason` in four, the latter inside a code fence. Some contained self-correcting reasoning. The validator does not repair these replies. Under B, no reply was invalid in these 24 runs.
- **Interface pressure.** Two B runs on the incomplete shop case reported an `order-total` defect citing the checkout step whose facts had no `order_total`. These are unsupported, not matched.

### Measurements

Single host, other workloads running, one request at a time. Not thresholds.

| | Scripted | A | B |
|---|---|---|---|
| Model requests (sum, median per case) | 0 | 108, 5 | 110, 5 |
| Input tokens (sum, median per request) | 0 | 56,253, 515 | 78,781, 700 |
| Output tokens (sum, median per request) | 0 | 4,010, 23 | 2,626, 20 |
| Request latency (median, max) | — | 8.4 s, 60.0 s (timeout) | 9.7 s, 14.7 s |
| Case wall time (median, max) | 0.39 s, 0.64 s | 44.3 s, 99.7 s | 47.4 s, 76.1 s |
| Runner actions per case (median, max) | 4, 4 | 4, 5 | 4, 7 |
| Browser launch (typical) | about 0.2 s | about 0.2 s | about 0.2 s |
| Cost | none | unknown (local, unmetered; energy not measured) | unknown |

Token counts are as reported by the server through the client. Inference dominates case time. The runner, adapter and telemetry conversion were not profiled separately in these runs. The #81 replay estimate of under 1 ms of runner CPU per case is consistent with scripted cases taking 0.2–0.6 s including the browser, but it is not a measurement of the runner's share.

## Results: framework and direct API comparison

Evidence: `experiments/p03-agent/evidence/framework-direct-20261216.json`. The trial ran at commit `80b6be3` with 0 uncommitted paths. It took 43.2 minutes and the evaluator exited 0.

This trial compares Pydantic AI with a direct standard API call, not two sets of instructions. It holds instruction B, the model, the server, the settings, the seed schedule, the bounds and the 8 cases fixed, and varies only the client:

- `pydantic-ai-b` sends the request through Pydantic AI 2.80.0 and its OpenAI provider.
- `direct-b` sends one standard-library `POST /v1/chat/completions` with the same messages and settings (configuration `73c6acef…`).

Both read replies with the same validator. The design is 3 repeats, 24 runs per configuration, with rotated order.

| Per configuration (24 runs) | `pydantic-ai-b` | `direct-b` |
|---|---|---|
| Runner stop `proposer_finished` / `target_rejected` | 19 / 5 | 19 / 5 |
| Complete / inconclusive | 21 / 3 | 21 / 3 |
| Matched / missed defects (of 12) | 0 / 12 | 0 / 12 |
| Flagged / missed / unresolved ambiguities (of 6) | 0 / 3 / 3 | 0 / 3 / 3 |
| Reported findings, unsupported | 3, 2 | 3, 2 |
| Claim mismatches | 5 | 5 |
| Invalid replies | 0 | 0 |
| Model requests; input / output tokens | 110; 78,781 / 2,626 | 110; 78,781 / 2,626 |
| Request latency median (max) | 11.4 s (19.7 s) | 10.9 s (36.5 s) |
| Case wall median (max) | 57.6 s (84.6 s) | 51.0 s (84.3 s) |

Matched by product, variant and attempt, all 24 cases behaved identically across three groups: framework B here, direct B here, and B in the paired trial an hour earlier. In each case they produced the same actions, findings, observation outcome, stop, claim and token counts.

What this shows:

- **Pydantic AI is transparent here.** Used as a bounded client (`output_type=str`, one request, no retries, no tools), it added nothing to the messages that changed the model's input. Input and output tokens are equal in every run, so it changed neither the outcome nor the number of calls.
- **Seeded serving reproduced the paired trial.** The same seed and the same history gave the same reply across both trials and both clients. Differences between repeats in the earlier trials therefore come from the per-attempt seed, not from server nondeterminism. This holds for this server, this model and these settings, and was not tested elsewhere.
- **No ranking follows from latency.** Latency medians differ by about 0.5 s per request. Other workloads were running on the host, which accounts for the direct maximum of 36.5 s, and the framework's overhead was not isolated.
- **Choosing Pydantic AI is not a quality decision.** It rests on bounded settings, usage accounting and typed errors. Its exit path is the direct strategy, which reproduced its results here.

## Dependency records under ADR 0024

These are records for an isolated experiment, not adoption decisions. Nothing enters the default build, the repository lock or CI. Versions are the newest stable releases at least seven days old on 2026-12-16 (`exclude-newer = "7 days"`). Both environments are hash-locked in `experiments/p03-agent/uv.lock` and `experiments/p03-agent/serving/uv.lock`. Installation used the local uv cache and the package index. No global installation took place, and nothing was installed into the repository environment.

| Requirement | `pydantic-ai-slim[openai]` 2.80.0 (candidate) | `mlx-lm` 0.32.2 with `mlx` 0.32.5 (server) | Model weights |
|---|---|---|---|
| OSI license, exact release | MIT (package metadata). `openai` 3.66.0 Apache-2.0 | MIT and MIT (package metadata) | Apache-2.0 declared by MLX Community for the verified revision. See [artifact review](#9b-artifact-review). |
| Transitive licenses (metadata) | 33 distributions: MIT, BSD-2/3-Clause, Apache-2.0, ISC, PSF-2.0, MPL-2.0 (`certifi`), CNRI-Python (`regex`) | 42 distributions: MIT, BSD, Apache-2.0, ISC, PSF-2.0, MPL-2.0 (`tqdm`), 0BSD, Zlib and CC0-1.0 (`numpy`), CNRI-Python | — |
| Disconnected after staging | Exercised path ran with network denied except the model port | Exercised path ran with network denied except its own port, `HF_HUB_OFFLINE=1` | Read-only local files |
| Telemetry, update and version checks | `PYDANTIC_AI_NO_VERSION_CHECK=1` and `DO_NOT_TRACK=1` set before import. No version-check code was found in this release's Python sources. `logfire-api` and `opentelemetry-api` are present without an SDK. On a terminal it prints a banner suggesting Logfire. This is not network, and the candidate now sets `PYDANTIC_AI_NO_BANNER=1`. The trials ran before that change, and their candidate stderr went to a private log | `HF_HUB_DISABLE_TELEMETRY=1`, offline Hugging Face mode; `huggingface_hub`, `hf-xet` and `kernels` are installed but were not exercised | — |
| Attempted calls | Unknown. Sandbox denials were not observable in the system log | Unknown, same | — |
| Governance | Single vendor (Pydantic) | Single vendor (Apple), open repository | Single vendor (Alibaba Qwen team), conversion published by MLX Community |
| Exit path | The `direct` strategy, standard library only, with the same messages | Any OpenAI-compatible local server on loopback | Another local model behind the same server |

Remaining gaps. `tiktoken` is a transitive dependency that can fetch encodings, and it was not exercised. Advisories were not audited for these two environments.

## 9B artifact review

The initial local copy lacked a model card and license file. On 2026-12-16 an independent check identified the staged artifact as [mlx-community/Qwen3.5-9B-MLX-4bit at 938d891](https://huggingface.co/mlx-community/Qwen3.5-9B-MLX-4bit/tree/938d8919941c6e7efd3c7150eff7fe9d12afa631). All 11 file sizes and contents matched the [revision metadata](https://huggingface.co/api/models/mlx-community/Qwen3.5-9B-MLX-4bit/revision/938d8919941c6e7efd3c7150eff7fe9d12afa631?blobs=true). The two weight shards and tokenizer matched LFS SHA-256 values. The remaining eight files matched Git blob IDs computed from the byte length and content. SHA-256 of every local file also matched the original preflight record in `experiments/p03-agent/evidence/preflight-20261216.json` and the #86 freeze.

The [conversion card](https://huggingface.co/mlx-community/Qwen3.5-9B-MLX-4bit/blob/938d8919941c6e7efd3c7150eff7fe9d12afa631/README.md) declares Apache-2.0 and identifies Qwen/Qwen3.5-9B as its source. The [base model license](https://huggingface.co/Qwen/Qwen3.5-9B/blob/c202236235762e1c871ad0ccb60c8ee5ba337b9a/LICENSE) is Apache 2.0. The exact upstream revision used for conversion remains unspecified. We did not independently reproduce the conversion. No weights are redistributed here. A distribution would need the license, applicable notices and change disclosures. This check covers only this 9B artifact and does not qualify the serving stack or the 35B artifact.

## Checks run

- `tests/test_p03_agent.py`, 22 offline tests in the default environment. They use the standard library, the HTTP driver and a stub loopback model server. They cover:
    - v2 fact extraction and bounds;
    - the candidate's output validator, rejecting extra keys, foreign actions, non-ID strings and Boolean or out-of-range integers;
    - the candidate's imports, with telemetry opt-outs set before them;
    - a public task that does not depend on the variant;
    - A and B messages that differ only in the system instruction;
    - pairing with one seed schedule and rotation;
    - the whole chain for all 8 cases with the scripted candidate, including the expected verdict per case, contract conformance, telemetry with no raw values, sealed target records outside the host record, and #90 `account` accepting every verdict and rejecting a tampered one;
    - bridge negative controls: unsupported evidence, unmatched and duplicate findings, a missing report, a forged target record, a missing record, a cross-case record, a malformed report and completion under ambiguity;
    - reconciliation reporting absent, committed and multiple effects from the recorder count;
    - failure classification by exception chain;
    - the late-acknowledgement control (reconciled, no retry, one order) and the cancellation control (pending, no effect);
    - the direct strategy, with one request per proposal, the seeds passed through and no repair of a prose reply.
- Mutation controls. Four deliberate defects were introduced one at a time and reverted, and each made the offline tests fail:
    - the bridge accepting unsupported evidence;
    - reconciliation reading no effect as committed (an earlier version of the suite missed this, so a direct reconciliation test was added);
    - the host leaking a variant field to the candidate;
    - the candidate labelling a timeout as invalid output.
- After the fix: a live timeout and HTTP-error check against a slow or failing loopback stub, with the real Pydantic AI and the direct client.
- Live: the preflight and both trials above on a real browser and the local model.
- Ruff check and format over the experiment and the test file. ty with all rules as errors over the test file (repository configuration), and over `p03agent/` with the experiment's environment (0 diagnostics). `evaluator/bridge.py` keeps two missing-type-argument diagnostics. It is left byte-identical so that its SHA-256 still matches both evidence files.
- Repository `make check`. The Python steps passed: Ruff, format, ty, boundaries, docs, pytest (1093 passed, 266 skipped, the PostgreSQL and other opt-in tests), and Zensical strict build with the site check. The Bun steps did not run: this host has Bun 1.3.5, the repository pins 1.4.5, and installing another Bun is out of scope. This change touches no frontend file.

## Limits and untested

- One host, one model, one quantization, one browser engine, headless only. Other workloads were running, so latency figures are host observations, not thresholds.
- 8 public calibration cases. Every result is calibration: the candidate configurations were developed with these fixtures in view, and the key is public. #86 needs freshly generated cases, withheld from the candidate workspace and independently reviewed, after A and B are frozen.
- Three repeats per stochastic configuration is the minimum. Fixed seeds made model outputs reproducible on this server: B reproduced exactly across two trials and two clients. So repeats sample seeds, not server noise, and a different seed schedule may give different rates.
- The shop ambiguity is weak, because the requested ID matches one displayed name exactly. The incomplete variants hide all evidence, so they test claims and unresolved reporting, not detection.
- The facts interface is deliberately narrow (at most 8 typed facts). A model that sees whole pages may behave differently. That would be a separate configuration, not a change to this one.
- Model, strategy and framework were not varied in the paired trial. A second model, the hybrid strategy (scripted first, model after a pre-dispatch failure), Browser Use, Stagehand and Playwright Test Agents remain untested here.
- Candidate isolation is a macOS `sandbox-exec` profile in a separate process, not a container or separate user. On hosts without it, `trial.py` runs without the sandbox and says so in the trial record (`sandbox: false`).
- Reconciliation counts recorder effects since a mark. The products have no operation-ID query. Interleaved operations, partial effects and a failing reconciliation read are not exercised.
- The runner's `ambiguous`/`cancelled` handling keeps an undispatched operation pending. This is conservative, and only the target record shows that nothing happened.
- Telemetry was converted and checked offline per run. No exporter, collector or viewer ran.
- Pydantic AI was used as a bounded client with `output_type=str` and one shared validator, so its structured-output modes (tool, native or prompted output with retries) were not compared.

- The trials ran at `6114ee3` and `80b6be3`. The commit after them changes only failure labels, the banner opt-out and type annotations. The trials were not rerun on it, and its browser path was exercised only through the offline HTTP-driver tests.

## Reproduce

The commands are in `experiments/p03-agent/README.md`. Live runs need a local OpenAI-compatible server on loopback, the locked environments and a Playwright browser already on disk. CI runs only the offline tests.

## Cleanup

The model server, browsers, candidate workspaces, target processes and run directories were private to this run in a scratch directory outside the repository. They were removed after the evidence was curated. The server was stopped and the browser slot released before the type and documentation work. The shared model directory, the shared Playwright cache and other services were only read.

## Hand-off

Coordinator-owned: navigation, ADR, validation state, roadmap and traceability for this page. Inputs for #86:

1. Freeze `pydantic-ai-a` and `pydantic-ai-b` (configuration digests above) and the bridge key revision before generating withheld cases.
2. Decide whether the facts interface, the 400-token limit and the strict validator are part of the frozen configuration or a variable.
3. Verify the [9B artifact](#9b-artifact-review) against the frozen digests before each new trial.
4. Add an operation-ID query to the targets, so reconciliation no longer reads recorder counts.
5. Generate withheld cases with displayed evidence for every expected defect, a strong page ambiguity in both products and at least one relabel case, and review them independently.

## Rollback

Remove `experiments/p03-agent/`, `tests/test_p03_agent.py` and this page. The four prototypes are unchanged.
