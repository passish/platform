# Unified application direction

The implemented [registry UI slice](registry-ui.md) describes portfolio registration, scoped history, browser evidence and API integration limits. [Shell evidence](ui-shell.md) remains separate from product acceptance.

D088–D096 supersede the earlier administration UI suggestion. One Svelte application serves product teams, operators and administrators through shared application services and authorization. SQLAdmin is removed from the baseline. Starlette-Admin is an accepted candidate for an optional restricted, read-only maintenance console; its implementation is deferred and untested. Recovery actions would use audited application services.

| Workspace | Responsibility |
|---|---|
| Overview | Personal dashboards, portfolio, activity and inbox |
| Discovery | Product models, flows, knowledge and opportunities |
| Quality | Findings, coverage, scenarios, releases and reports |
| Execution | Missions, live sessions, schedules and environments |
| Intelligence | Agent interaction, learning and evaluation |
| Collaboration | Reviews, decisions, annotations and human intervention |
| Operations | Workers, infrastructure, resources and diagnostics |
| Administration | Configuration, access, integrations and policies |
| History | Ledger, revisions, evidence and comparison |

Context selection follows organization, product, system and environment where relevant. Product, organization and platform administration have separate privileges across REST, CLI, MCP and UI. Product, execution, knowledge, operations and evaluation dashboard perspectives answer different questions; configured widgets and saved views must preserve permissions.

Live sessions should expose objectives, recorded actions, evidence, elapsed time and remaining budget, with explicit pause, resume, stop, takeover and handback. Use progress percentages only when the workload total is known. Display verified, inferred, unknown and stale knowledge separately and link capabilities to evidence.

The UI starts alongside the kernel and accompanies every subsequent capability. [ADR 0002](adr/0002-svelte-bun.md) selects the official [Skeleton Svelte packages](https://www.skeleton.dev/docs/svelte/get-started/installation/vite-svelte) with Tailwind CSS, replacing the earlier UI library selection. The foundation uses Skeleton's Cerberus theme and switch component, styled native links and a card with semantic surface, text, border and accent tokens. The light/dark switch initially follows the system preference and allows an in-page override; it does not persist a preference. Native hash navigation supports all nine workspaces, deep links and browser history without adding a router or server. Overview and History support the registry slice. Execution, Operations and Administration show the [mission timeline and controls](mission-ui.md) for the selected product. Other workspace content remains a placeholder.

Keep reusable UI separate from feature logic, preserve upstream source/license notices and add components only when needed. No paid kits or other UI suites are included. The responsive layout places workspace navigation alongside content on wide screens and above it on smaller screens. Preserve semantic landmarks, focus indicators, the skip link and keyboard-operable controls. Automated axe checks in happy-dom cover semantic accessibility; they do not prove contrast or screen-reader compatibility. Future routing, data, table and graph libraries require a concrete use case and Skeleton compatibility. SSE and WebSockets remain proposed transport choices; local registry identities are scoped, while production identity remains open.
