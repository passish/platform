# V002 Dapr Workflow prototype

An isolated, disposable prototype for validation V002 (durable orchestration). It is
not part of the Passish product, and nothing in `apps/` or `packages/` imports it.
For the protocol, results, artifact versions, licenses and limitations, see
[docs/dapr-v002.md](../../docs/dapr-v002.md).

| Path | Purpose |
|---|---|
| `src/v002dapr/` | Workflow, activities, operation ledger adapter, recovery policy and control CLI |
| `target/` | Independent synthetic shop and booking target service |
| `sql/` | Target, ledger and database initialisation schemas |
| `components/` | Dapr PostgreSQL v2 workflow state store (synthetic local-only credentials) |
| `images/` | Container definitions and the hash-locked runtime requirements |
| `harness/run.py` | Host harness: staging, scenarios, fault injection, evidence and cleanup |
| `tests/` | Unit tests for the recovery policy |
| `evidence/` | Raw, sanitized evidence from recorded runs |

The host needs Podman and Python 3. `uv` is needed only for the unit tests.

```sh
cd experiments/v002-dapr
python3 harness/run.py stage            # online: pull pinned images, build local images
python3 harness/run.py run              # offline: every scenario on an --internal network
python3 harness/run.py run --only control-shop crash-after-commit-shop
python3 harness/run.py down             # remove everything labelled v002dapr.run
uv run --frozen pytest                  # recovery-policy unit tests
```

`run` removes all of its labelled resources on exit, including after failures, unless
you pass `--keep`.
