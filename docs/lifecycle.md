# Product and engineering lifecycle

Apply these gates proportionately. For a trivial correction, record a reasoned N/A for design, migration or evaluation work that is unaffected. Never use N/A to omit required checks, privacy, authorship or authorization. Use the existing Project and actionable issues; avoid duplicate tracking and do not infer remote settings from files.

## Start and triage

Read contribution and architecture guidance. Inspect branch, worktree and existing changes; fetch the authorized baseline and create a feature branch. Search existing issues/PRs before creating work. Establish the affected O, REQ, BC, D and V identifiers, acceptance criteria, dependencies and owner. Synchronize authorized Project status, priority, phase, milestone and roadmap links; record unavailable fields explicitly. Identify expected user behavior and independent evidence before implementation.

## Design and scope changes

Use an RFC for substantial cross-context proposals, contracts, persistence or authorization changes. Do not invent an RFC link where only a template exists. Record a material accepted architecture, dependency, infrastructure, licensing or governance choice in an ADR. Preserve unique stable IDs, decision index and original reasoning. Include context, options, rationale, trade-offs, consequences, open questions, validation evidence and independent implementation status. A replacement ADR links to the old record and explains supersession; do not silently rewrite history. Acceptance requires maintainer authority and does not establish experimental success.

When scope changes, update the linked issue, acceptance, dependencies and Project fields. Update requirements, opportunities, context specifications, ADR/RFC, validations and reciprocal traceability in the same change. Evaluate contracts, migrations, backwards compatibility, accessibility, independent agent evaluation, licensing, privacy, dependency policy, observability and rollback where affected. No product implementation is inferred from documentation alone.

## Dependency freedom gate

Apply [ADR 0024](adr/0024-dependency-freedom.md) during selection, upgrades and release review. Identify essential features and every required component. Attach the exact artifact and license inventory, notices, operational dependencies, governance assessment, disconnected test evidence and exit plan to the issue and PR. Prefer independent governance and permissive SDKs. Reject failed hard requirements. Keep unknowns open with an owner and evidence plan. Only isolated evaluations can proceed with unresolved eligibility. Check redistribution and offline operations again before shipping.

## Review gate

Run frozen bootstrap, `make check`, infrastructure checks and audits as applicable. Preserve check names and the PR-only lightweight CI path. Include exact SHA, checks actually run, rendered verification, relevant IDs, risks, compatibility exceptions and pending evidence. Inspect public diff and commit history for private references, credentials, source material and prohibited authorship credits before pushing. Use real human authorship; never invent identity, sign-off or approval.

Open the authorized PR with reciprocal issue links and clear acceptance/evidence. Synchronize Project review state where authorized. Resolve CI failures and review requests, checking that fixes still meet the original acceptance. Do not mark untested directions verified. Branch protection and passing checks are not merge authority.

## Merge, release and publication

Merge only with explicit authority. After authorized merge, verify the resulting tree/SHA and reconcile issue closure, milestone, Project, roadmap and implementation/evidence links. Reopen or split follow-up work when acceptance remains incomplete. **Merged**, **released** and **published** are distinct states: a merged PR need not have a package release, deployment or documentation publication.

Before a separately authorized release, prepare changelog/release notes, versioned artifacts, compatibility/migration and rollback instructions, notices/SBOM, licensing/security review and evidence. Record actual artifact/release identifiers and pending operational tests. Incident follow-up creates actionable remediation and regression/evaluation work, with links back to findings and affected requirements.

Documentation publication is manual and separately authorized. Build Zensical strictly, validate links/downloads/anchors and inspect Mermaid, search, themes, deep links and mobile navigation at the `/platform/` base. Record published SHA, live URL and rendered observations after the authorized Pages workflow completes. A local build or uploaded PR branch is not publication evidence. If blocked, hand off exact branch/SHA, checks, failed gate, required authority, remaining items and owner; do not silently close outstanding work.

## Automated and human evidence

Existing checks enforce guide parity, registry IDs/states, local links, public-content patterns and architecture boundaries. ADR/index and traceability checks verify structural consistency, not design correctness. Negative tests must prove rejection of malformed references and false validation claims. Fork checks use local fixtures without credentials or network. Human reviewers still determine semantic coverage, privacy, approval authority, remote Project state, third-party licensing, manual accessibility, live infrastructure and publication correctness.
