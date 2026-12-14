# ADR 0012: Native Kubernetes first

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC11, BC12, BC16. Validation: V003, V007, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D044 | Kubernetes-compatible components | accepted | not_started |
| D045 | Kubernetes-first execution | accepted | not_started |
| D046 | Docker Compose as optional lightweight deployment | proposed | not_started |
| D048 | Helm-based installation | accepted | scaffolded |
| D059 | Evaluate Testkube before native execution | superseded | not_started |
| D064 | Kubernetes-first architecture | accepted | not_started |
| D068 | Native Kubernetes execution first | accepted | not_started |
| D071 | Local Kubernetes using kind | proposed | not_started |
| D072 | Evaluate Kueue, KEDA and Argo as needed | proposed | not_started |

## Context and decision drivers

The multi-product workload includes bounded browser/test jobs, persistent services and disposable applications. Mandatory commercial execution control planes conflict with independent open-source operation.

## Decision and rationale

Use native Kubernetes resources first, Helm installation and kind as the proposed integration reference. Compose is an optional lightweight path. Keep application semantics independent of Kubernetes and support non-Kubernetes test targets. Evaluate Kueue, KEDA and Argo only when admission, scaling or pipeline needs demonstrate value.

## Alternatives and supersession

D059 proposed evaluating Testkube before building native execution; D068 supersedes it. The commercial control plane is excluded from mandatory architecture. A custom operator is deferred until standard-resource lifecycle management proves insufficient. DBOS and Argo must not both be added without distinct justified responsibilities.

## Consequences, trade-offs and open questions

Kubernetes adds operational cost, especially stateful storage, safe builds and networking. Namespaces alone are not strong hostile-workload isolation. Jobs can start more than once. Local Helm lint/render evidence does not establish cluster behavior.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
