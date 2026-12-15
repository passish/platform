# ADR 0019: Maintain delivery traceability through the lifecycle

## Metadata

Decision: accepted for revision 0.26. Validation: structural checks and negative tests required; semantic review remains human. Implementation: guidance and local checks in progress. Related decisions: D101/D106–D115.

## Context and decision

Stable registers are insufficient when work starts or changes scope without updating its requirements, decisions and delivery state. Follow the [lifecycle runbook](../lifecycle.md) at triage, scope change, PR, authorized merge/release/publication, closure and reopen. Keep both root agent guides byte-identical with concise gates. Issues need scope, acceptance and dependencies; ADRs need options, rationale, trade-offs, consequences, open questions, separate validation/implementation and supersession. Maintain reciprocal links and authorized Project metadata in the same change.

## Alternatives and consequences

Relying only on contributor memory permits drift; creating a ticket for every opportunity creates noise. Use proportionate grouped work with reasoned N/A for unaffected concerns. Existing local checks enforce structural integrity without fork secrets or network. They cannot decide semantic completeness, legal compatibility, remote permissions or merge authority. Distinguish merged, released and published, and hand off exact evidence and pending gates when blocked. This documents stewardship without authorizing external side effects beyond the assigned task.

## Validation

Reject guide divergence, duplicate ADR identities, broken record/index links, missing requirements, contradictory traceability and unsupported validated claims. Keep manual review of design substance, privacy, Project state, accessibility and publication. See [traceability](../traceability.md) and [publication gates](../publication.md).
