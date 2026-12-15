# ADR 0002: Svelte SPA and Bun workspaces

Decision state: accepted. Validation state: local toolchain checks required; product validation remains untested. Implementation state: foundation shell migrated.

Refinement: the accepted [ADR 0025](0025-bun-runtime.md) removes Node.js as a tool dependency ([issue #33](https://github.com/passish/platform/issues/33), [PR #35](https://github.com/passish/platform/pull/35)). The original text below is retained.

Related decisions: D015, D048, D053–D058, D063, D079, D087–D115. Phase: P00. Contexts: BC01–BC18.

## Decision

Use Svelte and TypeScript on Vite for the browser SPA and Bun for JavaScript package management and script execution. This supersedes the React and npm choices in [ADR 0001](0001-foundation.md). Preserve its historical text and all register identifiers. Keep FastAPI as the separate HTTP adapter; no server rendering or additional application server is introduced.

Keep the nine planned [UI workspaces](../ui.md), existing shell content, semantic landmarks, focus styles, skip link and equivalent component/accessibility tests. These planned UI workspaces are product areas, distinct from the two JavaScript package workspaces. Use the official Skeleton core and Svelte packages with Tailwind CSS as the UI foundation; this supersedes the earlier UI library selection. The shell uses the Cerberus theme, a reusable Skeleton light/dark switch, styled workspace links and a responsive layout. Native hash navigation exposes all nine planned workspaces while explicitly identifying their capabilities as unimplemented. Add further components only for implemented behavior; do not import a component catalog, paid kits or another UI suite. Keep reusable UI separate from feature/application logic, use semantic theme tokens and preserve upstream source/license notices. Defer routing, state and graph libraries until required.

## Consequences

Commit `bun.lock` and install with `bun install --frozen-lockfile`. Bun runs workspace scripts; Node remains an explicit tool dependency for Vite/Vitest command-line entry points and test workers. Use Svelte diagnostics, TypeScript checks, component tests and production compilation without reducing existing checks. Automated axe tests exclude color contrast in jsdom; browser keyboard, contrast and screen-reader testing remain separate evidence.

This changes the frontend implementation choice, not product capability acceptance or any V001–V008 validation status. Live infrastructure and container compatibility require independent verification.
