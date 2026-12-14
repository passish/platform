# ADR 0013: Evaluate the tester independently

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC05, BC09. Validation: V001, V004, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D052 | Agent evaluation as foundational subsystem | accepted | not_started |
| D060 | Evaluate Pydantic Evals | proposed | not_started |
| D061 | Benchmark existing browser agents | proposed | not_started |

## Context and decision drivers

A testing agent can miss defects, invent findings or improve a headline score while regressing on another category. A benchmark must detect these failures independently.

## Decision and rationale

Make evaluation foundational alongside the first agent. Own unrelated synthetic reference applications, held-out known defects, negative cases and scoring policy. Evaluate Pydantic Evals and alternatives rather than build generic execution blindly. Benchmark existing browser agents against deterministic and hybrid baselines.

## Alternatives and supersession

Self-judged success cannot establish accuracy. A second agent may challenge a finding but still requires independent evidence. Existing Playwright agents, Browser Use and Stagehand are comparison candidates rather than assumed inferior approaches.

## Consequences, trade-offs and open questions

Corpus and scorer maintenance costs remain. Record models/prompts/tools/seeds and comparable conditions, false positives, missed defects, reproduction, intervention and cost. A tiny mechanics fixture cannot establish statistical validity or broad intelligence improvement.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
