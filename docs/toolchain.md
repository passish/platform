# Toolchain releases and update policy

The release audit used the official registries on 2026-12-14. Keep stable releases, explicit tool/action/image tags and frozen dependency locks. Recheck sources when updating; this table records an audit, not a promise that these versions stay current. Version tags can be moved upstream and are not immutable digests.

| Component | Selected release | Evidence |
|---|---|---|
| Python development/CI/container | 3.15.3 | [Python releases](https://www.python.org/downloads/) |
| Node tool runtime | 26.15.0 | [Node release index](https://nodejs.org/dist/index.json); prereleases excluded |
| Bun package manager/script runner | 1.4.5 | [Bun release](https://github.com/oven-sh/bun/releases/tag/bun-v1.4.5) |
| uv | 0.13.15 | [uv release](https://github.com/astral-sh/uv/releases/latest) |
| Skeleton core / Svelte components | 5.0.7 / 5.0.7 | [Core registry](https://registry.npmjs.org/@skeletonlabs/skeleton/latest), [Svelte registry](https://registry.npmjs.org/@skeletonlabs/skeleton-svelte/latest) |
| Tailwind CSS / Vite plugin | 4.3.5 / 4.3.5 | [Tailwind registry](https://registry.npmjs.org/tailwindcss/latest), [plugin registry](https://registry.npmjs.org/@tailwindcss/vite/latest) |
| Svelte / TypeScript | 5.61.0 / 7.0.2 | [Svelte registry](https://registry.npmjs.org/svelte/latest), [TypeScript registry](https://registry.npmjs.org/typescript/latest) |
| Svelte Vite plugin / diagnostics | 7.3.3 / 4.8.0 | [Plugin registry](https://registry.npmjs.org/@sveltejs/vite-plugin-svelte/latest), [diagnostics registry](https://registry.npmjs.org/svelte-check/latest) |
| Vite / Vitest / jsdom | 8.4.3 / 5.1.2 / 31.3.0 | [Vite](https://registry.npmjs.org/vite/latest), [Vitest](https://registry.npmjs.org/vitest/latest), [jsdom](https://registry.npmjs.org/jsdom/latest) |
| Testing Library Svelte / jest-dom / axe-core | 5.4.2 / 8.0.0 / 4.14.1 | [Svelte testing](https://registry.npmjs.org/@testing-library/svelte/latest), [matchers](https://registry.npmjs.org/@testing-library/jest-dom/latest), [axe](https://registry.npmjs.org/axe-core/latest) |
| FastAPI / Uvicorn / HTTPX / Hatchling | 0.168.1 / 0.57.0 / 0.29.0 / 1.33.0 | [PyPI](https://pypi.org/); exact dependency resolution in `uv.lock` |
| pytest / Ruff / ty | 9.2.0 / 0.17.7 / 1.4.0 | [ty release](https://pypi.org/project/ty/1.4.0/); ty is the sole active Python checker |
| Zensical / jsonschema / types-jsonschema | 0.1.6 / 4.26.0 / 4.26.0.20261006 | [Zensical release](https://pypi.org/project/zensical/0.1.6/); exact locks committed |
| pip-audit / PyYAML | 2.10.1 / 6.0.4 | [PyPI](https://pypi.org/) |
| Helm | 4.3.3 | [Helm release](https://github.com/helm/helm/releases/latest) |
| kind / published Kubernetes node image | 0.33.0 / 1.37.0 | [kind release and supported images](https://github.com/kubernetes-sigs/kind/releases/tag/v0.33.0) |
| Python container base | 3.15.3-slim-trixie | [Official image tag](https://hub.docker.com/_/python) |
| Hosted Linux runner | ubuntu-26.04 | [Supported runner images](https://github.com/actions/runner-images); explicit OS release instead of a floating runner alias |

Actions use checkout v7.0.1, setup-node v7.2.0, setup-python v7.1.0, setup-uv v10.4.2, setup-helm v5.1.0, setup-bun v2.2.0, upload-pages-artifact v5.0.0 and deploy-pages v5.0.1, checked against each upstream repository's stable release endpoint. Pages remains manual and is never exercised by PR checks.

`uv lock --upgrade` and Bun dependency resolution refresh transitive versions within dependency constraints. Python manifests keep the independent client support floor at 3.12 and expand the tested-toolchain ceiling to below 3.16; Ruff and ty continue checking 3.12-compatible source syntax. Running tests on 3.15.3 does not prove execution on every supported interpreter. JavaScript manifests pin direct tooling exactly; `bun.lock` records transitive resolution. npm is superseded by Bun and is not an installed project dependency.

Svelte-check 4.8.0 declares TypeScript peers `^5.0.0 || ^6.0.0 || ^7.1.0`, excluding stable 7.0.2. Bun therefore resolves TypeScript 6.0.3 privately for Svelte diagnostics, the newest stable version satisfying that peer range; do not force an unsupported override or install its 7.1 prerelease. Both JavaScript workspaces also run the explicit TypeScript 7.0.2 compiler, and the web workspace runs Svelte diagnostics in addition. This preserves current stable application tooling and supported component diagnostics. Other transitive packages follow their upstream dependency constraints; refresh them without overriding compatibility ranges.

Kubernetes stable is 1.37.4, but kind 0.33.0 publishes a 1.37.0 image and the `kindest/node:v1.37.4` registry endpoint returns 404. The development cluster example therefore explicitly selects published `kindest/node:v1.37.0`; it is not evidence for 1.37.4 compatibility. kind warns that image tags may move; use its documented digest when an immutable cluster image is required. The application image remains a local build artifact rather than a claimed published release.

Docker builds, cluster creation, deployment, Pages publication, manual screen-reader testing and the optional future infrastructure candidates remain untested. Local lint/render checks do not prove cluster behavior. Do not install proposed future dependencies solely to populate this audit.

## Demonstrated quality-tool coverage

[ADR 0020](adr/0020-quality-tooling.md) records the ty-only and Bun-first policy. `uv run --frozen ty check` checks API, Python client, tests and scripts with all diagnostics as errors and Python 3.12 semantics under the 3.15.3 runtime. Ruff requires annotations in the previously strict source roots; tests/scripts retain inference. ty is not identical to the former checker and no full diagnostic-equivalence claim is made. Boundary and contract tests remain independent checks.

The isolated official Bun 1.4.5 binary supports native formatting for TS and Svelte and native client tests. Its native lint command is unavailable in this binary despite the published documentation; ESLint 10.17.0, eslint-plugin-svelte 3.24.1 and typescript-eslint 8.76.0 provide recommended flat rules for TS and Svelte scripts/templates. Their TypeScript compatibility is below 6.1, so tooling uses 6.0.3 while both workspaces retain strict application TypeScript 7.0.2. Upstream Bun documentation describes a TypeScript 7.1 checker, while this binary rejects `bun check --no-script --version` and `--showConfig`; its exact embedded compiler version/parity is not independently established. Native check rejects representative TS errors, but equivalent coverage with application TypeScript 7.0.2 is not demonstrated; retain strict tsc and Svelte diagnostics without a duplicate mandatory native check. Plain Bun component tests lack the configured DOM/Vite integration, so Vitest/jsdom remains for Svelte and native Bun runs the TS client suite. Native formatting is the only frontend formatter. Build runs avoid repeating mandatory type passes.

Use the pinned Bun release (`.bun-version`), not an older shell binary. Frozen installs and temporary wrong-type/lint/template/format probes verify coverage; remove probes after review. See the PR evidence for actual outcomes. Keep `make check` as the single existing CI path; no extra jobs or duplicate type passes are added.
