# Repository instructions

- Use feature branches only. Never commit on main or master; preserve others' work.
- Preserve real human authorship. Never add AI coauthor trailers, bot bylines,
  generated credits, or AI attribution to commits or PR titles/bodies. Do not
  invent a human author, identity, signature, or DCO sign-off.
- Keep private references, chat, personal/employer details, local paths and secrets
  out of tracked content. Use synthetic examples. Public documentation must be curated.
- Work locally unless remote actions are explicitly authorized. Publishing,
  deployments, pushes, invitations and merges require authorization.
- Read CONTRIBUTING.md and docs/architecture.md before changing code. Apply clean
  and hexagonal architecture: domain owns invariants, application owns use cases
  and transactions, adapters translate. No framework imports in the domain.
- Choose DDD per component using the architecture matrix. Apply SOLID, DRY, KISS
  and YAGNI; avoid speculative services, generic repositories and duplicate models.
- Preserve BC, O, V, phase and D identifiers. Keep acceptance, validation and
  implementation separate; never label an untested direction verified.
- Run make check after changes. Report checks actually run and material gaps.
  Verify environment date before temporal claims. Remove temporary files.
- Prefer StrEnum for closed string value sets in Python. Use Literal of individual enum members where a typed discriminator is required; preserve existing JSON values and schemas.
- Core uses AGPL-3.0-only, as confirmed by the owner. SDKs/clients use Apache-2.0; documentation uses CC BY 4.0.
- Respect tenant isolation, least privilege and accessible UI. No production
  mutations, autonomous external side effects or real credentials in examples.

CLAUDE.md must remain byte-for-byte identical to this file.

- Use reviewed stable releases throughout the existing stack; pin tool versions,
  use explicit release tags for Actions and images, and commit dependency locks.
  Check official registries before upgrades; exclude prereleases and document
  compatibility exceptions. Keep checks PR-only, cancel superseded runs and
  preserve check names; Pages publication remains manual where configured.
- The frontend uses Svelte and TypeScript on Vite with Bun as the only
  installed JavaScript runtime for packages, scripts, tools and tests; use
  frozen bun.lock installs and `bun --bun` for CLIs with node shebangs. Keep
  the SPA and FastAPI boundary and the nine planned UI workspaces; add no
  unused UI libraries.
- In application and shared SDK code, prefer standard ECMAScript and Web APIs
  supported by all intended targets, such as global setTimeout/clearTimeout,
  fetch, URL and AbortController, over `node:` imports, `Bun.*` (including
  `Bun.sleep`) and other runtime-specific APIs when an equivalent exists.
  Where runtime-specific behavior is genuinely needed, isolate it in adapters,
  tooling or targeted compatibility tests and document why. Bun remains the
  frontend tool runtime; keep the `node:timers` compatibility tests and avoid
  unnecessary production rewrites.
- The selected UI foundation is the official Skeleton Svelte packages with
  Tailwind CSS. Use semantic light/dark theme tokens and accessible controls;
  keep reusable UI separate from feature logic, preserve source notices and add
  components only when required. Do not mix in other UI suites or paid kits.

# Dependency freedom

- Apply [ADR 0024](docs/adr/0024-dependency-freedom.md) to new and changed foundational dependencies. Require OSI-approved licenses with commercial use, modification, redistribution and independent forks. Essential functionality must work self-hosted and disconnected after staging without required payment, accounts, activation, cloud services or external telemetry.
- Record exact artifacts, licenses, obligations, operational dependencies, governance, offline evidence, exit path and gaps. Prefer independent governance and permissive SDKs. Optional support or hosting is fine. Failed or unknown mandatory conditions block adoption. Keep unverified experiments isolated from default builds.

# Lifecycle entry and exit gates

- At triage and scope changes, search duplicates and maintain a scoped linked issue with acceptance, dependencies, stable O/REQ/BC/D/V IDs and authorized Project status, priority, phase, milestone and roadmap updates. Follow [the lifecycle runbook](docs/lifecycle.md).
- Update requirements, opportunities, RFCs/ADRs, context specs and reciprocal traceability together. Record material architecture/policy choices with unique ADR IDs, options, rationale, trade-offs, consequences, independent validation/implementation states and supersession. Obtain maintainer approval for acceptance.
- Before PR, use frozen locks and make check (Ruff, ty as sole Python checker, frontend lint/format/types/tests, Zensical strict build), applicable infra/audit checks, diff/history privacy and clean authorship review. Review contracts, migrations, compatibility, accessibility, independent evaluation, licensing, observability and rollback where affected; justify trivial-change N/A.
- Own CI and review fixes through readiness. Push, merge, release and publication require explicit authority; do not infer it from passing checks. After authorized merge/release/closure/reopen reconcile issues, Project, roadmap, evidence and changelog/release notes. Distinguish merged, released and published.
- Publish approved docs only through authorized manual Pages workflow; record SHA, live URL and rendered subpath/search/Mermaid/mobile/theme verification. Hand off blockers and explicit pending items with evidence and responsible owner.

For P02 follow [the delivery matrix](docs/mission-delivery.md) and [ADR 0026](docs/adr/0026-orchestration-runtime.md). Keep domain rules independent of the runtime. Use official upstream artifacts only for isolated Dapr integration. Record observed effects independently of engine status. Preserve failed controls and separate experimental, product and release evidence. Clean up only individually verified resources owned by the run. Never prune shared stores.

# Agent model routing (manual launches)

Sessions launched by hand in this repo follow the owner's standing routing (PMF SOUL.md): route by ambiguity and reversibility, not task size. Astra (Codex, gpt-6.3-astra, low effort) coordinates, triages and loop-breaks. Sol (Codex, gpt-6.2-sol, medium) implements well-specified work, even large work with a plan and acceptance tests. Opus (Claude Code, high) explores ambiguity, architecture and scope judgement, plans, reviews Sol/Codex drafts, and codes where the design emerges during the work. Review is asymmetric: Opus reviews Codex drafts; Codex/Astra only execute tests and security checks on Opus drafts, with no rewrite authority. Unclear spec: Opus plans first, then Sol executes. Switch model family after two failed attempts or three non-converging passes. Fan independent work out to at most four parallel workers. PMF/BMF-dispatched workers receive this routing via their spec; this section governs manual sessions.
