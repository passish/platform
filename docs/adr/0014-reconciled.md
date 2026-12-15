# ADR 0014: Community and dependency selection

## Metadata

Design baseline: 0.26 reconciliation. Scope: BC12, BC14. Validation: V003, V004, untested. Individual acceptance and implementation states follow below; this record does not promote proposed directions into accepted decisions. No original decision date or historical author is inferred.

| Design ID | Decision | Decision state | Implementation state |
|---|---|---|---|
| D065 | Community-driven technology preference | accepted | not_started |
| D066 | Open-source-first dependency selection | accepted | not_started |
| D067 | No mandatory commercial control plane | accepted | not_started |
| D070 | Evaluate licensing and governance | accepted | not_started |

## Context and decision drivers

Licensing, vendor control, portability and maintenance affect the ability to self-host and contribute independently.

## Decision and rationale

Prefer foundation-governed and community-maintained open source, then suitable vendor-maintained open source. Evaluate component licensing, contributor diversity, maintenance, self-hosting and data portability. Exclude mandatory proprietary control planes; optional integrations remain possible. Review stable releases and pin versions/locks with documented compatibility exceptions.

## Alternatives and supersession

Restrictive source-available dependencies are avoided where practical. Open-core libraries require component-level review rather than assuming every edition has the same terms. A project governance label does not prove license compatibility or workload reliability.

## Consequences, trade-offs and open questions

Community preference may increase integration effort. Version tags satisfy the selected Actions policy but can move upstream. Keep checks PR-only, cancel superseded runs, retain check names and avoid unnecessary matrices or duplicate jobs.

## Validation and implementation

The [validation program](../validation.md) defines independent experimental evidence. [Context specifications](../contexts/index.md) and [functional requirements](../requirements/index.md) define behavioral acceptance. See the [traceability register](../traceability.md) for actual issues, evidence and reciprocal links. No product implementation is claimed by recording these decisions.

## References

[Design history](../history/design.md) · [Detailed contracts](../architecture-detail.md) · [Research and alternatives](../research/alternatives.md) · [Decision index](index.md)
