# ADR 0027: Run workloads as native Kubernetes Jobs by default

## Metadata

Accepted on 2026-12-15 for P02. This refines [D068](0012-reconciled.md) and preserves its supersession of D059. It covers [O092 / REQ-0092](../requirements/o091-o100.md#o092) in [#10](https://github.com/passish/platform/issues/10). Validation is in progress. Implementation is tracked under [#49](https://github.com/passish/platform/issues/49). Production rollout remains outside this decision.

## Decision

Use [Kubernetes Jobs](https://kubernetes.io/docs/concepts/workloads/controllers/job/) for cluster execution. A default installation needs no Kueue controller, queue definitions, admission webhooks or custom Passish operator. Keep the existing Kueue comparison bounded to cluster admission. Its outcome does not gate the native path.

[Mission scheduling](../contexts/bc06.md) decides which work may run next. [Resource management](../contexts/bc16.md) enforces budgets, fairness and reservations. [Environment management](../contexts/bc11.md) owns readiness, leases and cleanup. [Execution management](../contexts/bc12.md) dispatches scoped attempts and records observations. [Workflow replay](0026-orchestration-runtime.md) remains a separate concern.

## Evidence and trade-offs

All eight native scenarios passed in disposable trial 7 under #49. They covered successful execution, duplicate starts, cancellation while quota blocked a Pod, Pod loss, deadline expiry, removal after completion, namespace and run isolation, and observation from a fresh adapter. The quota scenario established that pending work could be cancelled. It did not measure how fairly several teams share a busy cluster. The run later reached its disk growth limit during provisioning. Teardown succeeded, and the partial V007 run remains separate.

The initial Kueue setup requested v1beta1 resources where the staged v0.21.1 manifest served v1beta2. Record that setup failure and the corrected comparison separately. It supplies no evidence about Kueue admission quality. Keep V003 execution, V007 provisioning and [#50 integrated acceptance](https://github.com/passish/platform/issues/50) independent.

Native Jobs reduce installation and upgrade work. Passish still has to observe pending work, enforce deadlines, reconcile uncertain effects and report orphaned resources. A completed Job alone cannot establish that an external action occurred once. Preserve the operation key and reconcile against independent target records before retrying.

## When to reconsider

Track time waiting for Passish admission separately from time between Job creation and Pod start. Record quota refusals, idle capacity in other queues, pending cancellations and missed deadlines by product. Separate image and readiness failures from admission delays.

Reopen the [comparison](orchestration-comparison.md#v003-and-v007) if repeated quota delays coexist with unused capacity elsewhere, independent submitters need a common allocation policy, or critical work demonstrably misses its service objective under contention. First compare native quotas and concurrency limits with [Kueue quota sharing](https://kueue.sigs.k8s.io/docs/concepts/cluster_queue/) on the same workloads. Evaluate another scheduler only for a documented gap that neither option meets. Require measurable improvement, acceptable operating cost and [dependency freedom](0024-dependency-freedom.md) before adoption.

## Rollback

Pause new dispatch, inventory Jobs and leases by scope and immutable identity, and drain or fence active attempts. Reconcile outstanding effects and release confirmed holds before changing execution adapters. Preserve unresolved work for operators. A future admission controller must be removable without losing mission history or duplicating submissions.
