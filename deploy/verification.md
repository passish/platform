# Local installation evidence

Refs [#1](https://github.com/passish/platform/issues/1), O097 / REQ-0097, BC12,
P02, D048 / D063 / D068 / D071, V003. Implementation evidence is independent
of maintainer acceptance and product validation. No product validation is claimed.
This is a partial foundation for [#14](https://github.com/passish/platform/issues/14);
[#15](https://github.com/passish/platform/issues/15) owns backend integration.

Environment date verified as 2026-12-15. Feature branch starts from fetched
`origin/main` at `d96ee4f`; no existing cluster or global configuration was changed.

| Check | Observed result |
|---|---|
| Helm 4.3.3 default lint/render and existing security assertions | Passed `make infra-check` |
| Optional topology, invalid values and runner cleanup | Passed 20 tests through `make infra-check` and `uv run --frozen python -m pytest deploy -q` |
| Frozen Python workspace install | Passed `uv sync --frozen --all-packages` |
| Frozen frontend install | Passed with repository-pinned Bun 1.4.5; ambient Bun 1.3.5 cannot parse this lockfile |
| Full repository check | Passed `make check`, including 37 Python tests, frontend/client checks and tests, web build and strict documentation/site checks |
| Dependency audits | Passed `make audit` with frozen runtime export and pinned Bun |
| API image build through Podman 6.1.4 / server 6.0.2 | Passed with explicit per-build DNS resolver; default and per-build host-network attempts failed resolving `files.pythonhosted.org` for locked wheels |
| Isolated kind cluster creation/readiness/removal | Passed with Podman provider, unique random name, separate temporary kubeconfig and existing node image pin; owned node removed |
| Live application install, upgrade, rollback and teardown | Passed `uv run --frozen python deploy/local.py --build-dns 1.1.1.1`: local API build, both images loaded, clean install, HTTP/SQL checks, log-level upgrade, restored rollback configuration/HTTP, Helm uninstall and owned-cluster deletion |
| Live database positive and negative permissions | Passed runtime SQL connection, rejected runtime public-schema DDL, rejected wrong password, and migration-owner DDL inside a rolled-back synthetic transaction |

The runner's initial image build failed before cluster creation; its uniquely
tagged image and temporary kubeconfig/values/archive directory were cleaned up.
Only ordinary pulled image/build caches can remain; no global prune is performed.
Local diagnostics are curated here rather than publishing raw tool output.

An intermediate combined role/password probe failed and its owned cluster was
removed. The final chart explicitly initializes TCP SCRAM authentication, including
loopback, and the final full lifecycle passed those positive and negative probes.
PostgreSQL is preloaded through the engine so pods need no external image pull.
All owned throwaway clusters were removed; no pre-existing cluster was used.

Backend `/readyz`, real migration execution/revision checks, schema compatibility,
NetworkPolicy enforcement, production persistence/rollback and live environments
remain untested. The API-only default intentionally retains `/healthz` readiness.
