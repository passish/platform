# ADR 0020: ty-only Python checks and demonstrated Bun coverage

## Metadata

Decision: accepted for revision 0.26. Validation: fresh frozen installs, local checks and 14 temporary negative controls passed; remote checks require PR evidence. Implementation: local tooling complete. This supersedes active mypy tooling and refines ADR 0002 script policy; historical records remain intact. Related decisions: D070/D111. The accepted [ADR 0025](0025-bun-runtime.md) runs Vitest on Bun with happy-dom instead of jsdom ([issue #33](https://github.com/passish/platform/issues/33), [PR #35](https://github.com/passish/platform/pull/35)). The original text below is retained.

## Context and decision

Use Astral ty as the sole Python type checker, retaining Ruff lint/format and the Python 3.12 source floor under the Python 3.15.3 runtime. Pin `ty==1.4.0`, verified from PyPI on 2026-12-14. Analyze API, Python client, tests and scripts. Enable all ty diagnostics as errors. Ruff annotation rules retain the prior source-package annotation requirement; tests/scripts use inference, as they did before. No blanket type suppression is introduced. Type-checker acceptance is not proof of minimum-interpreter runtime compatibility.

Prefer native Bun tooling where the pinned release demonstrates equivalent coverage. The isolated official Bun 1.4.5 binary supports `fmt` and `check`; `lint --help` instead reports a missing script. Its documented checker follows TypeScript 7.1, differing from the application TypeScript 7.0.2 baseline. Retain explicit strict `tsc --noEmit` and Svelte diagnostics, use native formatting and native client tests, and retain Vitest/Vite/jsdom for Svelte component tests. Do not run redundant native and compiler type passes in CI.

Use compatible ESLint flat recommended TypeScript/Svelte rules for actual TS and Svelte coverage while native lint is unavailable. typescript-eslint 8.76.0 supports TypeScript below 6.1 and crashes against the TypeScript 7 native package API. Keep TypeScript 6.0.3 at the tooling root for lint/parser compatibility; each application/client workspace retains its explicit TypeScript 7.0.2 compiler. This exception is deliberate rather than forcing an unsupported override. Svelte-check retains its documented supported-peer strategy.

## Alternatives, trade-offs and evidence

Keeping both Python type checkers duplicates a mandatory pass and conflicts with the selected direction. Replacing all frontend tools solely from published claims would miss the unavailable lint command, Svelte diagnostics and Vite test environment. Native client tests reduce runner overhead; Svelte tests require a DOM and compilation integration absent from a plain native invocation. Revisit these exceptions against a future stable compatible release and representative negative controls before removal.

Use temporary wrong-type Python/TS assignments, untyped source functions, Svelte script/template violations and unformatted source to prove file coverage, then delete them. No probe belongs in tracked content. Record actual outputs and remaining diagnostic differences in the [toolchain guide](../toolchain.md). ty and strict mypy are not identical analyzers; annotations and application boundary tests complement them without claiming complete equivalence.

## References

[ty release](https://pypi.org/project/ty/1.4.0/) · [ty configuration](https://docs.astral.sh/ty/reference/configuration/) · [Bun type checker](https://bun.com/docs/runtime/check) · [Bun formatter](https://bun.com/docs/format) · [typescript-eslint dependency policy](https://typescript-eslint.io/users/dependency-versions/) · [Svelte lint](https://sveltejs.github.io/eslint-plugin-svelte/)
