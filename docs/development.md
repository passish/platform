# Development

Use Python 3.15.3, uv 0.13.15 and Bun 1.4.5. `.python-version`, `.bun-version` and `packageManager` record the development baseline. Bun is the only JavaScript runtime. Node.js is not required. Package scripts start Vite, Vitest, svelte-check, `tsc` and ESLint with `bun --bun`, so a Node.js on `PATH` is never used ([ADR 0025](adr/0025-bun-runtime.md)). When you add a script that starts a CLI with a `node` shebang, use `bun --bun <cli>` too. `uv.lock` and `bun.lock` are committed; installation uses frozen lockfiles. See [toolchain](toolchain.md) for registry evidence, compatibility exceptions and verification limits. Web tests wait for the timers, immediates and promise timers they schedule, through the global functions, the timers module or `timers/promises`, so a timer that throws after the last test of a file fails the run. A few paths are not tracked ([unsupported paths](toolchain.md#unsupported-paths)), notably timers from modules that the runtime loads directly ([#59](https://github.com/passish/platform/issues/59)). After changing the test setup, run `bun run test:timer-probes` in `apps/web` ([late timer guard](toolchain.md#late-timer-guard)). `bun run test:draining-forks` and `bun run test:draining-forks:probes` run the opt-in [draining-forks experiment](toolchain.md#draining-forks-experiment). It is not adopted. Bun is the default runtime and package manager, and Vitest and ESLint stay. Bun-native replacements for them are not a goal ([tooling direction](toolchain.md#demonstrated-quality-tool-coverage)).

```sh
make bootstrap
make check
make infra-check
make audit
```

`make bootstrap` installs all Python workspace members and Bun workspaces and configures local Git hooks for feature branches, instruction parity and commit-message authorship policy. `make check` runs lint/format, ty Python/strict TS typing and Svelte diagnostics, import boundaries, metadata/link/privacy checks, Python and frontend/client tests, web build and strict Zensical build. `make infra-check` lints and renders Helm without contacting a cluster. `make audit` checks locked runtime Python and locked JavaScript dependencies against advisory services; a clean scan is only a point-in-time result.

`make api` serves FastAPI on loopback port 8000, including `/docs` and `/openapi.json`. `make web` serves the Svelte shell on a Vite-selected loopback port. `make docs` serves the documentation locally. The shell does not require the API. No database, model key or container runtime is needed for the explicit Phase 0 foundation mode. For the accepted registry slice, use the [registry configuration, migrations and evidence guide](registry-development.md).

Python workspace members live in `apps/api` and `packages/python-client`; Bun members live in `apps/web` and `packages/ts-client`. Client code is independent and permissively licensed. These are private/unpublished development packages; no registry publication is configured. Add SDK contracts only when an actual extension use case exists.

To reproduce a fresh setup, remove ignored `.venv`, `node_modules` and nested workspace `node_modules`, then run bootstrap and check. Use a disposable checkout if local work must be preserved. Never delete untracked contributor work. CI installs from scratch on Linux; local verification alone does not establish Linux results.

The API Dockerfile builds from the root workspace using the lockfile. Build with `docker build -f apps/api/Dockerfile -t passish-api:dev .`. For a disposable kind cluster, review `deploy/kind.yaml`, create a cluster explicitly, load your built image and render the chart before installing. Phase 0 does not create clusters, run Helm install or deploy anything. Docker build and live Kubernetes behavior must be marked untested until actually executed.

See [official uv workspace guidance](https://docs.astral.sh/uv/concepts/projects/workspaces/) and [Vite documentation](https://vite.dev/guide/) for tool semantics. Supported commands are centralized in Make and reused in CI.

Dependency updates use human-owned feature branches: update the relevant manifest, regenerate `uv.lock` with `uv lock` or `bun.lock` with `bun install --lockfile-only`, review the diff and run checks/audits. Automated bot-authored update PRs are not configured because they would conflict with the repository authorship policy. Workflow actions use explicit reviewed stable release tags, including Pages, and require the same update review. Tags can be moved upstream; lockfiles do not make action or image tags immutable. Checks run only on pull requests and cancel superseded runs for the same workflow and PR; existing check names remain stable. Branch pushes without a PR do not run CI. Pages remains a manual main-branch workflow with its protected environment.

The web workspace integrates the official Skeleton core/Svelte packages and Tailwind Vite plugin following the [Vite/Svelte installation guide](https://www.skeleton.dev/docs/svelte/get-started/installation/vite-svelte). `src/style.css` imports the design system and Cerberus theme and maps semantic app tokens for light/dark surfaces, text, borders and focus. Reusable controls live in `src/ui`; the nine workspace descriptions and shell state remain separate. Skeleton and Tailwind retain their upstream MIT license metadata; no component source or notices are vendored or removed.

See [application shell](ui-shell.md) for UI structure, development-only state fixtures and scoped browser evidence.
