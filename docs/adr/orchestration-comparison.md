# Durable execution technology review

Research snapshot dated 2026-12-15 for [RFC 0002](../mission-orchestration.md),
[ADR 0023](0023-mission-policy.md) and [#10](https://github.com/passish/platform/issues/10).
These are documentation findings and proposed experiments. The [Dapr trial](../dapr-v002.md) adds scoped runtime evidence. The subsequent [ADR 0026](0026-orchestration-runtime.md) selects upstream Dapr for the development adapter only. See [validation states](../validation.md).

## V002 shortlist

[ADR 0024](0024-dependency-freedom.md) replaces the original Temporal-first recommendation.
Evaluate **Dapr Workflow first**. Temporal, Hatchet and DBOS are untested alternatives.
Restate is excluded. No production runtime is approved.

| Candidate | Why investigate | Decisive evidence |
|---|---|---|
| Dapr Workflow | CNCF governance, Apache-2.0 runtime and Python SDK source, sidecar execution | Run Python workflows on a disconnected self-hosted stack. Inventory sidecar, state store, placement, scheduler and package dependencies. Demonstrate scoped recovery after worker loss. |
| Hatchet | [v0.123.4 root license](https://github.com/hatchet-dev/hatchet/blob/v0.123.4/LICENSE) is MIT | Identify exact community-only components and verify offline administration, retries and recovery before qualifying the deployed stack. |

For Dapr, run a healthy control on the shop and booking targets. Use a separate
target database or durable ledger keyed by scope and operation identity. Stop the
worker abruptly after the target commits and before it acknowledges. Restart a
fresh worker against retained workflow state. Record target writes and submissions
independently, since target deduplication could mask a blind retry. Compare scoped
histories, distinct completion counts and cancellation effects. Exercise an
unobservable result that must block. Separate worker-only loss from a sidecar or
state-store failure. Record which failures were actually exercised.

### Earlier candidates and their trade-offs

Passish owns admission, product policy, budgets and proof of external effects for every candidate.

| Decision factor | Temporal | DBOS Python | Restate |
|---|---|---|---|
| Reviewed releases and terms | [Server v1.32.3](https://github.com/temporalio/temporal/blob/v1.32.3/LICENSE) and [Python 1.38.0](https://github.com/temporalio/sdk-python/blob/1.38.0/LICENSE), MIT | [3.7.0](https://github.com/dbos-inc/dbos-transact-py/blob/3.7.0/LICENSE), MIT | [Server v1.8.1](https://github.com/restatedev/restate/blob/v1.8.1/LICENSE), Business Source License 1.1 with Apache 2.0 change four years after release |
| How work resumes | A service retains workflow history. Workers replay deterministic workflow code and execute activities. | The Python library stores workflow state in a system database. Recovery requeues pending work for matching application versions. | Durable handlers journal completed steps for replay. Keyed objects are a possible fit for per-mission coordination. |
| Self-hosting trade-off | Operate another service and its storage, visibility and upgrade lifecycle. Small installations can combine services in one server process. | Reuse PostgreSQL infrastructure with separate ownership. Take responsibility for executor identity and recovery when an executor disappears. | Operate a stateful Restate server alongside Passish and its database. The reviewed license restricts some service uses. |
| Highest-value test | Roll workers forward during an approval wait, then lose the worker after a target commit. Check replay compatibility and operational cost. | Remove an executor permanently while another replica is healthy. Prove bounded recovery without Conductor, paid extensions or manual database repair. | Retain as a technical reference. Revisit only when the exact server release meets the community distribution policy. |

The Restate screen is a distribution preference. It makes no claim that ordinary
self-hosting is forbidden. Verify the licenses of actual distributable artifacts and
transitive dependencies again before adoption. Recheck stable releases and pin exact
test builds. Python 3.15.3, PostgreSQL 19, cluster and architecture compatibility are unverified.

### What changes the decision

- **Temporal** remains a fallback for distributed recovery. Keep external
  I/O in Activities. Test workflow patching, long-running histories, cancellation
  and version coexistence. Include installation, schema upgrades and recovery of
  visibility data in operator effort. See [small deployment](https://docs.temporal.io/self-hosted-guide/small-deployment),
  [Python versioning](https://docs.temporal.io/develop/python/workflows/versioning)
  and [activity errors](https://docs.temporal.io/develop/python/best-practices/error-handling).
- **DBOS** merits reconsideration if it passes the same correctness and upgrade gates with a simpler
  supported community deployment. Test stable executor restart separately from permanent
  loss. Demonstrate how a surviving executor identifies abandoned work and avoids
  racing a slow owner. Count custom coordination, database pressure and support
  burden. See [architecture](https://docs.dbos.dev/architecture) and
  [recovery without Conductor](https://docs.dbos.dev/production/workflow-recovery).
- **Restate** is excluded by the current OSI gate. Its [durable execution pattern](https://docs.restate.dev/ai/patterns/multi-agent)
  illustrates why recording decisions matters when agents are introduced.
- **A custom database engine** would make Passish responsible for timers, durable
  waits, version transitions, replay and repair. Keep transactional domain claims
  and outbox delivery, and defer building a general workflow runtime.

## Reproducible comparison

Before running, record reviewer, exact release and image identifiers, policy and
dataset revisions, execution limits, deadlines, retry caps and repetition count.
Use identical synthetic shop and booking workloads and equivalent resource ceilings.
Run the same explicit and scheduled objectives without model credentials. Reset
between trials. Include healthy controls and retain failed runs. Verify independently
against target records, not just engine status.

| Fault or workload | Required observation |
|---|---|
| Stop before intent and again after intent but before submit | No unrecorded write. Verify target state before authorizing a retry. |
| Lose acknowledgement after commit and interrupt evidence upload | One target effect and one completion. Resume evidence capture without repeating submit. |
| Make outcome unknowable in a fresh session | Block for reconciliation with a visible reason. Never infer absence from timeout. |
| Duplicate dispatch, delayed callback, lease expiry and permanent replica loss | Only the current assignment advances state. Observe takeover, stale rejection and retained evidence. |
| Approval wait across version change, policy revocation and cancellation | No stale approval or forbidden new action. Account for work already committed. |
| Concurrent budget claims and sustained cross-product load | No overspend or product starvation within predeclared test bounds. Explain each admission or deferral. |
| Runtime or database restart and rolling upgrade | Preserve timers, checkpoints, revisions and scoped history. Demonstrate rollback or documented drain. |

Record raw traces, accepted effects, duplicate completions, unresolved outcomes,
time to recovery, per-product queue wait, CPU, peak memory, storage growth, database
writes, install and upgrade steps and operator interventions. Distinguish idle from
active cost. Any duplicate mutation, scope breach, silent loss, budget overrun or
undisclosed cleanup failure blocks selection. If no candidate passes, revise
the design. Record inconclusive outcomes explicitly. No weighted score can override
a failed invariant.

## V003 and V007

[ADR 0027](0027-native-jobs.md) selects native Jobs by default and defines when to revisit shared admission. Keep the Kueue trial as comparison evidence.

Start with [native Jobs](https://kubernetes.io/docs/concepts/workloads/controllers/job/)
under D068. Compare the same workloads with [Kueue](https://kueue.sigs.k8s.io/docs/overview/)
([v0.21.1](https://github.com/kubernetes-sigs/kueue/releases/tag/v0.21.1) reviewed)
only for cluster admission, shared capacity and quota contention. Keep product priorities
in BC06. Exercise duplicate starts, pending cancellation, exhausted quota, worker loss,
stale leases, isolation, expiry and orphan cleanup on a disposable cluster. Add Kueue
only if measurements justify the additional controller. A successful Helm installation
does not satisfy this experiment.

For V007 compare a resettable existing synthetic target, an immutable release artifact
and an isolated source build. Record artifact digest, source, profile, configuration,
dataset, migration and simulation revisions. Compare time to readiness and repeatability.
Inject failed build, readiness timeout, migration failure, reset failure and cancellation.
Verify cleanup on every exit and preserve an actionable orphan if cleanup fails.
Do not claim historical reproduction when inputs are missing. See the [environment contract](../architecture-detail.md#environment-and-execution-contract).

## Decision output

Publish a reviewed result per experiment with immutable evidence links, known gaps
and a pursue, revise, defer or reject recommendation. A subsequent selection ADR
must cover compatibility, operator runbook, rollback, migration of in-flight missions
and licensing before backend or frontend adoption.
