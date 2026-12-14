# Publication and release gates

This foundation is prepared for public review. It contains curated design statements and synthetic examples; private discovery source material is not part of the repository. A source scan complements human review and cannot prove that arbitrary prose is free of sensitive information.

Before publishing a branch, inspect tracked content and history, authorship, file sizes, dependency/lockfile hosts and secrets. Verify tests from a clean setup, review third-party licenses and preserve real human authorship without automated bylines. The core AGPL-3.0-only choice is confirmed. Do not turn a public-review PR into a release or deployment.

Remote administrators separately verify organization ownership, visibility, Free-plan constraints, Project fields, Issues, Discussions, Wiki disabled, protected main, CODEOWNERS enforcement, private vulnerability reporting and Pages environment protection. Workflow files alone do not prove those settings. No application deployment or package publication workflow is configured.

Before release, implement a version/tag policy, reproducible artifact build, SBOM/notices, dependency license review, signed provenance, vulnerability response ownership and rollback/upgrade guidance. Container build and cluster operation require their own verification. Live product and agent validation remain untested.

## Foundation review checklist

- Stable IDs and independent states pass metadata checks.
- AGENTS.md and CLAUDE.md agree and authorship policy is enforced in PR checks.
- `make bootstrap`, `make check`, `make infra-check` and dependency audits have recorded outcomes.
- Public content/history review finds no private source, paths, credentials or application identities.
- Pending operational work is disclosed; no features, deployments or benchmark outcomes are implied.
