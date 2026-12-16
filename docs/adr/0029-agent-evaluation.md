# ADR 0029: Separate action proposals, business checks and evaluation

## Metadata

Proposed for [P03](../roadmap.md#p03-phase-3-agent-and-evaluation-foundation) in [#80](https://github.com/passish/platform/issues/80). Maintainer acceptance pending. Implementation is experimental. Validation remains in progress for V001, V004 and V005. This refines [D052](0013-reconciled.md) and supersedes no decision.

## Decision under evaluation

Use Python for the first integrated trial. Let the model propose one typed action at a time. The deterministic host owns the action budget, permission checks, stop decisions and recovery. A pre-write check can ask for clarification or request a bounded read when the intended item is unclear. After a write, compare visible facts against the public business rule. A wrong receipt total becomes observable only after checkout. Stop further mutations, record the discrepancy and preserve the original order in the evidence.

Keep the evaluator separate. It alone can compare the target ledger with withheld expectations. Score a model report, a rule finding and a committed target change independently. A missing report, an unavailable observation and a target rejection each need a separate outcome. A rule that recognizes a defect earns no credit for the model. A rejected request alone cannot demonstrate prevention of a committed change.

## Evidence and alternatives

- The [runner comparison](../p03-runner.md) found lower startup time and memory use with Rust on replay. The measurement excludes model inference and browser work. Python lets the trial reuse its existing adapters. Revisit the language choice if profiling identifies runner overhead in the integrated path.
- Keep the [scripted browser control](../p03-browser.md) as a reference. It makes relabel failures reproducible. Other browser frameworks received a document review only.
- In the [local calibration](../p03-agent.md), Pydantic AI and direct access produced the same actions, findings and verdicts in 24 matched pairs. Keep the provider interface replaceable. These observations establish no general quality or latency advantage.
- [Retrospective checks](../p03-hybrid.md) matched 11 of 12 visible defects across 48 model runs. The model reports matched none. Replay cannot prevent an action. In the [inline trial](../p03-inline.md), the stored baseline committed nine unintended changes across three ambiguous shop runs. The guarded version committed none in 18 matched runs. All five ambiguous cases stopped for clarification. All 13 other runs completed. Six planned runs never started because of memory pressure. The original booking fixture already rejected the ambiguous write, limiting that comparison to request prevention.
- Keep [independent scoring](../p03-scoring.md) as the reference. Reproducing its verdicts through another evaluation framework checks compatibility. It does not independently establish that the answer key is correct.
- Use only [allowlisted local telemetry](../p03-observability.md) for experiments. The in-memory tests exclude cross-process export and a collector. Defer Langfuse. No external monitoring service is required.
- The [35B preflight](../p03-model-comparison.md) produced no model runs. The [optional hosted pilot](../p03-codex.md) identified both visible defects in two individual cases and misreported booking completion. Neither supports a model ranking. Hosted access cannot satisfy the offline foundation requirement in [ADR 0024](0024-dependency-freedom.md).

## Consequences and exit

Domain rules require maintenance and can miss unfamiliar defects. Keep the public rules separate from hidden case expectations. Never infer safety from a completed journey or prevention from detection after commit. The [independent baseline](../p03-acceptance.md) froze candidate inputs and scoring rules before case review. The [holdout comparison](../p03-holdout.md) showed why separate evidence matters. The local guard prevented one incorrect booking journey. Both hosted arms matched the two seeded defects on every attempt but sometimes reported completed work as incomplete. The small sample and split sessions leave model selection open. Preserve unrun cases, compare matched observations and report unsupported claims, false blocks, repeatability, budget and unknown costs. Check the [9B artifact digests](../p03-agent.md#9b-artifact-review) and review operation-specific reconciliation before relying on live results.

[BC05](../contexts/bc05.md) owns action semantics, [BC06](../contexts/bc06.md) governs execution, [BC09](../contexts/bc09.md) owns independent evaluation and [BC13](../contexts/bc13.md) owns evidence and retention. See [O101](../requirements/o101-o116.md#o101), [O116](../requirements/o101-o116.md#o116) and the [validation program](../validation.md). Keep P04 learning gated on independent evidence. No product dependency or default runtime changes. To withdraw the proposal, retain the evidence and omit these experimental adapters from subsequent trials.
