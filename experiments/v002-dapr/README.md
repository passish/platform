# V002 Dapr Workflow prototype

An isolated, disposable prototype for validation V002 (durable orchestration). It is
not part of the Passish product, and nothing in `apps/` or `packages/` imports it.
For the protocol, baseline results, artifact versions, licenses and limitations, see
[docs/dapr-v002.md](../../docs/dapr-v002.md).

| Path | Purpose |
|---|---|
| `src/v002dapr/` | Workflow, activities, operation ledger adapter, recovery policy, reconciler and control CLI |
| `target/` | Independent synthetic shop and booking target service |
| `sql/` | Target, ledger and database initialisation schemas |
| `components/` | Dapr PostgreSQL v2 workflow state store (synthetic local-only credentials) |
| `images/` | Container definitions, hash-locked runtime requirements and the SDK probe |
| `harness/run.py` | Host harness: staging, scenarios, fault injection and evidence |
| `harness/resources.py` | Run-scoped resource ownership, preflight and teardown |
| `harness/isolation_selftest.py` | Real-Podman regression for preserving foreign resources |
| `tests/` | Unit tests for the recovery policy and scoped teardown |
| `evidence/` | Raw, sanitized evidence from recorded runs |

The host needs Podman and Python 3. `uv` is needed only for the unit tests.

## Commands

```sh
cd experiments/v002-dapr
python3 harness/run.py stage                     # online: pull pinned images, build local images
python3 harness/run.py run                       # offline: every baseline scenario, new run ID
python3 harness/run.py run --suite settlement    # offline: settlement suite (see below)
python3 harness/run.py run --only control-shop crash-after-commit-shop
python3 harness/run.py run --keep                # leave this run's resources for inspection
python3 harness/run.py inventory --run-id RUN_ID # read-only listing for one run
python3 harness/run.py down --run-id RUN_ID      # remove exactly one run's resources
python3 harness/isolation_selftest.py            # foreign-resource preservation regression
uv run --frozen pytest
```

The experiment suite includes four harness SQL checks. They use a temporary,
socket-only PostgreSQL cluster and skip when server binaries are unavailable.
Set `V002_PG_BIN` to the directory containing `initdb`, `pg_ctl` and `psql` if
automatic discovery fails. Run `uv run --frozen pytest -rs` to check for skips.

## Resource ownership and cleanup (revised after the baseline)

The baseline harness (commit `886ae80`) called `down()` at start-up and in `finally`.
That function removed **every** pod, container, volume and network carrying the
`v002dapr.run` label, whatever the value, using fixed names such as
`v002dapr-statedb`. A concurrent run, or resources someone else had labelled, could
have been deleted. No such loss happened in the recorded runs, but the risk was real.
The revised harness changes this as follows:

- **Ownership needs two things.** A resource belongs to a run only if its label is
  exactly `v002dapr.run=<run-id>` **and** its name starts with `v002dapr-<run-id>-`.
  Run IDs must match `r<8 digits><4 hex>`, and names are passed as argument vectors,
  never through a shell. In-network DNS names are unchanged: each service keeps a
  `v002dapr-<service>` alias on its own run-scoped network, so the components, DSNs
  and target URL did not change.
- **There is no start-up cleanup. Preflight fails closed.** Before creating anything,
  a run checks that its label has no resources and that none of its planned names
  exist (worker names are checked again when each worker starts). If any check fails
  it stops without touching anything.
- **Teardown removes only this run's resources.** The order is:
  1. Owned non-infra containers, by ID. Containers that share another container's
     network namespace are retried after the containers they depend on.
  2. Pods, but only after checking that every member container is owned.
  3. Volumes and networks, **without `-f`**, so anything foreign still attached makes
     removal fail visibly instead of being deleted with it.
  Resources labelled for this run but carrying a foreign name are skipped and
  reported. Termination signals are deferred while teardown runs.
- **Failures are visible.** A failed listing raises an error and is never read as
  empty. Every removal error is recorded. `summary.json` contains a `cleanup` report
  (`removed`, `errors`, `skipped`, `remaining`, `ok`) and `harness_problems` (for
  example a failed log or capture read). `run` exits with status 3 when cleanup is not
  clean, and 130 when interrupted.
- **Manual cleanup needs a run ID.** `down` without `--run-id` is an argument error.
  There is no all-runs cleanup.

Regression evidence:

