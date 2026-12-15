# RFC 0002 — Mission orchestration and recovery

[Issue #10](https://github.com/passish/platform/issues/10) · [Milestone 2](https://github.com/passish/platform/milestone/3) · [ADR 0023](adr/0023-mission-policy.md) · [Technology review](adr/orchestration-comparison.md) · [Traceability](traceability.md)

The operating model is accepted. [ADR 0024](adr/0024-dependency-freedom.md) prioritizes an isolated Dapr Workflow trial. The trial is separate from application adoption. The following invariants govern the first delivery under [ADR 0026](adr/0026-orchestration-runtime.md). Concrete adapter schemas require review before integration.
The [V002 prototype](dapr-v002.md) exposed duplicate completion and unsettled termination. P02 application delivery, V003 and V007 remain unverified. The first demonstration uses
the registered synthetic shop and booking products with deterministic workers.

## Two ways to request the same bounded work

A user requests a checkout regression on a specific shop release. A standing policy
also detects that release. If both require the same scope, authority, inputs, objective
and evidence, show the existing mission and let the requester follow it. An explicit
fresh run gets a new identity and reservation. A different principal cannot learn about
a mission outside their scope. The booking product continues to receive capacity.

| Origin | Required inputs | Admission |
|---|---|---|
| Explicit UI, REST or MCP request | Principal, organization, product, target revision, objective, execution profile, limits and request key | Repeating the same key and payload returns the same mission. Changed payload conflicts. Show a preview before submission. |
| Enabled product policy | Delegated scope, owner, policy revision, objectives, allowed triggers and actions, schedule or event source, cooldown, concurrency cap, spend window, expiry and approval rules | Deduplicate by scoped trigger occurrence and policy revision. Coalesce matching pending work. Record reasons for deferral or suppression. |

Default continuous operation to off. Allow observe-only proposals, approval-required work
and preauthorized bounded execution. Use release events, scheduled intervals, stale
evidence or knowledge gaps as inputs. Persist the next evaluation time. After downtime
coalesce missed intervals into one current assessment unless an approved policy requires
backfill. Ignore self-generated trigger loops. Recheck current permissions and policy
before dispatch and each new external action. A revision cannot silently expand a grant.
Suspend stops new admissions. Revocation blocks further affected actions and starts
reconciliation. Emergency stop fences new dispatch across the selected scope.

## Responsibilities and state

| Owner | Contract and invariant |
|---|---|
| [BC06](contexts/bc06.md) | Rich Mission aggregate owns objectives, legal transitions, immutable plan revisions, dependencies and completion. Application services coordinate scheduling and transactions. |
| [BC16](contexts/bc16.md) | Reserve against organization, product and mission limits atomically. Track estimates, reservations and actual consumption separately. |
| [BC11](contexts/bc11.md) | Acquire a scoped environment lease, seed and verify readiness, record a fingerprint and reset or destroy on exit. |
| [BC12](contexts/bc12.md) | Match capabilities and scope, create a work assignment, dispatch an execution, track attempts, heartbeats, interruption and cancellation. |
| [BC18](contexts/bc18.md) | Bind approval to actor, scope, plan revision, permitted actions and expiry. Reject stale approvals. |

Use the [architecture boundaries](architecture-detail.md#central-orchestration-and-recovery).
Persist domain transitions, expected revision, audit event and an outbox entry together.
Deduplicate incoming events by scoped source and ID in the consumer transaction. Workers
claim eligible assignments atomically. Advance a lease generation on reassignment and reject
stale completions. A late observation may inform reconciliation without advancing state.
Keep business state in Passish and engine checkpoints in the selected runtime. Reconcile
missing dispatch acknowledgements by durable assignment identity.

A mission has one active plan revision. Its tasks form an acyclic graph with sequential,
parallel and conditional edges. Each ready task can create a logical execution with
multiple physical attempts. Keep checkpoints and immutable evidence per attempt.
Replanning records the reason, parent revision and reusable verified outputs. Bound
depth, attempts, elapsed time and total work across revisions. Reject cycles and stale
updates. Wait for in-flight effects to settle before replacing a conflicting task.

## Lifecycle and outcomes

| Current state | Allowed next steps and conditions |
|---|---|
| Created | Enter planning after scope and objective validation. |
| Planning | Await approval or queue an admissible plan. Block unresolved requirements. |
| Awaiting approval | Queue on valid approval. Replan on revision change or stop on denial. |
| Queued | Run when dependencies, resources, lease, readiness and worker capabilities match. |
| Running | Pause at a safe checkpoint, block on missing input, recover on interruption or evaluate when required work settles. |
| Paused or blocked | Resume through admission after resolving the recorded reason. Replan if the scope changed. |
| Recovering | Reconcile before requeue. Block uncertainty or fail on exhausted recovery limits. |
| Evaluating | Complete with required evidence, replan within limits or fail with a recorded reason. |
| Cancelling | Fence dispatch, signal workers, reconcile effects, preserve evidence and settle resources before cancellation completes. |
| Completed, failed or cancelled | Terminal. A repeat creates a linked mission. |

All active states accept cancellation. Denial uses cancellation with a reason.
A cancellation racing completion uses the current revision and returns the committed
outcome. Keep cleanup independently observable. Unresolved cleanup retains an orphan
record, responsible owner and retry deadline. Never report a resource released without
confirmation. Stop new spending on exhaustion while preserving bounded cleanup capacity.

Report mission completion, execution status, business assertions, finding confidence,
evidence completeness and cleanup separately. A mission that proves checkout broken
can complete successfully. A worker exit alone cannot establish that conclusion.

## Scheduling and budgets

Filter by permission, approved target, dependencies, capability, lease and available
budget first. Start with priority classes and weighted fair service across eligible
products, aging within classes and protected exploration capacity. Log the deciding
inputs and queue delay. Assess criticality, change, instability, usage, freshness,
knowledge gaps, uncertainty, information gain and cost against observed workloads
before assigning weights. Test sustained shop demand alongside booking exploration.
Cluster admission and application priority remain separate.

Reserve CPU, memory, worker and browser slots, elapsed time, token and spend limits,
storage, external calls and retry allowances as applicable. Reject concurrent overspend.
Reserve once per logical allocation, renew with expiry, reconcile actuals by unique
usage event and release the unused balance once. Reconcile partial acquisition before
retry. Do not retain scarce leases through a long approval wait. A dry run estimates
cost and explains blocked prerequisites without allocating or contacting a target.

## Recovery example

1. Before submitting a synthetic order, persist intent, scoped target, stable operation
   key, expected observation and an approved reconciliation method.
2. The shop commits but the worker exits before acknowledgement. Mark the effect
   unknown. A replacement obtains a new authorized session and looks up the operation.
3. If present, attach the result and continue without submitting again. If absence is
   authoritative and replay permitted, retry within the original operation budget.
   If lookup is inconclusive, block for review. A timeout alone cannot prove absence.
4. Deduplicate completion and evidence by stable identity. Record cancellation arriving
   after commit without claiming the external action was undone.

The workflow runtime resumes checkpoints. Kubernetes replaces compute. The application
owns business retries. Disable overlapping retry paths for mutating steps. On cancellation,
reconcile without issuing a new mutation. Store evidence references and fingerprints
rather than secrets or large artifacts in workflow histories.

## Delivery and review

Expose preview, create, inspect, pause, resume, cancel, approve and reconcile using
the same scoped application use cases through REST and MCP. Carry expected revision,
request identity and structured reasons. Show policy status, queue, live plan graph
with a keyboard-accessible list, timeline, worker and environment health, approvals,
budget, evidence and recovery decisions in the unified UI. Preserve focus and announce
state changes. Clear scoped state on principal or product change. Distinguish pausing
a policy from cancelling a mission.

First run explicit regression and a policy-triggered check on the two synthetic products.
Then support discovery, learning, exploration, verification, reproduction, differential
comparison, investigation, monitoring, agent evaluation and knowledge maintenance
through the same lifecycle. AI proposes bounded changes for deterministic review.
No live model or production target is needed for the first slice.

Use the [delivery sequence](mission-delivery.md) and [comparison protocol](adr/orchestration-comparison.md). Preserve separate evidence for native and cluster
runs. Link final histories, duplicate counts, resource outcomes and cleanup to #10.

## Contract review for the first implementation

- **Authority and identity.** Resolve the principal and organization before lookup. Match the request key within authorized organization, product, caller and command. Compare a canonical payload fingerprint. Return the prior result for identical input and conflict on changed input. A fresh request uses a new key. Policy occurrences include policy ID, revision and occurrence. Cross-origin coalescing requires equivalent authority and scope. Preserve both origins and check visibility on every read.
- **Transitions.** Start at Created, revision 1. Every accepted change advances the mission revision once. Check expected revision before changing state. Reject illegal and stale commands without events. A recognized replay returns the prior outcome without advancing revision. Plan revision is independent of mission revision. Reject cycles and stale approvals. A denial enters Cancelling. Cancelling accepts repeated cancellation without another dispatch. A terminal mission cannot reopen.
- **Admission and leases.** BC16 reserves against all applicable limits before BC12 dispatch. BC11 owns environment identity and readiness. BC12 owns assignment generation and expiry. Recheck authority, reservation, target fingerprint and generation at dispatch. A heartbeat cannot revive an expired lease. New ownership fences old writers. A target that cannot fence requires reconciliation before takeover can submit.
- **Recovery.** Keep one operation key across attempts and reassignments. Persist intent before mutation. A missing acknowledgement enters Recovering. Record late observations without accepting a stale completion. Require authoritative absence and valid authorization before a bounded retry. Otherwise block. A stop request forbids another submission. Distinguish cancellation from an engine termination.
- **Accounting.** Record actual usage once per scoped usage event, return unused capacity once and reserve cleanup separately. Block new work on exhaustion. Publish one terminal result per scoped mission. Unknown effects prevent completion. Failed cleanup remains visible with an owner and deadline even after business settlement.

The domain uses supplied time and identities. Leave storage, clocks, scheduling weights, lease durations, network calls and engine integration outside the aggregate. Test equal IDs in different products and organizations, both orders of the cancellation race and replay after a committed result.
