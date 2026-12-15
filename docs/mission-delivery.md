# Milestone 2 delivery and evidence

[Roadmap](roadmap.md) · [Issue #10](https://github.com/passish/platform/issues/10) · [RFC 0002](mission-orchestration.md) · [ADR 0026](adr/0026-orchestration-runtime.md) · [Register](registry.json)

## First observable result

An operator previews a checkout regression on a registered synthetic shop release. After approval the operator sees the mission, tasks, attempts and budget. A worker stops after the order commits. Recovery looks up the original order, records one business completion and shows the interruption on the timeline. An enabled policy checks booking availability while the shop is busy. The booking operator can see only authorized work. The evaluator counts actual orders and bookings independently of workflow status. The opt-in [local runtime](local-runtime.md) ([#70](https://github.com/passish/platform/issues/70)) runs this path on one machine for #50 to verify independently.

## Delivery sequence

| Issue | Scope | Depends on | Acceptance evidence |
|---|---|---|---|
| [#41](https://github.com/passish/platform/issues/41) | Review contracts and record the runtime choice | Registration and V002 findings | Decision, invariants and limits |
| [#42](https://github.com/passish/platform/issues/42) | Mission domain | #41 | Legal transitions and rejected stale, cyclic and unauthorized work |
| [#43](https://github.com/passish/platform/issues/43) | Persistence | #42 | Concurrent writes, atomic history and outbox, restart and rollback |
| [#44](https://github.com/passish/platform/issues/44) | Admission and resource limits | #43 | Atomic reservations, revocation, lease fencing and fairness |
| [#45](https://github.com/passish/platform/issues/45) | Official workflow adapter | #44 | Dispatch, replay and restart with the same operation identity |
| [#46](https://github.com/passish/platform/issues/46) | Reconciliation | #45 | Interrupted commits, cancellation, late callbacks and unresolved effects |
| [#47](https://github.com/passish/platform/issues/47) | REST and MCP | #46 | Identical scoped outcomes, revisions and reasons |
| [#48](https://github.com/passish/platform/issues/48) | Unified UI | #47 | Keyboard flow, timeline, scope erasure and controls against real APIs |
| [#49](https://github.com/passish/platform/issues/49) | [Native Jobs](adr/0027-native-jobs.md) and environments | #44, #45 | Separate execution and provisioning results with resource inventories |
| [#73](https://github.com/passish/platform/issues/73) | [External submission recovery](contexts/bc12.md#submission-paths-73) | #46, #49 | A paused or delayed Job is never settled by a missing intent alone |
| [#50](https://github.com/passish/platform/issues/50) | Independent acceptance | #46–#49, #73 | Two products, both origins, native and cluster verdicts; [results](mission-acceptance.md) |
| [#51](https://github.com/passish/platform/issues/51) | Production qualification | #41, outside the first delivery | Artifact rights, export, recovery and operational limits |

GitHub tracks current status. Keep production qualification independent of the development sequence. Record failed controls and inconclusive runs alongside passing cases. A product issue can close only for its own acceptance scope.

## What the experiments established

| Source | Observed | Design consequence |
|---|---|---|
| [Initial upstream runs](dapr-v002.md) | Reusing an engine ID allowed repeat completion. Termination left unsettled work. | Deduplicate business completion and reconcile outside the stopped worker. |
| [Settlement](dapr-settlement.md) and [takeover](dapr-takeover.md) | The corrected settlement suite passed 26 cases. Two takeover runs passed 11 each. A non-fencing target can commit late. | Block unresolved work. Record submissions separately from effects and account for stale generations. |
| [Build](dapr-build.md), [Linux](dapr-linux.md) and [candidate](dapr-candidate.md) | The retired patch passed 28 settlement and 13 takeover cases. The original packet filter missed the positive control. | Preserve those results separately. Never infer upstream parity or absence of telemetry from them. |
| [Operations](dapr-operations.md) | On one node, both issued chains changed after restart. A coordinated restore recovered a timer. PostgreSQL alone stranded it. An approval call blocked during quorum loss. | Coordinate backups, treat timeouts as unknown and test signed histories separately. Repeat revised cleanup live before relying on it. |
| [Artifact review](dapr-licenses.md) | The official 1.19.3 inventory raised a license question for pii-scrubber. Notices and supply-chain evidence remain under review. | Use upstream artifacts for isolated work. Resolve redistribution before shipping. |

The product implementation must establish its own evidence. Live agent evaluation, production targets and conventional load benchmarks are outside this first acceptance. V002 covers orchestration, V003 cluster execution and V007 provisioning. None inherits a passing result from another.