| Evidence | Result |
|---|---|
| `tests/test_resources.py` (fake Podman) | 13 tests, all passing. They cover: another run's resources, the earlier harness's fixed names and label value, unlabelled look-alikes, this run's label on a foreign name, failed listings, failed removals, pods with foreign members, no forced volume or network removal, preflight refusal, and run ID validation. |
| `evidence/isolation-selftest-20261215T095314Z.json` | **First real run, failed and kept.** All six foreign fixtures survived. However, the cleanup report showed that target, placement and scheduler could not be removed before their capture containers, and runs `r121509527d4a` and `r12150952898d` were left partly behind. The explicit `down --run-id` that followed removed them. That attempt also showed that `network rm -f` removes attached containers, so forced volume and network removal was dropped. |
| `evidence/isolation-selftest-20261215T095458Z.json` | **Passed** after the fix. Six foreign fixtures: the earlier harness's `v002dapr-statedb` container and `v002dapr-net` network labelled `legacy`; another run's container, volume and pod; an unlabelled `v002dapr-*` volume. All survived a normal run (`r12150954dbbf`, exit 0) and a run sent SIGTERM during a crash scenario (`r121509546a05`, exit 130). Each run removed exactly its own 14 resources, and none of its own remained. `down` without a run ID exited with status 2. The fixtures were then removed by exact name. |

## Recovery controls rerun with the revised harness

These runs are new, and the baseline evidence (`r12150926edfd`, `r12150930da38`,
`r121509330643`, `r121509370055`, `r121509397192`, `cleanup-after-interrupt.log`) is
unchanged. Each new run covered all 19 scenarios: the 18 baseline scenarios plus
`negative-control-blind-retry`.

| Run | App image | Result | Cleanup |
|---|---|---|---|
| `r121509559e2c` | `localhost/v002dapr-app:dev` (SDK 1.19.0, locked) | 19/19 passed | `ok: true` |
| `r121509598c0f` | `localhost/v002dapr-app:sdk-1.19.1-probe` (SDK 1.19.1) | 19/19 passed | `ok: true` |

The duplicate-delivery finding still shows up in both runs. Rescheduling a completed
instance ID runs the workflow again. The re-run makes no new submission (1
submission, 1 effect) but records **two completion calls**. This fix does not change
that application gap, or any other business behaviour.

Rebuilt image IDs: the upstream image IDs matched the baseline. The rebuilt app image
has a new ID, `4b2ac499089d…`; the baseline was `f88b9effd949…`. Its inputs
(`images/requirements.lock`, `src/`, `target/`) were the same. Image metadata such
as timestamps differs. The probe image ID is `26b89a3d36ff…`.

## Dapr Python SDK: 1.19.0 for the baseline, 1.19.1 for settlement

The SDK version depends on which evidence you are looking at.

| Evidence | SDK | App image |
|---|---|---|
| Baseline runs (`886ae80`) and the cleanup reruns `r121509559e2c` (commit `7a98db7`) | `dapr==1.19.0` (locked then) | `f88b9effd949…` (baseline), `4b2ac499089d…` (rerun) |
| SDK probe `r121509598c0f` | `dapr==1.19.1` added on top of the 1.19.0 image | `localhost/v002dapr-app:sdk-1.19.1-probe` = `sha256:26b89a3d36ff638aac5d76a6802d04e1f70346a5db840972390c9ead20126609` |
| Settlement runs `r121510193a26`, `r121510212441`, `r12151031bf95` (this branch) | `dapr==1.19.1` (locked) | `localhost/v002dapr-app:dev` = `sha256:d3a5791fddda9485d4538c0bd13d700bcce12e9c497323dc43fca56d40faaff3` |

The `:dev` tag is mutable: the same tag pointed at the 1.19.0 images earlier. Use the
full image ID above as the identity. From this branch on, `summary.json` also records
`app_image_id`. The settlement runs predate that field; their ID was taken with
`podman image inspect` after the runs, and no rebuild happened between the smoke run
and the end of the last run.

- The runtime is 1.19.3. The SDK 1.19 line matches its minor version.
- `uv.lock` uses `exclude-newer = "7 days"`, a supply-chain cooldown. SDK 1.19.1 was
  uploaded to PyPI on 2026-12-14T21:47:34Z, inside the cooldown on 2026-12-15. The
  baseline therefore locked 1.19.0 (2026-10-22), and its evidence stays tied to that
  artifact.
