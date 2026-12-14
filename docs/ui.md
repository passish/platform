# Unified application direction

D088–D096 supersede the earlier administration UI suggestion. One React application serves product teams, operators and administrators through shared application services and authorization. SQLAdmin is removed from the baseline. Starlette-Admin is an accepted candidate for an optional restricted, read-only maintenance console; its implementation is deferred and untested. Recovery actions would use audited application services.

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

The UI starts alongside the kernel and accompanies every subsequent capability. TanStack Router/Query/Table, Tailwind, shadcn/ui, Recharts, React Flow, SSE and WebSockets remain proposed choices; they are not installed merely to reserve a place in the foundation. The shell currently supplies semantic landmarks, focus and a skip link only; identity/navigation are future work.
