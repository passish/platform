# ADR 0001: Local engineering foundation

Decision state: accepted. Validation state: untested for product architecture. Implementation state: scaffolded.

Related decisions: D015, D048, D053–D058, D063, D079, D087–D115. Phase: P00. Contexts: BC01–BC18.

## Context

The product vision needs a reproducible contribution path without implementing business capabilities or committing prematurely to unvalidated orchestration and storage candidates.

## Decision

Use a uv Python workspace, npm TypeScript workspaces, FastAPI liveness adapter, React/Vite shell, independent clients, strict documentation and register checks, meaningful contract/boundary tests and a Helm renderable baseline. Keep core AGPL-3.0-only, clients Apache-2.0 and docs CC BY 4.0. Preserve all design IDs and separate decision, validation and implementation states.

## Consequences

Contributors can build and check locally without model credentials or infrastructure. Storage, authentication, agent runtime, durable orchestration and MCP remain unimplemented. This creates no evidence for the eight product validation exercises. Use RFCs for substantive changes and ADRs for accepted architecture; do not rewrite historical decisions silently.

The frontend and JavaScript package-manager choices above are superseded by [ADR 0002](0002-svelte-bun.md); the original decision text is retained as history.
