# ADR 0023: Explicit missions and continuous product stewardship

## Metadata

Decision accepted by the maintainer for both modes and their shared control model.
Validation untested. Implementation not started. No supersession.
P02, D038/D041/D042/D047/D050/D068/D069/D070, BC06/11/12/16/18,
O038/REQ-0038, O081/REQ-0081 and O085/REQ-0085.
[Issue #10](https://github.com/passish/platform/issues/10) · [RFC 0002](../mission-orchestration.md) · [Decision index](index.md).

## Context and alternatives

A user may request a checkout check while a product policy is already investigating the
same release. Manual-only execution misses background work. An unconstrained agent loop
can keep spending or repeat an order. Separate schedulers would compete for capacity
and could apply different approval rules.

## Decision

Use one logical scheduler with coordinated replicas. Explicit requests and enabled
product policies create bounded missions through the same admission path. A policy
may keep listening after a mission ends. Each mission has a finite objective, revision,
scope, authority, budget, stop conditions and evidence requirements. AI may suggest
work and interpret observations. Deterministic application rules authorize, schedule,
account, enforce completion and reconcile effects. Begin with deterministic workers.

## Consequences

One policy boundary simplifies auditing but requires durable trigger deduplication,
fair admission and explicit recovery of uncertain effects. Product owners can suspend
future triggers and separately cancel active work. Keep framework imports in adapters
and retain the modular application until independent scaling warrants a split.

The implementation contract in RFC 0002 is proposed. No workflow engine, weights,
production target or paid control plane is approved here. Compare alternatives in
[the technology review](orchestration-comparison.md) before a separate selection ADR.
Test V002/V003/V007 independently. To withdraw continuous operation, disable policies,
reconcile open effects and release resources without deleting evidence. No runtime,
schema, dependency or deployment change accompanies this record.

[ADR 0024](0024-dependency-freedom.md) adds a dependency gate and sets the V002 trial order. It retains this operating model.
