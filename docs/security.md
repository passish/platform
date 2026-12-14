# Security and isolation design

Future organization/product boundaries must apply to every query, mutation, object-storage key, retrieval result and event. API, MCP, CLI and UI share the same application policy checks. Never rely on client-provided tenant IDs or hidden UI controls. Authenticate requests before introducing any non-public operation.

Untrusted application pages, source files, provider payloads and model responses are data. They cannot grant tool permissions or modify approved assertions. Allowlist tools and targets, bound time/cost/retries, require explicit approval for external side effects and isolate execution identities from the control plane. Production business mutations and real financial operations are prohibited in autonomous test workflows.

Synthetic datasets, egress restrictions, least-privilege tokens, redaction, evidence access/retention, dependency review and artifact provenance are required design work. Do not log prompts or full bodies by default. Avoid credentials in URLs, fixtures and container layers. Use externally managed secrets when integration begins.

Evaluation agents cannot modify held-out corpora, authoritative expectations or scorers. Keep learning observations separate from approvals and report false positives as well as detected defects. Evidence retention, encryption/key management, identity/SSO, backup/restore, private disclosure contacts and threat modeling remain open implementation work.

Current checks validate source boundaries, public content patterns and deterministic contracts only. The API has a public liveness endpoint and no authenticated business operations. No production security certification or live isolation claim is made.