- Upstream, 1.19.1 is a single backport (dapr/python-sdk#1408). It adds workflow client
  interceptors and start-event-only history propagation, and it touches
  `dapr_workflow_client.py`, `workflow_runtime.py`, `workflow_context.py`,
  `propagation.py`, `_durabletask/task.py` and the generated protobuf stubs. The
  prototype uses none of the new features.
- Compatibility was measured before adoption. `images/sdk-probe.Containerfile`
  installs only `dapr==1.19.1` with its PyPI SHA-256
  (`2e788b63c05d7b06d5a3d74a66fcdba0ea28500160276900724d1325330d7fc4`) on top of the
  locked image. Probe run `r121509598c0f` passed all 19 baseline scenarios.
- The settlement branch locks 1.19.1 under an exception scoped to that one release:
  `exclude-newer-package = { dapr = "2026-12-14T21:47:35Z" }`, one second after its
  only file was uploaded, together with the exact pin `dapr==1.19.1` and the hash in
  `uv.lock` and `images/requirements.lock`. No later dapr release can enter, and every
  other package keeps the cooldown. Remove the exception once 1.19.1 is outside the
  cooldown (from 2026-12-21).

## Settlement suite (completion deduplication and forced-termination settlement)

`python3 harness/run.py run --suite settlement` runs 26 scenarios and writes to
`evidence/settlement/<run-id>/`. Baseline evidence is not touched. For the design,
the per-scenario results, resource observations and limits, see
[docs/dapr-settlement.md](../../docs/dapr-settlement.md).

| Run | Result | Cleanup |
|---|---|---|
| `r121510193a26` | Smoke subset, 4/4 passed | `ok: true` |
| `r121510212441` | **24/25, failure kept.** The negative control still used shop, which now fences: both blind submits were refused (`fenced`), so the duplicate-effect check failed. The control moved to booking, and `control-tokenless-retry-fenced-shop` now records the refusal. | `ok: true` |
| `r12151031bf95` | 26/26 passed | `ok: true` |

New files: `src/v002dapr/reconciler.py` (the independent reconciler) and
`tests/test_reconciler.py`. On this branch the shop target fences (`target_config`);
booking does not.

## Takeover suite (scoped identities and held-submission takeover)

`python3 harness/run.py run --suite takeover --app-image <unique tag>` runs 11
scenarios and writes to `evidence/takeover/<run-id>/`. Baseline and settlement
evidence is not touched. Takeover scenarios give each `(org, product)` scope its own
engine instance ID (`<org>__<product>__<mission>`) and operation key
(`<product>:<org>:<mission>`). The other suites keep their original identities.
The target can hold a submission on request (`holds` in `sql/target.sql`), so the
harness can kill or pause exactly the worker inside that submission while other
workers run. For the design, results and limits, including why the capture filter
cannot show outbound attempts, see
[docs/dapr-takeover.md](../../docs/dapr-takeover.md).

| Run | App image | Result | Cleanup |
|---|---|---|---|
| `r12151106460b` | `localhost/v002dapr-app:takeover-be2089e-1106` = `sha256:d4a6e9ed34748dc2f48dc6f01e0b4e9fef30e3132ec6320710741398fbebdd73` | **Smoke 3/4, failure kept.** It is a check error, not a behaviour error: a thawed holder legitimately completed under a fresh lease. | `ok: true` |
| `r121511106426` | same | 11/11 passed | `ok: true` |
| `r12151113c22e` | same | 11/11 passed | `ok: true` |

The image was built with a new, unique tag. No shared image was rebuilt or removed.

## Candidate runtime rerun and corrected network measurement

`--group candidate` writes to `evidence/candidate/<suite>/<run-id>/`. `--daprd-image`
replaces the sidecar image. `--expect-app-id`, `--expect-daprd-id` and
`--expect-runtime-version` make a run fail closed: the harness stops before creating
anything when a local image ID differs, and the `runtime-identity` scenario checks the
running sidecar and app. Settlement and takeover runs now also include
`network-positive-control`, and `capture.json` adds direction-based IPv4 fields next to
the legacy one, which cannot show outbound attempts. For the design, final counts and
measurement limits, see [docs/dapr-candidate.md](../../docs/dapr-candidate.md).

| Run | Suite | daprd / app image ID | Result | Cleanup |
|---|---|---|---|---|
| `r121511387a5d` | settlement | `1cdb7aaf…3795` (`1.19.3-noconversation`) / `d4a6e9ed…dd73` | 28/28 passed | `ok: true` |
| `r121511501cef` | takeover | same | 13/13 passed | `ok: true` |

The app image is the existing takeover tag, verified against merged `3c09876`. No image
was built or removed. `tests/test_candidate.py` covers destination parsing and the
image-ID check.
