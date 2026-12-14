# Development

Use Python 3.12, uv, Node.js 24 and npm. `.python-version` and `.node-version` record the supported development baseline. `uv.lock` and `package-lock.json` are committed; installation uses frozen lockfiles. Tool releases are not claimed to be the newest.

```sh
make bootstrap
make check
make infra-check
make audit
```

`make bootstrap` installs all Python workspace members and npm workspaces and configures local Git hooks for feature branches, instruction parity and commit-message authorship policy. `make check` runs lint/format, strict Python/TS typing, import boundaries, metadata/link/privacy checks, Python and frontend/client tests, web build and strict MkDocs build. `make infra-check` lints and renders Helm without contacting a cluster. `make audit` checks locked runtime Python and npm dependencies against advisory services; a clean scan is only a point-in-time result.

`make api` serves FastAPI on loopback port 8000, including `/docs` and `/openapi.json`. `make web` serves the React shell on a Vite-selected loopback port. `make docs` serves the documentation locally. The shell does not require the API. No database, model key or container runtime is needed for Phase 0.

Python workspace members live in `apps/api` and `packages/python-client`; npm members live in `apps/web` and `packages/ts-client`. Client code is independent and permissively licensed. These are private/unpublished development packages; no registry publication is configured. Add SDK contracts only when an actual extension use case exists.

To reproduce a fresh setup, remove ignored `.venv`, `node_modules` and nested workspace `node_modules`, then run bootstrap and check. Use a disposable checkout if local work must be preserved. Never delete untracked contributor work. CI installs from scratch on Linux; local verification alone does not establish Linux results.

The API Dockerfile builds from the root workspace using the lockfile. Build with `docker build -f apps/api/Dockerfile -t passish-api:dev .`. For a disposable kind cluster, review `deploy/kind.yaml`, create a cluster explicitly, load your built image and render the chart before installing. Phase 0 does not create clusters, run Helm install or deploy anything. Docker build and live Kubernetes behavior must be marked untested until actually executed.

See [official uv workspace guidance](https://docs.astral.sh/uv/concepts/projects/workspaces/) and [Vite documentation](https://vite.dev/guide/) for tool semantics. Supported commands are centralized in Make and reused in CI.

Dependency updates use human-owned feature branches: update the relevant manifest, regenerate `uv.lock` with `uv lock` or `package-lock.json` with `npm install --package-lock-only`, review the diff and run checks/audits. Automated bot-authored update PRs are not configured because they would conflict with the repository authorship policy. Workflow actions are pinned to reviewed commit SHAs and require the same update review.
