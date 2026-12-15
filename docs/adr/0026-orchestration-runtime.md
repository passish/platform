# ADR 0026: Use upstream Dapr Workflow for the development adapter

## Metadata

Accepted for the P02 development slice in [#41](https://github.com/passish/platform/issues/41) under [#10](https://github.com/passish/platform/issues/10). Related decisions D038, D047, D050, D063 and D069. Validation of V002 remains in progress. Implementation of the product adapter is in progress in [#45](https://github.com/passish/platform/issues/45). [#46](https://github.com/passish/platform/issues/46) adds reconciliation that is independent of the engine.

## Decision and rationale

Use the official Dapr Workflow release for the optional, isolated development adapter in BC12. BC06 owns mission state and policy. Keep a deterministic in-process test adapter for the same port. Domain tests, ordinary builds and registration must continue to work without Dapr. No custom binaries. [ADR 0024](0024-dependency-freedom.md) still governs mandatory dependencies and redistribution.

The [upstream trial](../dapr-v002.md) demonstrated durable replay and exposed two business risks. A completed instance ID can be reused. Terminating a workflow can leave the target outcome unresolved. The [follow-up evidence](../mission-delivery.md) supports a separate completion record and an independent reconciler. This design adds operational state, failure handling and a scheduler backup requirement. It keeps runtime-specific behavior out of mission rules.

The [comparison](orchestration-comparison.md) retains Temporal, Hatchet and DBOS as untested alternatives. Restate remains excluded under the reviewed terms. A hand-built durable scheduler would make us responsible for replay, timers and worker coordination before proving the first flow. Reopen comparison only if an essential capability or dependency condition fails.

## Port and recovery

Dispatch a scoped assignment with a stable logical operation key, attempt ID, generation and deadline. Return a dispatch receipt or unknown outcome. Observe durable status and request cancellation by recorded identity. Translate callbacks to versioned application events. Keep SDK handles, engine IDs and serialized workflow history inside the adapter and its mapping store. No engine callback can authorize a write or release a reservation by itself.

On rollback, stop new admission, drain or fence assignments and retain their original adapter mapping. Reconcile outstanding effects against independent records. Preserve history, checkpoints and unresolved work. Only new missions may switch adapters until a reviewed migration proves replay and effect parity. Never replay a mutation merely because the destination has no checkpoint.

## Acceptance boundary

[The product flow](../mission-orchestration.md) requires independent two-product acceptance in [#50](https://github.com/passish/platform/issues/50). Before a default dependency or distribution, [#51](https://github.com/passish/platform/issues/51) must establish rights for the exact official artifacts, provenance, notices, operational recovery, export and cost. Record a separate adoption decision. No production authorization follows from this ADR.
