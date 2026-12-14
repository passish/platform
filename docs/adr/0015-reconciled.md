# ADR 0015: Libre core and permissive clients

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC01–BC18. Validation: V007, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D073 | Platform itself open source | accepted | not_started |
| D074 | No commercial productization by the project | accepted | not_started |
| D075 | No open-core restrictions | accepted | not_started |
| D076 | Community-oriented governance | accepted | not_started |
| D077 | Fully self-hosted operation | accepted | not_started |
| D078 | Exclude commercial billing | accepted | not_started |
| D079 | AGPL-3.0-only core, Apache-2.0 SDKs and clients, CC BY 4.0 documentation | accepted | scaffolded |
| D080 | Genuine software freedom | accepted | not_started |
| D081 | Commercial use permitted under license | accepted | not_started |
| D082 | Adoption and redistribution permitted under approved licenses | accepted | not_started |
| D083 | No proprietary edition | accepted | not_started |
| D084 | Community-first governance | accepted | not_started |
| D085 | Prohibit third-party SaaS | superseded | not_started |
| D086 | Elastic License 2.0 core | superseded | not_started |
| D087 | Permissive SDK and client licensing | accepted | scaffolded |

## Context and decision drivers

The project seeks software freedom, self-hosting and contribution without a proprietary edition. An absolute third-party hosting ban conflicts with genuine open-source licensing.

## Decision and rationale

Use AGPL-3.0-only for the core, Apache-2.0 for independent SDKs/clients and CC BY 4.0 for documentation. Permit commercial use under applicable terms while the project has no commercial billing or paid feature separation. Keep transparent governance and preserve human authorship. Multi-organization isolation remains useful without a SaaS business model.

## Alternatives and supersession

MIT and Apache permit closed derivatives with fewer adoption constraints; MPL is narrower copyleft. ELv2, FSL, Commons Clause and custom source-available terms were explored for hosting restrictions and not selected. D085 and D086 are superseded by the open-source requirement and final D079/D087. Trademark policy does not prohibit compliant forks under another brand.

## Consequences, trade-offs and open questions

AGPL does not ban paid hosting or require upstream pull requests. Combination/plugin boundaries and distribution obligations need review. The -only clarification resolves the earlier -only versus -or-later question. DCO, trademark guidelines, dependency notices, SBOM and release licensing review remain separate work.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
