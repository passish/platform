# ADR 0025: Bun as the only installed frontend runtime

## Metadata

Decision: requested by the owner in [issue #33](https://github.com/passish/platform/issues/33). It is proposed until a maintainer accepts it. Validation: local isolated macOS arm64 runs and negative probes passed. Linux results depend on PR CI. Implementation: tooling, CI and guidance are complete in the linked PR. Related decisions: D070/D111. Phase: P00.

This refines [ADR 0002](0002-svelte-bun.md). Node.js is no longer an explicit tool dependency. It also refines [ADR 0020](0020-quality-tooling.md): Vitest stays, but it runs on Bun with happy-dom instead of jsdom. Both records keep their original text.

## Context and options

ADR 0002 kept Node.js for the Vite and Vitest entry points and test workers. CI installed Node 26.15.0. ESLint, Vite, Vitest, svelte-check and `tsc` launch through `#!/usr/bin/env node` shebangs. If Bun runs a script without `--bun`, it honors those shebangs and uses whichever Node.js is on `PATH`. A baseline run in the sandbox, with fake `node` and `npm` binaries on `PATH`, recorded `eslint` and `vitest` calling `node`.

Options:

1. Keep Node.js as a second runtime. This needs no change, but the owner's request is not met.
2. Run every frontend tool on Bun, keep Vitest and swap only the DOM environment. This changes the fewest tools.
3. Run every frontend tool on Bun and replace Vitest with `bun test`. This uses one runner, but it needs local glue code and has gaps listed below.

## Decision

Use option 2. The pinned Bun release is the only JavaScript runtime that contributors and CI install.

- Each package script that starts a CLI with a Node shebang uses `bun --bun`. The flag makes Bun put its own `node` symlink ahead of `PATH` for that process and its children. Scripts set the flag themselves, so running them from a workspace directory gets the same behavior as running them from the root.
- Vite, strict TypeScript 7.0.2 `tsc`, svelte-check, ESLint with the Svelte plugin, Bun formatting and native client tests are unchanged.
- Vitest 5.1.2 stays as the web test runner on Bun. jsdom 31.3.0 cannot start on Bun 1.4.5: Bun resolves `require("undici")` to its built-in module, and that module lacks `interceptors.decompress`. happy-dom 21.0.4 replaces jsdom as the Vitest environment.
- happy-dom brings in `@types/node`. If nothing else changed, TypeScript would accept Node globals in browser source. Browser source therefore keeps its own program in `tsconfig.json`, which excludes test files. `tsconfig.test.json` type-checks the tests and `vite.config.ts` with Node types. A `process` reference in a browser `.ts` or `.svelte` file still fails, as it does on main.
- `.node-version`, the `engines.node` field and `actions/setup-node` are removed. CI prepends failing `node`, `nodejs`, `npm`, `npx` and `corepack` stubs to `PATH`. Project commands therefore cannot reach the Node.js preinstalled on the hosted runner. JavaScript actions such as checkout, setup-uv and setup-bun still run on the Node.js runtime that the GitHub runner bundles for actions. That runtime belongs to the CI platform, not to the project, and nobody installs it.

## Rejected: replacing Vitest with `bun test`

The separate experiment needed a preload that does four things: registers happy-dom globals, compiles `.svelte` and `.svelte.(js|ts)` files with a custom Bun plugin, extends `expect` with jest-dom matchers, and shims `vi.mocked`. Bun's Vitest compatibility layer does not provide `vi.mocked`. The experiment also needed `--conditions=browser --conditions=svelte`, which duplicates resolution that Vite already configures. With these changes, all 47 web tests passed.

Negative probes then found one gap that blocks replacement:

- Without `--isolate`, state leaked from one test file to the next.
- Even with `--isolate`, an error thrown from a timer after its test finished was printed, but the run still exited 0. That is a false pass. Vitest on Bun fails the run in the same case.

The glue code would also re-create Vite and Svelte compilation behavior outside Vite. Equivalent coverage and maintainability were not demonstrated, so Vitest stays. `packages/ts-client` already uses `bun test`, which needs no DOM or compilation.

## Trade-offs and consequences

- happy-dom and jsdom implement the DOM differently. The existing 47 tests and the probes below pass, but untested DOM behavior may differ. Automated axe checks still exclude color contrast. Browser, keyboard and screen-reader evidence remain separate.
- happy-dom is MIT-licensed and works disconnected. Its governance is weaker than the ADR 0024 preference: one user owns the repository, one contributor dominates the history and one npm maintainer publishes it. Its advisory history includes high and critical issues. 21.0.4 contains the latest published fix. It is used only in tests against synthetic fixtures. Exit path: return to jsdom when Bun's built-in `undici` supports the interceptors jsdom needs. Retest with the probes below before switching.
- The jsdom closure, 29 packages including `undici` 8.14.1, leaves the lock. The happy-dom closure adds 9 packages: `happy-dom` 21.0.4, `ws` 8.23.2, `whatwg-mimetype` 3.0.0, `entities` 7.0.1 (BSD-2-Clause), `buffer-image-size` 0.6.4, `@types/node` 26.6.12, `undici-types` 8.9.0, `@types/ws` 8.18.2 and `@types/whatwg-mimetype` 3.0.2. All are MIT unless noted. Exact integrity hashes are in `bun.lock`.
- svelte-check now covers the browser program, 828 files, and no longer the test files. TypeScript 7.0.2 checks the tests and the Vite config through `tsconfig.test.json`.
- Bun creates its `node` symlink under the system temporary directory, for example `/tmp/bun-node-<uid>-<revision>`.
- Rollback: restore `.node-version`, `engines.node`, `setup-node`, jsdom and the prior scripts and tsconfig. No product behavior or data changes.

## Validation evidence

The toolchain guide records the [commands and results](../toolchain.md#bun-only-runtime-evidence). The PR records the exact SHA and the CI results. macOS sandbox denial does not prove anything about Linux. The CI `PATH` guard covers `PATH` lookups only. On Linux, an absolute-path call to the runner's Node.js was not tested.

## References

[Bun `--bun` and `run.bun`](https://bun.com/docs/runtime/bunfig) · [Bun 1.4.5 release](https://github.com/oven-sh/bun/releases/tag/bun-v1.4.5) · [happy-dom](https://github.com/capricorn86/happy-dom) · [Vitest environments](https://vitest.dev/guide/environment) · [GitHub runner node runtimes](https://docs.github.com/en/actions/sharing-automations/creating-actions/metadata-syntax-for-github-actions#runs-for-javascript-actions)
