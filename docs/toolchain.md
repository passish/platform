# Toolchain releases and update policy

The release audit used the official registries on 2026-12-14. Keep stable releases, explicit tool/action/image tags and frozen dependency locks. Recheck sources when updating; this table records an audit, not a promise that these versions stay current. Version tags can be moved upstream and are not immutable digests.

| Component | Selected release | Evidence |
|---|---|---|
| Python development/CI/container | 3.15.3 | [Python releases](https://www.python.org/downloads/) |
| Bun runtime, package manager and script runner | 1.4.5 | [Bun release](https://github.com/oven-sh/bun/releases/tag/bun-v1.4.5); latest non-prerelease on 2026-12-15; `SHASUMS256.txt` signature verified against key `F3DCC08A8572C0749B3E18888EAB4D40A7B22B59` |
| uv | 0.13.15 | [uv release](https://github.com/astral-sh/uv/releases/latest) |
| Skeleton core / Svelte components | 5.0.7 / 5.0.7 | [Core registry](https://registry.npmjs.org/@skeletonlabs/skeleton/latest), [Svelte registry](https://registry.npmjs.org/@skeletonlabs/skeleton-svelte/latest) |
| Tailwind CSS / Vite plugin | 4.3.5 / 4.3.5 | [Tailwind registry](https://registry.npmjs.org/tailwindcss/latest), [plugin registry](https://registry.npmjs.org/@tailwindcss/vite/latest) |
| Svelte / TypeScript | 5.61.0 / 7.0.2 | [Svelte registry](https://registry.npmjs.org/svelte/latest), [TypeScript registry](https://registry.npmjs.org/typescript/latest) |
| Svelte Vite plugin / diagnostics | 7.3.3 / 4.8.0 | [Plugin registry](https://registry.npmjs.org/@sveltejs/vite-plugin-svelte/latest), [diagnostics registry](https://registry.npmjs.org/svelte-check/latest) |
| Vite / Vitest / happy-dom | 8.4.3 / 5.1.2 / 21.0.4 | [Vite](https://registry.npmjs.org/vite/latest), [Vitest](https://registry.npmjs.org/vitest/latest), [happy-dom](https://registry.npmjs.org/happy-dom/latest) |
| Testing Library Svelte / jest-dom / axe-core | 5.4.2 / 8.0.0 / 4.14.1 | [Svelte testing](https://registry.npmjs.org/@testing-library/svelte/latest), [matchers](https://registry.npmjs.org/@testing-library/jest-dom/latest), [axe](https://registry.npmjs.org/axe-core/latest) |
| FastAPI / Uvicorn / HTTPX / Hatchling | 0.168.1 / 0.57.0 / 0.29.0 / 1.33.0 | [PyPI](https://pypi.org/); exact dependency resolution in `uv.lock` |
| pytest / Ruff / ty | 9.2.0 / 0.17.7 / 1.4.0 | [ty release](https://pypi.org/project/ty/1.4.0/); ty is the sole active Python checker |
| Zensical / jsonschema / types-jsonschema | 0.1.6 / 4.26.0 / 4.26.0.20261006 | [Zensical release](https://pypi.org/project/zensical/0.1.6/); exact locks committed |
| pip-audit / PyYAML | 2.10.1 / 6.0.4 | [PyPI](https://pypi.org/) |
| Helm | 4.3.3 | [Helm release](https://github.com/helm/helm/releases/latest) |
| kind / published Kubernetes node image | 0.33.0 / 1.37.0 | [kind release and supported images](https://github.com/kubernetes-sigs/kind/releases/tag/v0.33.0) |
| Python container base | 3.15.3-slim-trixie | [Official image tag](https://hub.docker.com/_/python) |
| Hosted Linux runner | ubuntu-26.04 | [Supported runner images](https://github.com/actions/runner-images); explicit OS release instead of a floating runner alias |

Actions use checkout v7.0.1, setup-python v7.1.0, setup-uv v10.4.2, setup-helm v5.1.0, setup-bun v2.2.0, upload-pages-artifact v5.0.0 and deploy-pages v5.0.1, checked against each upstream repository's stable release endpoint. Pages remains manual and is never exercised by PR checks. No workflow installs Node.js. JavaScript actions run on the Node.js runtime that the GitHub runner bundles for actions. That runtime belongs to the CI platform, not the project. The foundation job puts failing `node`, `nodejs`, `npm`, `npx` and `corepack` stubs first on `PATH`. This covers `PATH` lookups only: a project command that looks up `node` gets a stub, not the runner's preinstalled Node.js. Nothing prevents or tests a call to that Node.js by absolute path.

`uv lock --upgrade` and Bun dependency resolution refresh transitive versions within dependency constraints. Python manifests keep the independent client support floor at 3.12 and expand the tested-toolchain ceiling to below 3.16; Ruff and ty continue checking 3.12-compatible source syntax. Running tests on 3.15.3 does not prove execution on every supported interpreter. JavaScript manifests pin direct tooling exactly; `bun.lock` records transitive resolution. npm is superseded by Bun and is not an installed project dependency.

Svelte-check 4.8.0 declares TypeScript peers `^5.0.0 || ^6.0.0 || ^7.1.0`, excluding stable 7.0.2. Bun therefore resolves TypeScript 6.0.3 privately for Svelte diagnostics, the newest stable version satisfying that peer range; do not force an unsupported override or install its 7.1 prerelease. Both JavaScript workspaces also run the explicit TypeScript 7.0.2 compiler, and the web workspace runs Svelte diagnostics in addition. This preserves current stable application tooling and supported component diagnostics. Other transitive packages follow their upstream dependency constraints; refresh them without overriding compatibility ranges.

Kubernetes stable is 1.37.4, but kind 0.33.0 publishes a 1.37.0 image and the `kindest/node:v1.37.4` registry endpoint returns 404. The development cluster example therefore explicitly selects published `kindest/node:v1.37.0`; it is not evidence for 1.37.4 compatibility. kind warns that image tags may move; use its documented digest when an immutable cluster image is required. The application image remains a local build artifact rather than a claimed published release.

Docker builds, cluster creation, deployment, Pages publication, manual screen-reader testing and the optional future infrastructure candidates remain untested. Local lint/render checks do not prove cluster behavior. Do not install proposed future dependencies solely to populate this audit.

## Demonstrated quality-tool coverage

[ADR 0020](adr/0020-quality-tooling.md) records the ty-only and Bun-first policy. `uv run --frozen ty check` checks API, Python client, tests and scripts with all diagnostics as errors and Python 3.12 semantics under the 3.15.3 runtime. Ruff requires annotations in the previously strict source roots; tests/scripts retain inference. ty is not identical to the former checker and no full diagnostic-equivalence claim is made. Boundary and contract tests remain independent checks.

The isolated official Bun 1.4.5 binary supports native formatting for TS and Svelte and native client tests. Its native lint command is unavailable in this binary despite the published documentation; ESLint 10.17.0, eslint-plugin-svelte 3.24.1 and typescript-eslint 8.76.0 provide recommended flat rules for TS and Svelte scripts/templates. Their TypeScript compatibility is below 6.1, so tooling uses 6.0.3 while both workspaces retain strict application TypeScript 7.0.2. Upstream Bun documentation describes a TypeScript 7.1 checker, while this binary rejects `bun check --no-script --version` and `--showConfig`; its exact embedded compiler version/parity is not independently established. Native check rejects representative TS errors, but equivalent coverage with application TypeScript 7.0.2 is not demonstrated; retain strict tsc and Svelte diagnostics without a duplicate mandatory native check. Vitest with happy-dom runs the Svelte component tests on Bun, and native Bun runs the TS client suite. [ADR 0025](adr/0025-bun-runtime.md) records why `bun test` does not replace Vitest. Native formatting is the only frontend formatter. Build runs avoid repeating mandatory type passes.

**Tooling direction.** The owner has set the direction: Bun is the default frontend runtime, package manager and script runner, and proven tools stay. These are Vitest with happy-dom for web tests, ESLint for linting, and `tsc` and svelte-check for types. Replacing them with Bun-native equivalents, such as `bun test` or a native lint or check command, is no longer a goal. Prefer straightforward, supported configuration of these tools. Experimental workarounds are not used, even as opt-in: the owner removed the [draining-forks experiment](#draining-forks-experiment-removed) and accepted the [limitations of #59](#runtime-loaded-timers). Node.js is not installed, and nothing switches runtimes automatically.

Use the pinned Bun release (`.bun-version`), not an older shell binary. Frozen installs and temporary wrong-type/lint/template/format probes verify coverage; remove probes after review. See the PR evidence for actual outcomes. Keep `make check` as the single existing CI path; no extra jobs or duplicate type passes are added.

## Bun-only runtime evidence

[ADR 0025](adr/0025-bun-runtime.md) makes Bun the only installed JavaScript runtime. Each package script that starts a CLI with a `node` shebang runs it with `bun --bun`. All runs below used the verified official Bun 1.4.5 binary (`1.4.5+a7733435c`) on macOS arm64 on 2026-12-15. They are point-in-time results from one host, separate from the Linux CI evidence. The macOS sandbox described next denied every host Node.js by any path. On Linux, the CI guard covers `PATH` lookups only. At `77539ff`, all seven checks on [PR #35](https://github.com/passish/platform/pull/35) passed, and the Foundation job logged no stub calls.

**Isolation.** Each command ran in a fresh clone under `sandbox-exec` with an empty environment. The `PATH` held only the Bun binary, the system directories and a directory of stub `node`, `nodejs`, `npm`, `npx`, `corepack`, `yarn` and `pnpm` binaries. Each stub logs its invocation and exits 97. The sandbox profile allowed execution only of the Bun binary, the stub directory, the checkout and the system directories. It denied reading and executing every Node.js installation on the host. Calling `/opt/homebrew/bin/node` directly failed with "Operation not permitted". Bun used a scratch install cache and a scratch home directory, so nothing global changed. Every run below logged zero stub calls.

**Baseline.** On main (`3c09876`) with official Node 26.15.0, `check`, `test` and `build` all passed: 5 client tests and 47 web tests. Under the sandbox, the same scripts called the `node` stub from `eslint` and `vitest`. jsdom 31.3.0 also fails under `bun --bun`, because Bun's built-in `undici` lacks `interceptors.decompress`.

**Bun only.** These all passed:

- frozen install of 273 packages
- ESLint
- format check
- strict `tsc` for both workspaces
- svelte-check
- 5 client tests and 47 Vitest web tests
- production build

The dev server served the shell and the transformed `main.ts`, `App.svelte` and `style.css`. The Vite process's executable image was the pinned Bun binary, even though `ps` lists it as `node`. Sampling descendant processes during check, test and build found only Bun (directly or through its `node` symlink), `/bin/sh` and TypeScript 7's native `tsc` executable. The production `dist/` was byte-identical to the Node baseline (SHA-256 of all three files).

**Disconnected.** The same sandbox, with outbound network denied except loopback, repeated frozen install from the staged cache, check, test and build. All passed.

**Tooling probes.** Temporary edits were made one at a time and then removed. Each was rejected by the expected tool under Bun:

- wrong types in both workspaces (`tsc`)
- a Svelte script type error and an unknown template identifier (svelte-check)
- `process` in browser `.ts` and `.svelte` files (`tsc` and svelte-check)
- wrong types in a test file and in `vite.config.ts` (`tsconfig.test.json`)
- unused TS variables and `{@html}` in Svelte (ESLint)
- unformatted source (`bun fmt`)
- a build syntax error (Vite)

**Test-runner probes.** Each probe ran on the Node and jsdom baseline, Vitest with happy-dom on Bun, and `bun test` with and without `--isolate`.

| Probe | Node + jsdom | Vitest + happy-dom on Bun | `bun test` | `bun test --isolate` |
|---|---|---|---|---|
| Image without `alt` (axe) | fails as expected | fails as expected | fails as expected | fails as expected |
| Focus on first invalid field removed (DOM event) | fails as expected | fails as expected | fails as expected | fails as expected |
| Svelte compile error | fails as expected | fails as expected | fails as expected | fails as expected |
| `$state` rune removed from store | fails as expected | fails as expected | fails as expected | fails as expected |
| `mockResolvedValueOnce` and spy override misuse | fails as expected | fails as expected | fails as expected | fails as expected |
| `toBeVisible` on hidden elements | fails as expected | fails as expected | fails as expected | fails as expected |
| Unhandled rejection | fails as expected | fails as expected | fails as expected | fails as expected |
| Unawaited failing `resolves` | fails as expected | fails as expected | fails as expected | fails as expected |
| Timer throws after its test finished | fails as expected | fails as expected | **passes (false pass)** | **passes (false pass)** |
| Global state set in one file, checked in another | isolated | isolated | **leaks** | isolated |
| Tests run on Bun | no (Node) | yes | yes | yes |

The first `$state` probe, which removed the rune from the session field, passed under all runners. The existing tests do not detect that change. A probe on the products field fails as expected under all runners.

## `bun test` re-evaluation

[Issue #37](https://github.com/passish/platform/issues/37) re-evaluated whether `bun test` can replace Vitest for the web workspace now that Bun is the only runtime. The outcome: Vitest stays. Test behavior was equivalent, but debugging was not. The candidate stayed on a local branch and is not part of the repository. All runs used the verified official Bun 1.4.5 binary on macOS arm64 on 2026-12-15, with failing `node` and `npm` stubs first on `PATH`. They are local, point-in-time results, separate from CI.

**Candidate.** The 4 web test files moved to `bun:test` with native `mock` and `spyOn`. Spies are kept in variables where Vitest used `vi.mocked`. The client test moved from the `vitest` import to `bun:test`. Two preloads provided the shared integration:

- `@happy-dom/global-registrator` 21.0.4 registers happy-dom with `disableErrorCapturing: true`, the same setting Vitest uses. It must be a separate first preload, because imports are hoisted and Testing Library captures `document` when its module loads.
- A Bun plugin compiles `.svelte` files with `svelte/compiler` (`dev: true`, external CSS, as in Vitest). It strips types from `.svelte.ts` files with `Bun.build` before `compileModule`, and gives each module Vite's test-mode `import.meta.env`.
- jest-dom matchers are registered with `expect.extend`, and their types come from a `bun:test` declaration merge with `bun-types` 1.4.5.
- A global `afterEach` awaits `happyDOM.waitUntilComplete()`. Pending timers are drained, so a late throw fails the run. A leaked interval fails through the hook timeout.

The script needed `bun test --isolate --conditions=browser --conditions=svelte`. Bun 1.4.5 silently ignores `isolate` and `conditions` under `[test]` in `bunfig.toml`, so these must be command-line flags. The conditions repeat what `vite.config.ts` and the Svelte plugin already configure.

**Parity results.**

- **Test cases and assertions.** All 47 web tests had the same names on both runners. Per-test assertion counts matched exactly, 155 in total. Vitest counts came from `expect.getState().assertionCalls`; Bun counts came from its JUnit report. The 5 client tests passed under both imports.
- **Branch mutations.** Every single-line `if (…)` and `{#if …}` condition in `store.svelte.ts`, `client.ts`, `App.svelte`, `RecordForm.svelte`, `RecordList.svelte` and `RegistryPanel.svelte` was negated, one at a time. Of 118 mutants, both runners killed the same 79, and the same 39 survived. The survivors are existing test gaps, not runner differences. They include `{#if import.meta.env.DEV}` in `RegistryPanel.svelte`.
- **Executed lines.** For `client.ts`, `testing/fixture.ts` and `dev/shell-fixtures.ts`, the temporary Vitest istanbul provider and Bun's coverage never disagreed about whether a line ran. Bun instruments more lines, so it lists more uncovered lines. Both map these TypeScript files to source.
- **Negative probes.** 21 probes ran through the package `test` script, alone and in the full suite. Each was a temporary change, removed afterwards. `bun test` exited nonzero wherever Vitest did: axe on visible and DEV-only markup, the focus target, the `hashchange` listener, `toBeVisible`, a Svelte compile error, `$state` removal, the scope-race generation check, mock chain and call assertions, a throwing listener, an unhandled rejection, an unawaited `resolves`, a component timer after unmount, and the timer probes below. Cross-file state stayed isolated on both. `bun test` was stricter in 3 cases, listed below.

**Late timer probes.**

| Probe | Vitest + happy-dom on Bun, before #39 | Vitest + happy-dom on Bun, with the [timer guard](#late-timer-guard) | Candidate `bun test` |
|---|---|---|---|
| Original PR #35 probe: a 5 ms timer throws while the next test in the file waits 30 ms | fails as expected | fails as expected | fails as expected |
| Timer throws 0 ms after the last test in a file | fails as expected | fails as expected | fails as expected |
| Timer throws 50 ms or 1 s after the last test in a file | **passes (false pass)** | fails as expected | fails as expected |
| Interval left running after a test | passes | fails (hook timeout) | fails (hook timeout) |
| Timers complete after the last test, then nothing throws | passes | passes | not run |
| Timers cleared before they fire | passes | passes | not run |

The PR #35 experiment reported a false pass for the original probe under `bun test`. That came from happy-dom's default error capturing: the error was printed, but the run exited 0. With `disableErrorCapturing: true`, the original probe fails even without the drain guard. The drain guard closes a different gap: timers that fire after the last test of a file. Vitest had that gap at the time. Adding the same `afterEach` drain to Vitest does not close it, because Vitest's happy-dom environment leaves the native timers in place. [Issue #39](https://github.com/passish/platform/issues/39) tracked it, and the [late timer guard](#late-timer-guard) closes it.

**Blockers.**

1. **Source locations.** Bun 1.4.5 does not apply source maps returned by a plugin's `onLoad`. Three forms were tried: an inline data URL with the `js` loader, an inline data URL with the `ts` loader, and an external map file. The maps came from Svelte, which also composed the `Bun.build` map for `.svelte.ts` files. A throw injected at `ThemeSwitch.svelte` line 8 was reported at line 19 by `bun test` and at line 8 by Vitest. A throw at `store.svelte.ts` line 94 was reported at line 207 by `bun test` and at line 94 by Vitest. Test-file locations were correct on both. Coverage for `.svelte` and `.svelte.ts` files has the same offset.
2. **Coverage instrument.** Bun reports function and line coverage only. It has no branch coverage, and its Svelte line numbers refer to generated code. The paired mutations above compensate for this in the evaluation, but not for everyday diagnostics. CI collects no coverage on either runner.
3. **Types.** `bun-types` adds a `preconnect` member to `typeof fetch`. The test program type-checks browser source together with the tests. So existing source typed as `typeof fetch` fails there, including the `RegistryClient` default fetcher and the wire fixture. Making it pass would mean changing source types only to suit the test runner. Excluding source from the test program would weaken type coverage.
4. **Duplication.** The plugin re-creates Svelte compilation, TypeScript stripping, resolution conditions and `import.meta.env` outside Vite. Vitest uses the same Vite pipeline as the build.

**Next steps.** Re-run this evaluation when Bun applies plugin-provided source maps to stack traces and coverage, and when the test program can type-check browser source without Bun globals. Keep the preloads minimal. If the evaluation is repeated, rerun the probe table, the 118-mutant comparison and the assertion counts.

## Late timer guard

[Issue #39](https://github.com/passish/platform/issues/39): with Vitest 5.1.2 and happy-dom 21.0.4 on Bun 1.4.5, a timer that threw 50 ms or 1 s after the last test of a file was never reported, and both `bun run test` at the root and in `apps/web` exited 0. Vitest's happy-dom environment copies the window's properties onto the global object, but not the timer functions, which already exist there. So tests use the runtime's native timers, which happy-dom does not track. The file's worker can finish before such a timer fires, and the throw never happens.

**Fix.** `apps/web/test/setup.ts` is a Vitest setup file. It wraps the timer functions with the tracker in `test/timers.ts` and adds an `afterAll` hook that waits until no tracked timer is pending. Since [issue #55](https://github.com/passish/platform/issues/55), the tracked functions are `setTimeout`, `setInterval` and `setImmediate` with their clear functions, both on the global object and as imported from the timers module ([imported timers and immediates](#imported-timers-and-immediates)). A timeout or immediate stays pending until its callback has returned or thrown, so a timer that schedules another keeps the hook waiting. An interval stays pending until it is cleared. There are no delays, no output parsing and no changes to application code.

- A throw from a late timer now happens while the hook waits. Vitest reports it as an unhandled error, names the error and the file it came from, and exits 1.
- A leaked interval, or any timer that never settles, now fails the file through the 10 s hook timeout instead of passing. The run does not hang.
- A file that leaves a long timer pending now waits for it. For the existing 47 tests, the median Vitest duration over five local runs was 1.7 s with the guard and 1.5 s without it. Single runs varied between 1.3 s and 4.3 s.
- Setup files run after Vitest has stored its own copies of the timers, so Vitest's test and hook timeouts still use the native functions.

**Options that did not work.**

| Option | Result |
|---|---|
| `afterEach` awaiting `happyDOM.waitUntilComplete()`, as reported in #37 and #39 | false pass: happy-dom does not track the native timers |
| `vmThreads` or `vmForks` pool, where the happy-dom window is the global object | false pass: Vitest's environment teardown aborts happy-dom's pending timers |
| VM pool plus an `afterAll` drain with `happyDOM.waitUntilComplete()` | every file failed with a hook timeout, including files with no timers |
| Custom environment that puts happy-dom's timers on the global object | every file failed with a hook timeout: Vitest stores its timers after environment setup, so the hook waited for its own timeout timer |

Two further options were not tried. `detectAsyncLeaks` reports where a leaked resource was created, not the error its callback throws, and relies on `async_hooks`. Global fake timers would change the timing of every test.

**Limits.** At #39, only the four global timer functions were tracked. [Issue #55](https://github.com/passish/platform/issues/55) added `setImmediate` and the timers module. The remaining limits are listed under [unsupported paths](#unsupported-paths). happy-dom's own `requestAnimationFrame` and fetch tasks are unchanged.

**Coverage.** `test/timers.test.ts` runs in the normal suite and checks the tracker with a manual scheduler: settling, cancellation, chained timeouts, a throwing callback, intervals, unknown handles and string callbacks. Five mutants of the tracker were each killed by it: releasing an interval after its first run, clearing without releasing, releasing before the callback runs, swallowing callback errors, and not tracking timers. Coverage added for #55 is described [below](#imported-timers-and-immediates).

The end-to-end probes live in `apps/web/test/timer-probes/`. Their names end in `.probe.ts`, so the normal run and CI never collect them. Run them on demand with the pinned Bun:

```sh
cd apps/web
bun run test:timer-probes
```

The script runs each probe through the Vitest Node API with the web configuration and a 2 s hook timeout, checks the expected outcome and exits 1 on any mismatch.

| Probe | Expected and observed with the guard | Observed without the setup file |
|---|---|---|
| Timer throws 0 ms after the last test | one `late timer probe` error | one `late timer probe` error |
| Timer throws 50 ms after the last test | one `late timer probe` error | **no error, passes** |
| Timer throws 1 s after the last test | one `late timer probe` error | **no error, passes** |
| Timer throws during the following test | one `late timer probe` error | one `late timer probe` error |
| Timers complete after the last test | passes | passes |
| Timers cleared before they fire, including a 1 h timeout | passes | passes |
| Interval left running | file fails (hook timeout) | **passes** |
| Late throw in one of three files run together | one error, attributed to the throwing file; the other two pass | **no error** |

The same 0 ms, 50 ms, 1 s and following-test probes were also run as a temporary `src/probe-late.test.ts` through `bun run test` at the root and `bun run test src/probe-late.test.ts` in `apps/web`. Before the guard, the 50 ms and 1 s probes exited 0 in both commands. With it, all four exited 1 and printed `Error: late timer probe`, attributed to the probe file with its source line. A test using `vi.useFakeTimers()` followed by a real 5 ms timer still passed. All runs used the verified official Bun 1.4.5 binary on macOS arm64 on 2026-12-15, with failing `node`, `npm` and `npx` stubs first on `PATH`. They are local results, separate from CI.

### Imported timers and immediates

[Issue #55](https://github.com/passish/platform/issues/55): after #39, the guard still missed timers that tests schedule through the timers module and chains of immediates. With Vitest 5.1.2 and happy-dom 21.0.4 on Bun 1.4.5 at `8970e8f`, the probes below exited 0 through both `bun run test` at the root and `bun run test <file>` in `apps/web`. Clearing a global timer with the imported `clearTimeout` made the file fail through the hook timeout, because the guard never saw the clear.

On Bun, `import { setTimeout } from "node:timers"` initially gives the same function as the global, but the binding is fixed when the module loads. Replacing the global later does not change it, and neither does writing to the module's default object, even after `syncBuiltinESMExports()` from `node:module`. That only reaches `require` and the default object.

**Fix.** The setup file also registers `vi.mock("node:timers")`. A module mock in a setup file applies to every test file. The factory takes the actual module through `importActual` and returns a copy in which `setTimeout`, `setInterval`, `setImmediate` and their clear functions, on the namespace and on the default export, are wrapped by the same tracker as the global ones. Vitest resolves `timers` without the prefix to the same mock. Its `promises` property is replaced by tracked [promise timers](#promise-timers). Everything else in the module is passed through. The runtime's own module object is not changed.

- All wrappers share one pending set, so a timer is released by whichever clear function cancels it, global or imported. A clear with the numeric id that the runtime's timer objects convert to also releases the timer.
- Handles, callback arguments and return values are those of the runtime.
- The module wrappers wrap the module's own functions, not the global ones. `vi.useFakeTimers()` still fakes only the global functions, as before #55, and a fake timer that never fires does not keep the file waiting.
- Vitest stores its own timers, including `setImmediate`, before setup files run, so its test and hook timeouts are not tracked.
- Each test file runs the setup file again with a new tracker, so a late throw is attributed to its own file.
- A timer can be cancelled through its handle with `close()` (timeouts and intervals) or `[Symbol.dispose]()`, which `using` calls (timeouts, intervals and immediates). On Bun 1.4.5 these methods are on the shared `Timeout` and `Immediate` prototypes, and `[Symbol.dispose]` does not call `close`. A timeout that has already run starts again on `refresh()`, unless it was cancelled by any of these paths or a clear function. So that the guard sees these calls, each tracked handle gets non-enumerable own `close`, `[Symbol.dispose]` and `refresh` methods. Each calls the inherited method with the same receiver and arguments and returns its result, then releases, marks as cancelled or tracks the timer again. The handle stays the same object, its enumerable keys and method names are unchanged, no prototype is changed and handles from untracked functions are left alone. Before this, `close()` made the file fail through the hook timeout, and a throw after `refresh()` was lost. A timeout that calls `refresh()` from its own callback runs again on Bun 1.4.5, so it stays pending after that callback returns. The map from numeric ids to handles, used for clears by numeric id, holds handles through `WeakRef`: an entry is removed when its timer is cancelled or, through a `FinalizationRegistry`, when its handle is collected. A numeric id of a timer that has run or been cancelled never releases a different timer; Bun 1.4.5 did not reuse an id in 2,000 consecutive timers. Weak retention is by design and not covered by a deterministic test: a garbage-collection test passed 14 of 15 runs and was not kept.

### Unsupported paths

These paths remain untracked. A late throw from them can still be lost. The probe marked as a known gap records one of them, and the table says which effects were observed. Promise timers were listed here until they were tracked under #55, see [promise timers](#promise-timers).

| Path | Why it is untracked | Effect |
|---|---|---|
| Modules that the runtime loads directly rather than Vitest, such as `require("node:timers")`, `createRequire` and externalized dependencies | they get the runtime's own module, which the mock does not change, and Bun 1.4.5 offers no supported hook for them | late throw and leaked interval lost (probes for all four `createRequire` specifiers and an externalized ESM and CommonJS dependency, [issue #59](#runtime-loaded-timers)) |
| A test file's own `vi.mock("node:timers")`, or `vi.importActual("node:timers")` | the later mock replaces the setup mock; `importActual` returns the actual module | untracked for that file (from Vitest's mock ordering; not probed) |
| Copies of the global functions taken before the setup file ran | they keep the native functions | untracked |
| Timers scheduled from a promise that is still pending when the hook starts, for example after an unawaited dynamic `import()` | nothing is pending when the hook checks | late throw lost for an unawaited dynamic `import()` (observed once, not a kept probe) |
| String callbacks | passed through untracked | untracked |
| Calling a prototype method directly, such as `Object.getPrototypeOf(timeout).close.call(timeout)` | it bypasses the handle's own method | expected to fail the file through the hook timeout, a false failure (not probed) |

### Runtime-loaded timers

[Issue #59](https://github.com/passish/platform/issues/59) stays open as a backlog limitation: a timer from a module that the runtime loads directly can still cause a false pass.

**Decision and accepted limitations.** On 2026-12-15 the owner decided not to work around this, with no experimental fix, including an opt-in one, and removed the [draining-forks experiment](#draining-forks-experiment-removed). Standard Vitest on Bun with the #39 and #55 guards stays. Two limitations remain:

1. **Late throws are lost.** A timer from a module that the runtime loads directly can throw after the last test of its file. Examples are `require` or `createRequire` of `node:timers`, `timers`, `node:timers/promises` or `timers/promises`, and an externalized dependency that uses its timers module. The run exits 0.
2. **Leaks are not detected.** A timer or other handle that such a module leaves running, such as an interval, does not fail its file.

In tests, schedule timers through the global functions or a static or dynamic `import` of the timers modules, which the guard tracks. A dependency that uses the global functions is tracked too. The regression probes below fail if either limitation changes.

All results below are from Vitest 5.1.2, happy-dom 21.0.4 and the verified official Bun 1.4.5 (`1.4.5+a7733435c`) on macOS arm64 on 2026-12-15, with failing `node`, `npm`, `npx` and `corepack` stubs first on `PATH`. They are local results, separate from CI.

**Observed gap.** A temporary `src` test scheduled a throw 50 ms after its last test. The test got timers in one of three ways: through `createRequire(import.meta.url)` for each of `node:timers`, `timers`, `node:timers/promises` and `timers/promises`, or from a test dependency that Vitest externalizes, as ESM that imports `node:timers` or as CommonJS that requires it. Each exited 0 through both `bun run test` at the root and `bun run test <file>` in `apps/web`. That was true at `9b25a79` and is still true with this change. An interval left running through `createRequire` also exited 0.

**Passing controls.** The same externalized dependency's calls to the global `setTimeout` exited 1 through both commands, with `Error: late temp probe` and the file and source line. Runtime-loaded timers that complete or are cancelled after the last test exited 0.

**Why the guard cannot intercept them.** Each of these was tried on Bun 1.4.5 in a scratch directory:

| Hook | Result |
|---|---|
| `Bun.plugin` with `module("node:timers")` | refused: `module() cannot be used to override builtin module` |
| `Bun.plugin` with `onResolve` for `timers` | never called for `require("node:timers")` |
| `module.register` / `module.registerHooks` | accepted with no effect / absent |
| `async_hooks.createHook`, `process.getActiveResourcesInfo()` | no timer resources reported, so Vitest's `detectAsyncLeaks` option cannot see them |
| Writing to the runtime's `node:timers` module object or the `Timeout` prototype | not done: runtime and prototype mutation are excluded, and it would not reach named ESM bindings |
| `server.deps.inline` for the dependency | not done: moves only that dependency under the mock, and does not cover `createRequire` |

Vitest stops each fork with SIGTERM once its file has finished, so a timer that nothing tracks never runs.

**Regression probes.** `bun run test:timer-probes` now runs 52 probes: the 41 earlier ones and 11 for #59. A probe marked as a known gap passes only while the gap behaves exactly as recorded: no error, and the file passes. If the gap closes, the probe fails and this section needs updating. The fixture in `apps/web/test/timer-probes/external/` is externalized through Vitest's supported `test.server.deps.external` option, scoped to that folder. Each probe checks that the fixture bypassed Vitest: its `node:timers` function is not the setup file's mock, and the CommonJS form is in the runtime's `require` cache. With the option removed, 4 probes fail on those checks.

| Probe | Default configuration | [Draining forks](#draining-forks-experiment-removed) (removed, historical) |
|---|---|---|
| `createRequire` of `node:timers`, `timers`, `node:timers/promises` or `timers/promises`, throw 50 ms after the last test (4 probes) | **no error, passes: known gap** | one `late require probe` error |
| The earlier `createRequire("node:timers")` probe | **passes: known gap** | one error |
| Externalized ESM or CommonJS dependency, throw through its timers module (2 probes) | **passes: known gap** | one `late external probe` error |
| Externalized ESM or CommonJS dependency, throw through the global `setTimeout` (2 probes) | one error | one error |
| Interval left running through `createRequire` | **passes: known gap** | one leak error, attributed to the file |
| Runtime-loaded timeouts, intervals, immediates and promise timers that complete or are cancelled | passes | passes |
| Runtime-loaded late throw in one of three files run together | **no error: known gap** | one error, attributed to the throwing file |

### Draining-forks experiment (removed)

[Issue #60](https://github.com/passish/platform/issues/60) was a bounded experiment, merged in #61 as opt-in and never used by default runs or CI. By the owner's decision above, its pool, scripts and configuration were removed. The record below is kept as historical evidence. It describes code that no longer exists. `apps/web/test/fork-drain/` held a Vitest pool built on the experimental `PoolRunnerInitializer` and `ForksPoolWorker` API and the public `vitest/worker` entry. It is Vitest's `forks` pool with its own fork entry. After the tests of a file, and before the fork reports the file as finished, the entry unreferences its IPC channel and waits for the runtime's `beforeExit` event, which fires once nothing else keeps the event loop busy. Then it references the channel again and reports as usual. A late throw therefore happens while the file is still running, and Vitest reports it as an unhandled error, with the file, through its normal path. If the loop does not empty within the bound, 5 s by default, the file fails with a leak error attributed to it. The bound is a timer taken before the setup file wraps the globals, and it is unreferenced. Each fork runs one file: the entry refuses a shared worker, such as with `--no-isolate`. Nothing is parsed from output, and nothing in the runtime is changed.

- **Both commands.** The temporary `src` test was also run through `bun run test:draining-forks <file>` in `apps/web` and `bun run --filter @passish/web test:draining-forks` at the root. All four `createRequire` forms and both externalized forms exited 1 with `Error: late temp probe` and the file and source line. The global forms still exited 1. The leaked interval exited 1 after about 5 s, naming the file. The settled control exited 0.
- **Probes.** All 52 matched their draining expectations. The 41 earlier probes kept their results, including fake timers, cancellation, refresh, promise timers and cross-file attribution. The one exception is the three leaked-interval probes, which now also report the leak error (see the behavior changes below).
- **Web suite.** All 84 tests passed, the same as with the default pool. Over five runs each, the median Vitest duration was 721 ms by default and 769 ms with draining forks.
- **Negative controls.** Each mutant was run against the probes and killed: not waiting for the drain (12 probes failed), keeping the IPC channel referenced (48 failed, every file hit the bound), and dropping the leak's file attribution (4 failed).

Behavior changes it would have brought:

- Any handle a test leaves referenced, not only a timer, now fails its file after the bound. Examples are an open server or socket.
- A tracked interval left running fails twice: through the hook timeout, as before, and then through the leak error.
- Late errors are reported even when they come from code that no test awaited, which is the purpose. Existing suites may surface errors that were hidden before.
- Each file can take up to the bound longer when something stays pending, plus the time its last timers need.
- The pool depends on APIs that Vitest marks experimental. A Vitest upgrade may change them, so recheck with the probes on every upgrade.

These results applied to the versions above on macOS arm64 only.

### Probes for #55

The probes are in `apps/web/test/timer-probes/` and run with `bun run test:timer-probes`, as above. Each import form has its own file, so another tracked timer in the same file cannot hide a missed one.

| Probe | Expected and observed with this change | Observed at `8970e8f` (#39 guard only), or at `575c7e7` for the two handle probes |
|---|---|---|
| Imported named `setTimeout` throws 50 ms after the last test | one `late timer probe` error | **no error, passes** |
| Namespace import, `* as timers` | one error | **passes** |
| Default import | one error | **passes** |
| Named import from `timers` without the prefix | one error | **passes** |
| Default import from `timers` without the prefix | one error | **passes** |
| Imported 1 s timer | one error | **passes** |
| Imported interval throws on its third run, after the last test | one `late interval probe` error | **passes** |
| Chain of 20,000 global immediates throws on the last hop | one `late immediate probe` error | **passes** |
| The same chain through the imported `setImmediate` | one error | **passes** |
| Imported and global timers cleared through each other's clear functions and by numeric id, callback arguments, handles, fake timers and nested timers that complete after the last test | passes | **file fails (hook timeout)** |
| Imported interval left running | file fails (hook timeout) | **passes** |
| Imported late throw in one of three files run together | one error, attributed to the throwing file | **no error**, and the settled probe fails (hook timeout) |
| Long global and imported timeouts, intervals and immediates cancelled with `close()`, `[Symbol.dispose]()` and `using`, then cleared and refreshed again | passes | **file fails (hook timeout)** |
| Imported timeout started again with `refresh()` after it ran, throws after the last test | one `late refresh probe` error | **no error, passes** |
| Timeout calls `refresh()` in its own callback and throws on its second run, after the last test | one `late refresh probe` error | **no error, passes** at `960a498` |
| `createRequire("node:timers")` timer throws after the last test | passes: known gap | passes |

The eight #39 probes kept the results in the table above. The immediate chain needs no delay: on the last hop it throws, which with 20,000 hops is after the worker would otherwise have finished. Shorter chains of three hops were already reported before #55.

Each probe was also run as a temporary `src` test through `bun run test` at the root and `bun run test <file>` in `apps/web`. At `8970e8f`, every late-throw probe and the leaked interval exited 0 in both commands. With this change, every late-throw probe exited 1 and printed the error with the probe file and source line. The leaked interval exited 1 with `Hook timed out in 10000ms` after about 10 s, and the cancellation and settled probes exited 0. Without temporary files, the root command passed all 61 web tests. Over five runs, the median Vitest duration was 1.1 s.

The two handle probes were also run as temporary `src` tests through both commands. At `575c7e7`, the cancellation probe exited 1 through the hook timeout and the refresh probe exited 0. With handle tracking, the cancellation probe exited 0 and the refresh probe exited 1 with `Error: late refresh probe` and its file and line. The 50 ms, 1 s, imported, immediate and interval late-throw probes still exited 1, both leaked-interval probes still failed, and the cancelled and settled probes exited 0. The root command passed all 72 web tests.

The unit tests also cover cancellation through the handle for each timer kind, idempotence across every cancel path, receiver, arguments and return values, `refresh()` after a run and after each cancel path, and handle isolation. Ten mutants of the handle methods were each killed: not wrapping each of the three methods, ignoring the cancelled mark on refresh, clear functions not marking cancellation, dropping the result, the receiver or the arguments, enumerable methods and changed names.

`test/timers.test.ts` adds checks for immediates, numeric-id clears, unchanged handles, a pending set shared between two wrapped sources and wrapping without changing the source. Nine further mutants were each killed by the unit tests: no numeric-id lookup, treating immediates as repeating, not wrapping `setImmediate` or `clearImmediate`, releasing before the callback, dropping callback arguments, not calling the runtime's clear function, copying other properties and resetting the pending set on each wrap. Two mutants of the setup file were checked with the probes. Not wrapping the default export failed both default-import probes. Removing a separate `vi.mock("timers")` changed nothing, because Vitest resolves both names to one mock, so that line is not kept.

### Promise timers

At the owner's request, #55 also covers `node:timers/promises`. Before, a late throw after one of its timers was lost and the run exited 0. The setup file registers `vi.mock("node:timers/promises")`, which Vitest also applies to `timers/promises`, and replaces the `promises` property of the `node:timers` mock. Named, namespace and default imports are covered, and so are `timers.promises` and the default export's `promises`. The tracker's `wrapPromises` wraps `setTimeout`, `setImmediate`, `setInterval` and `scheduler.wait` and `scheduler.yield`. Other properties are copied unchanged, and scheduler methods keep their receiver.

- A `setTimeout`, `setImmediate`, `scheduler.wait` or `scheduler.yield` promise is pending until it settles. The caller gets a promise that resolves with the same value or rejects with the same error. The runtime's promise is handled only by the tracker. The caller's promise is left as it is, so an abort rejection that the caller does not handle is still reported, and one it handles is not. A call that throws when it starts is not tracked.
- The `setInterval` iterator starts its interval when it is created, as on Bun 1.4.5, and is pending until `next()` reports done, `return()` is called (including by `break` in `for await`), or a call rejects, for example after an abort. Bun 1.4.5 resolves `return()` with an empty object, so `return()` releases the iterator whatever it resolves with. Its methods run only when the caller calls them, so iteration stays lazy. An iterator that is never finished fails the file through the hook timeout, like a leaked interval.
- A settled promise timer is released one event-loop turn later, through the runtime's own `setImmediate`, captured before it is wrapped. By then a rejection from code that ran after the promise settled, in a `.then` handler or after an `await`, has been reported, and a timer that code schedules is already tracked. Without this, a chain of awaited immediates let the pending set reach zero between hops: with a direct release, or one deferred by a microtask, the immediate and `scheduler.yield` chain probes lost their throws. This is a turn of the event loop, not a delay.
- No global or `Promise` method is changed. Fake timers still fake only the global functions, and promise timers keep using real time under them, as before.

The promise probes are run by `bun run test:timer-probes`. `promise-forms.probe.ts` runs once for each form, chosen through Vitest's `provide` and `inject`, so another tracked timer cannot hide a missed one.

| Promise probe | Expected and observed with this change | Observed at `6702196` |
|---|---|---|
| `setTimeout(50).then` throws, from a named import | one `late promise probe` error | **no error, passes** |
| Throw after `await setTimeout(50)` in an unawaited async function | one error | **passes** |
| 1 s timer, namespace import, default import, `timers/promises` named and default, `timers.promises` and the default export's `promises` | one error each | **passes** |
| Chain of 20,000 awaited `setImmediate` and `scheduler.yield` promises, then a throw | one error each | **passes** |
| `for await` over `setInterval(20)` throws on the third tick | one error | **passes** |
| `scheduler.wait(50).then` throws | one error | **passes** |
| Values, handled abort rejections, `break`, `return()` and abort of interval iterators, fake timers, nested promise timers after the last test | passes | passes |
| Abort rejection that nothing handles | one `The operation was aborted` error | the same error |
| Interval iterator never finished | file fails (hook timeout) | **passes** |
| Promise late throw in one of three files run together | one error, attributed to the throwing file | **no error** |

Each of the 13 forms was also run as a temporary `src` test through `bun run test` at the root and `bun run test <file>` in `apps/web`. With this change, all exited 1 and printed `Error: late promise probe` with the file and line. At `6702196`, all exited 0 through the targeted command. An unhandled abort rejection exited 1 with `AbortError` both before and after. All 41 probes passed, and the earlier timer, immediate, handle and leaked-interval controls kept their results.

Seven unit tests cover values, rejections that reach the caller with the original error, calls that throw when they start, scheduler receivers and copies, lazy interval iteration, release on done, `return()`, rejection and `break`. Eleven mutants of the promise wrapping were each killed: returning rejections as values, dropping values, releasing without the deferred turn, never releasing, tracking before the call starts, ignoring `done`, ignoring `return()`, keeping a rejected iterator, losing the scheduler receiver, not copying the scheduler and calling `next()` eagerly. Four setup mutants were each killed by the probes: releasing directly, releasing after a microtask, not wrapping `timers.promises` and not wrapping the default export of `timers/promises`.

All runs used the official Bun 1.4.5 binary (`1.4.5+a7733435c`) on macOS arm64 on 2026-12-15. The binary was checked against the release's `SHASUMS256.txt`, clearsigned with key `F3DCC08A8572C0749B3E18888EAB4D40A7B22B59`. Failing `node`, `nodejs`, `npm`, `npx` and `corepack` stubs were first on `PATH`. These are local results, separate from CI. CI does not run the probes.
