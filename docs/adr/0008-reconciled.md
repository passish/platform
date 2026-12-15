# ADR 0008: Independent expectations and execution authorization

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC03, BC07, BC11, BC17. Validation: V001, V003, V007, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D016 | Human-controlled approvals | accepted | not_started |
| D017 | Independent business verification | accepted | not_started |
| D024 | Hybrid testing architecture | accepted | not_started |
| D025 | Independent expected outcomes | accepted | not_started |
| D026 | Separate repository reading and execution | accepted | not_started |
| D034 | Isolated execution infrastructure | accepted | not_started |

## Context and decision drivers

Observed behavior and implementation code can share the same bug. Repository reading also has a different trust boundary from running its build or test scripts.

## Decision and rationale

Use independent approved assertions and reviewed reference models. Combine black-, grey- and white-box approaches while keeping source optional. Agent tools are scoped, bounded and audited; expectation changes and external publication require authority. Execute approved repository commands only in isolated disposable infrastructure without control-plane credentials.

## Alternatives and supersession

Copying implementation calculations into expected results risks circular verification. Treating every failed browser action as a product defect produces false findings. Giving the persistent agent unrestricted host access is excluded.

## Consequences, trade-offs and open questions

Independent models require review and may support only part of a business domain. Synthetic tests and simulated providers cannot establish production or real-provider correctness. Preserve ambiguous results and original failures rather than hiding them with retries.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
