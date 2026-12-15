# ADR 0024: Dependency freedom and Dapr Workflow evaluation

## Metadata

Decision accepted by the maintainer in [issue #10](https://github.com/passish/platform/issues/10#issuecomment-7729340736).
Applies project-wide from the 0.26 design baseline. P02 application covers D038,
D047, D050, D069, D070, BC06 and BC12, including O081/REQ-0081 and O084/REQ-0084.
Validation of V002 is [in progress](../dapr-v002.md). Implementation covers guidance and review gates only.
No runtime adoption. [Decision index](index.md) · [RFC 0002](../mission-orchestration.md).

This supersedes the candidate ordering in the [earlier comparison](https://github.com/passish/platform/blob/37a1d8a89266eb598d5a08f382e6ec3759b57144/docs/adr/orchestration-comparison.md).
[ADR 0023](0023-mission-policy.md) still governs mission policy. No D identifier is replaced.

## Context and decision

A team must be able to keep running, modifying and distributing Passish after a
vendor withdraws service or changes terms. A freely downloadable client alone
cannot establish that property. Apply the following to every foundational component,
including required build tools, runtime services, SDKs, state stores, controllers,
images, plugins and essential operational tooling.

1. Check the exact release against the [OSI approved license list](https://opensource.org/licenses).
   Require commercial use, modification, redistribution and independent forks.
   Record obligations, compatibility with the intended distribution and notices.
   Source availability, a free tier or future conversion alone is insufficient.
2. All essential functions must work using community components, self-hosted and
   disconnected after staging. No required payment, account, activation, vendor
   control plane, cloud service or external telemetry. Include administration,
   recovery, export and upgrades. Optional hosting and paid support are acceptable.
3. Prefer independent foundation governance, transparent decisions, multiple
   independent maintainers and permissively licensed SDKs. Document trade-offs
   separately from mandatory criteria. Foundation membership alone proves none
   of the operational requirements.

Reject a mandatory dependency that fails a hard condition. Missing evidence blocks
adoption. A bounded experiment may investigate uncertainty without adding the
candidate to default builds or deployments. Reassess on upgrades, license changes,
new dependencies and changed operating requirements. Review existing components
as they are touched and before distribution. This decision certifies no existing stack.

## Review record and evidence

For each candidate, record the owner, required capabilities and viable replacement.
List every essential artifact, upstream project, exact version, digest, license text,
notices, transitive and operational dependencies, optional modules, governance and
documented gaps. Link the bill of materials, repeatable test commands and results.
Record pass, fail or unknown per requirement. Separate inspected source terms from
the contents of built images and from observed behavior.

Stage dependencies first. On an isolated local network with external access denied,
start fresh instances from staged artifacts with no vendor credentials. Record the
network boundary and any observed external call attempts. Exercise primary behavior,
restart, recovery, administration, export and an offline upgrade or rollback. Capture
only sanitized evidence. Successful execution with egress blocked shows the exercised
paths tolerated disconnection. It cannot alone establish absence of telemetry attempts.
Keep unobserved paths open and confirm teardown.

## V002 decision and alternatives

Evaluate Dapr Workflow first. Dapr is a [graduated CNCF project](https://www.cncf.io/projects/dapr/).
The reviewed [runtime v1.19.3](https://github.com/dapr/dapr/blob/v1.19.3/LICENSE)
and [Python SDK v1.19.1](https://github.com/dapr/python-sdk/blob/v1.19.1/LICENSE)
repositories use Apache-2.0. These are source references, not a tested version
combination or clearance of any package, image or state store. The first experiment used Python SDK 1.19.0. A separate [1.19.1 probe](../dapr-v002.md#cleanup-regression-and-sdk-comparison) reproduced both business findings. The [image review](../dapr-v002.md#independent-dependency-review) leaves an unresolved dependency in the stock runtime.

The [workflow engine runs in the sidecar](https://docs.dapr.io/developing-applications/building-blocks/workflow/workflow-architecture/).
Keep Dapr behind an adapter. Test the cost of operating sidecars, placement,
scheduling and durable actor state as applicable to the exact topology. Do not
adopt unrelated building blocks by implication. A replayed activity must still
reconcile uncertain business effects against independent records.

Retain Temporal, Hatchet and DBOS as untested alternatives. Exclude the reviewed
Restate server under the OSI gate. See the [experiment plan](orchestration-comparison.md).
No runtime selection follows from this order. A later selection ADR must address
remaining gaps, operational cost, data export, migration and rollback of in-flight missions.
If the trial fails, remove its isolated resources and evaluate the next eligible
candidate without changing production state or weakening the gate.

[Build isolation evidence](../dapr-build.md) shows a local patch can omit the unresolved module. This does not clear the stock image, authorize a fork or approve redistribution.

## Artifact choice for V002 (2026-12-15)

Use official upstream Dapr releases for further [V002 work](https://github.com/passish/platform/issues/10).
Record the exact version and digest for each trial. Passish will neither maintain a
fork nor build or ship a customized runtime. The [patched Linux trials](../dapr-candidate.md)
remain historical evidence. Their results apply only to the tested artifacts.
Use the [upstream Kubernetes results](../dapr-operations.md) for operational planning.

The [license question for pii-scrubber](https://github.com/aavaz-ai/pii-scrubber/issues/4)
remains open for the revision identified in the stock 1.19.3 image. Continue bounded
evaluation with upstream artifacts. Verify the rights for the intended distribution
before making Dapr mandatory or redistributing it. No change to the project-wide
dependency requirements follows from this artifact choice.

[ADR 0026](0026-orchestration-runtime.md) applies these limits to the optional development adapter.
