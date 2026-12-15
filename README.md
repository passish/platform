# Passish

Passish is an open-source, self-hosted software quality and product intelligence platform in development. Its design combines autonomous exploration with independent verification, persistent knowledge and historical evidence across unrelated products.

This repository contains the Phase 0 engineering foundation: a FastAPI liveness endpoint, Svelte/Vite shell, independent client workspaces, documentation, tests and a Helm baseline. Product registration, agents, missions, persistence and deployments are not implemented.

## Develop locally

Install Python 3.15.3, uv 0.13.15 and Bun 1.4.5. Bun is the only JavaScript runtime the project needs; Node.js is not required. Run:

```sh
make bootstrap
make check
make infra-check  # requires Helm 3+
make api          # separate terminal; loopback port 8000
make web          # separate terminal; Vite prints its loopback URL
```

`GET /healthz` returns `{"status":"ok"}` and reports process liveness only. No credentials or external services are required. `make docs` serves the documentation locally.

Read [contribution guidance](CONTRIBUTING.md), [architecture](docs/architecture.md), [roadmap](docs/roadmap.md) and [design registers](docs/registers.md). The machine-readable register preserves 18 contexts, 170 opportunity IDs, 8 untested validations, 11 phases and D001–D115, with independent states.

Core: **AGPL-3.0-only**. SDKs and clients: **Apache-2.0**. Documentation: **CC BY 4.0**. See [licensing](docs/licensing.md) for boundaries and publication requirements.
