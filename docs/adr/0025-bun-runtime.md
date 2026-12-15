# ADR 0025: Bun as the only installed frontend runtime

## Metadata

Decision: accepted. The owner requested it in [issue #33](https://github.com/passish/platform/issues/33), and review of [PR #35](https://github.com/passish/platform/pull/35) accepted it, including keeping Vitest on Bun with happy-dom. Validation, local: isolated macOS arm64 runs and negative probes passed. Validation, CI: all seven PR checks passed on Linux at `77539ff`. Implementation: tooling, CI and guidance are complete in [PR #35](https://github.com/passish/platform/pull/35). Related decisions: D070/D111. Phase: P00.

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
- `.node-version`, the `engines.node` field and `actions/setup-node` are removed. CI prepends failing `node`, `nodejs`, `npm`, `npx` and `corepack` stubs to `PATH`. Project commands that look up those names on `PATH` therefore get a stub instead of the Node.js preinstalled on the hosted runner. The guard does not stop a call to that Node.js by absolute path. JavaScript actions such as checkout, setup-uv and setup-bun still run on the Node.js runtime that the GitHub runner bundles for actions. That runtime belongs to the CI platform, not to the project, and nobody installs it.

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

The toolchain guide records the [commands and results](../toolchain.md#bun-only-runtime-evidence). The macOS and Linux evidence are separate.

- **macOS, local.** A sandbox denied reading and executing every host Node.js installation, by any path. This shows nothing about Linux.
- **Linux, CI.** At `77539ff`, all seven checks on [PR #35](https://github.com/passish/platform/pull/35) passed: Foundation checks, Helm baseline, Human authorship policy, CodeQL, and the three CodeQL analyses (actions, javascript-typescript and python). The Foundation job log shows no calls to the `PATH` stubs. The CI guard covers `PATH` lookups only. Nothing prevents or tests a call to the runner's Node.js by absolute path.

## Re-evaluation of `bun test` (issue #37)

This section was added after acceptance. The text above is unchanged. [Issue #37](https://github.com/passish/platform/issues/37) repeated the `bun test` experiment with native mocks, file isolation and a deterministic teardown guard. The [toolchain guide](../toolchain.md#bun-test-re-evaluation) records the commands and results. The decision stands: Vitest stays the web test runner.

- **Behavior parity was shown.** The 47 web tests had the same names and per-test assertion counts (155) on both runners. Both killed the same 79 of 118 negated branch conditions. In 21 negative probes, `bun test` failed wherever Vitest did.
- **The earlier timer blocker had a different cause.** The false pass reported above for a timer throwing during the next test came from happy-dom's default error capturing. With `disableErrorCapturing: true`, `bun test` fails that probe. The new probes also found a gap in the current setup: Vitest exits 0 when a timer throws 50 ms or 1 s after the last test of a file. [Issue #39](https://github.com/passish/platform/issues/39) tracks it.
- **Debugging parity was not shown.** Bun 1.4.5 ignores source maps that plugins return, whether inline or external. Errors and coverage in `.svelte` and `.svelte.ts` files therefore point at generated line numbers. Bun also has no branch coverage. Its `fetch` types do not match the browser source's `typeof fetch` without source type changes. The plugin re-creates Svelte, TypeScript and environment handling outside Vite.

Revisit when Bun applies plugin source maps and the test program can type-check browser source without Bun globals.

## Follow-up: late timer guard (issue #39)

This section was added after acceptance. The text above is unchanged. The decision stands: Vitest with happy-dom stays the web test runner on Bun. [Issue #39](https://github.com/passish/platform/issues/39) closes the gap found in #37. A Vitest setup file now tracks the timers that tests schedule, and an `afterAll` hook waits until none is pending. A timer that throws after the last test of a file therefore fails the run with the thrown error, and a leaked interval fails through the hook timeout. The guard adds no dependency and does not change application code. The [toolchain guide](../toolchain.md#late-timer-guard) records the options tried, the limits and the probe results. Rollback: remove `setupFiles` from `apps/web/vite.config.ts`.

## Follow-up: imported timers and immediates (issue #55)

This section was added after acceptance. The text above is unchanged, and the decision stands. [Issue #55](https://github.com/passish/platform/issues/55) extends the #39 guard to `setImmediate` and to timers imported from `node:timers` or `timers`, which it had missed. The setup file registers a module mock through `vi.mock`, Vitest's supported way to replace a module for every test file, and the mock wraps the module's own timer functions with the same tracker. Options considered:

| Option | Result |
|---|---|
| Write tracking functions to the module's default object, with `syncBuiltinESMExports()` | rejected: on Bun 1.4.5 named and namespace imports keep the original functions |
| Module mock from the setup file | chosen: covers named, namespace and default imports, with and without the prefix, without changing the runtime's module |
| Install fake timers globally | not tried: would change the timing of every test |

Cancelling through the handle with `close()`, `[Symbol.dispose]()` or `using`, and starting a timeout again with `refresh()`, are seen through non-enumerable own methods on each tracked handle that call the inherited ones. Prototypes are not changed. Trade-offs: the handle methods are own properties of tracked handles, the mock covers only modules that Vitest loads, and a test file's own `vi.mock("node:timers")` replaces it. At the owner's request, promise timers from `node:timers/promises` are tracked through a second module mock. Each caller gets a promise that settles like the runtime's, so rejections are neither swallowed nor added, and the timer is released one event-loop turn after it settles. The [toolchain guide](../toolchain.md#unsupported-paths) lists these paths with evidence. The guard still adds no dependency and does not change application code. Rollback: remove the `vi.mock` call from `apps/web/test/setup.ts` to return to the #39 guard, or remove `setupFiles` as above.

## Follow-up: runtime-loaded timers and tooling direction (issues #59 and #60)

This section was added after acceptance. The text above is unchanged, and the decision stands.

**Tooling direction.** The owner has narrowed the aim. Bun stays the default frontend runtime, package manager and script runner, with proven tools: Vitest with happy-dom, ESLint, `tsc` and svelte-check. Replacing these with Bun-native equivalents is no longer a goal, so the `bun test` revisit condition above is no longer a planned step. Supported configuration of the chosen tools is preferred over runtime-specific workarounds. Node.js remains uninstalled, and nothing switches runtimes automatically.

**Runtime-loaded timers.** [Issue #59](https://github.com/passish/platform/issues/59) records a remaining false pass. A timer from a module that the runtime loads directly, through `createRequire` or as an externalized dependency, is not tracked by the #55 mocks. Its late throw is lost. Bun 1.4.5 offers no supported hook for it: `Bun.plugin` cannot override built-in modules, `module.register` has no effect, and `async_hooks` reports no timers. Changing the runtime's module object or prototypes is excluded. The default guard is therefore unchanged. Eleven regression probes record the gap exactly, beside passing controls, and #59 stays open.

**Draining-forks experiment.** [Issue #60](https://github.com/passish/platform/issues/60) tests an opt-in Vitest pool. It uses Vitest's experimental pool API and lets each fork's event loop empty, within a bound, before its file is reported as finished. With it, all runtime-loaded late throws failed the run with the original error and the right file, and leaks failed within the bound. The suite and the 41 earlier probes kept their results, except that a leaked interval now also reports a leak error. The median overhead was about 50 ms on a 0.7 s suite. It is not adopted: it depends on experimental Vitest APIs and changes behavior, because any handle a test leaves referenced fails the file. Adoption needs review of the [recorded evidence](../toolchain.md#draining-forks-experiment-removed). It does not run in default runs or CI. Rollback: delete `apps/web/test/fork-drain/` and its two scripts.

## Follow-up: draining-forks experiment removed (issue #59)

This section was added after acceptance. The text above is unchanged, and the decision stands. On 2026-12-15 the owner decided against experimental fixes for runtime-loaded timers, including opt-in ones. The draining-forks pool of #60, its scripts and its configuration were removed. No substitute workaround replaces them. Standard Vitest on Bun with the #39 and #55 guards stays, and so do the regression probes.

Two limitations are accepted and documented in the [toolchain guide](../toolchain.md#runtime-loaded-timers). A late throw from a timer in a module that the runtime loads directly, through `require`, `createRequire` or an externalized dependency, is lost. A timer or other handle that such a module leaves running is not detected. [Issue #59](https://github.com/passish/platform/issues/59) stays open as a backlog limitation, and its probes fail if either limitation changes. The experiment's results stay in the toolchain guide as historical evidence. Rollback: restore `apps/web/test/fork-drain/` and its two scripts from #61.

## References

[Bun `--bun` and `run.bun`](https://bun.com/docs/runtime/bunfig) · [Bun 1.4.5 release](https://github.com/oven-sh/bun/releases/tag/bun-v1.4.5) · [happy-dom](https://github.com/capricorn86/happy-dom) · [Vitest environments](https://vitest.dev/guide/environment) · [GitHub runner node runtimes](https://docs.github.com/en/actions/sharing-automations/creating-actions/metadata-syntax-for-github-actions#runs-for-javascript-actions)
