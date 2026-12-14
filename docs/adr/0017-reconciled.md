# ADR 0017: Documentation and traceability as reviewed assets

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC01–BC18. Validation: V008, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D103 | Documentation as code | accepted | scaffolded |
| D104 | Disable repository Wiki | accepted | not_started |
| D105 | GitHub Pages for approved documentation | accepted | scaffolded |
| D106 | Architecture decision records | accepted | scaffolded |
| D107 | Request for comments process | accepted | scaffolded |
| D108 | Preserve stable opportunity and decision identifiers | accepted | scaffolded |
| D109 | Independent decision, validation and implementation states | accepted | scaffolded |
| D110 | End-to-end traceability | accepted | scaffolded |
| D111 | Automated documentation checks | accepted | scaffolded |
| D112 | Approved documentation public by default | accepted | scaffolded |
| D115 | Machine-readable discovery metadata | accepted | scaffolded |

## Context and decision drivers

Summary registers preserve identifiers but do not explain reasoning or behavior. A separate wiki makes reviewing design alongside changes less convenient and weakens traceability.

## Decision and rationale

Keep curated Markdown, diagrams, requirements, context specifications, ADRs and RFCs in Git. Disable Wiki as the authoritative knowledge source. Publish approved documentation through manual Pages workflow. Preserve IDs with a formal ADR crosswalk and machine-readable metadata. Separate decision, validation and implementation state and check reciprocal references.

## Alternatives and supersession

Wiki and unreviewed conversation publication were not selected. RFCs explore substantial changes before agreement; ADRs record rationale and supersession. Existing ADR-0001/0002 remain unchanged as historical identities rather than being renamed D001/D002.

## Consequences, trade-offs and open questions

Automated counts and links cannot prove semantic completeness or privacy. Public-by-default applies to approved curated material, excluding private context and restricted evidence. Build, publication and release are distinct states. Zensical adoption is a subsequent decision, not a historical selection.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
