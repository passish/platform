# ADR 0002: Svelte SPA and Bun workspaces

Decision state: accepted. Validation state: local toolchain checks required; product validation remains untested. Implementation state: foundation shell migrated.

Related decisions: D015, D048, D053–D058, D063, D079, D087–D115. Phase: P00. Contexts: BC01–BC18.

## Decision

Use Svelte and TypeScript on Vite for the browser SPA and Bun for JavaScript package management and script execution. This supersedes the React and npm choices in [ADR 0001](0001-foundation.md). Preserve its historical text and all register identifiers. Keep FastAPI as the separate HTTP adapter; no server rendering or additional application server is introduced.

Keep the nine planned [UI workspaces](../ui.md), existing shell content, semantic landmarks, focus styles, skip link and equivalent component/accessibility tests. These planned UI workspaces are product areas, distinct from the two JavaScript package workspaces. Select shadcn-svelte with Tailwind CSS for the UI foundation and Bits UI primitives as needed. Add components only for implemented behavior; do not import a component catalog or redesign the shell. Keep reusable UI separate from feature/application logic, use semantic theme tokens and preserve upstream source/license notices. These integrations remain uninstalled and untested until a feature needs them. Defer routing, state and graph libraries until required.

## Consequences

Commit `bun.lock` and install with `bun install --frozen-lockfile`. Bun runs workspace scripts; Node remains an explicit tool dependency for Vite/Vitest command-line entry points and test workers. Use Svelte diagnostics, TypeScript checks, component tests and production compilation without reducing existing checks. Automated axe tests exclude color contrast in jsdom; browser keyboard, contrast and screen-reader testing remain separate evidence.

This changes the frontend implementation choice, not product capability acceptance or any V001–V008 validation status. Live infrastructure and container compatibility require independent verification.
