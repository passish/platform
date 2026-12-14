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
- Core uses AGPL-3.0-only, as confirmed by the owner. SDKs/clients use Apache-2.0; documentation uses CC BY 4.0.
- Respect tenant isolation, least privilege and accessible UI. No production
  mutations, autonomous external side effects or real credentials in examples.

CLAUDE.md must remain byte-for-byte identical to this file.

- Use reviewed stable releases throughout the existing stack; pin tool versions,
  use explicit release tags for Actions and images, and commit dependency locks.
  Check official registries before upgrades; exclude prereleases and document
  compatibility exceptions. Keep checks PR-only, cancel superseded runs and
  preserve check names; Pages publication remains manual where configured.
- The frontend uses Svelte and TypeScript on Vite with Bun for package
  management and scripts; use frozen bun.lock installs. Keep the SPA and FastAPI
  boundary and the nine planned UI workspaces; add no unused UI libraries.
- The selected UI foundation is the official Skeleton Svelte packages with
  Tailwind CSS. Use semantic light/dark theme tokens and accessible controls;
  keep reusable UI separate from feature logic, preserve source notices and add
  components only when required. Do not mix in other UI suites or paid kits.
