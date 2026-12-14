# ADR 0018: Zensical documentation publishing

## Metadata

Decision: accepted for revision 0.26. Validation: strict local build and Orca rendered subpath review passed; live publication untested. Implementation: build/configuration complete, publication pending separate authority. Related decisions: D103–D112/D115. Scope: documentation tooling; no product framework change.

## Context and options

The documentation needs navigable requirements, readable tables/code, search, themes and actual Mermaid rendering without a paid service. The existing MkDocs configuration and published page paths must remain usable. Keeping plain MkDocs minimizes change but requires additional rendering integration. Material for MkDocs offers an established presentation, but its maintenance direction and transition toward Zensical require tracking upstream guidance. Starlight provides an Astro-based alternative with a different Node toolchain, configuration and Markdown ecosystem; migration would require additional URL/anchor and content compatibility work.

## Decision and rationale

Use the MIT-licensed Zensical generator, pin `zensical==0.1.6` and commit `uv.lock`. PyPI was checked on 2026-12-14; this release has no prerelease suffix, while the project still describes its maturity as beta. Read the existing `mkdocs.yml` to preserve Markdown paths, directory URLs, navigation, downloads and `/platform/` site base. Build and serve through Make; keep the existing manual Pages workflow and PR checks without new jobs. Enable local search, light/dark palettes, code highlighting and Mermaid fences. No Studio, Spark or paid design service is required.

## Consequences and validation

The configuration filename remains an interoperability format; the active generator is Zensical. Markdown stays portable, and diagrams include text equivalents. Plugin and Markdown compatibility must be verified rather than assumed. Pinning a generator does not freeze all browser-rendering behavior: inspect delivered assets and offline/network requirements. Preserve previous URLs and anchors, validate generated HTML links/downloads and test search, deep links, mobile navigation, palettes and Mermaid at the deployed subpath before readiness. Pages publication needs separate authority; this PR does not deploy.

Zensical's automatic Mermaid loader requests a floating major version. The small template override loads the exact reviewed Mermaid 12.4.1 release before initialization instead. Diagram rendering therefore requires that public asset endpoint; local search and text equivalents remain usable independently. Recheck this override when upgrading Zensical rather than modifying its generated bundle. [Mermaid release metadata](https://registry.npmjs.org/mermaid/12.4.1) records the selected release.

## References

[PyPI release](https://pypi.org/project/zensical/0.1.6/) · [MkDocs migration](https://zensical.org/docs/compatibility/mkdocs/migration/) · [Mermaid configuration](https://zensical.org/docs/authoring/diagrams/) · [Starlight](https://starlight.astro.build/) · [Material maintenance direction](https://squidfunk.github.io/mkdocs-material/blog/2025/11/05/zensical/) · [Lifecycle](../lifecycle.md)
