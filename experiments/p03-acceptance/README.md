# #86 independent acceptance

Refs [#86](https://github.com/passish/platform/issues/86) and [#80](https://github.com/passish/platform/issues/80). The design, mappings, isolation checks and blockers are in [P03 acceptance preparation](../../docs/p03-acceptance.md). This directory is an isolated experiment. It is not part of the default build, CI or deployment. Live results and limits are in the linked page.

| Path | Purpose |
|---|---|
| `freeze/manifest-4fdb062.json` | Freeze manifest. Committed before any fresh case existed |
| `commitments/proposal-1.json` | SHA-256 of the private, withheld case set proposed for review. It contains no case content |
| `p03acceptance/freeze.py` | Builds the manifest from git objects at the frozen commit and verifies it against the tree |
| `p03acceptance/fixtures.py` | Fresh-fixture subclasses of the #83 targets with explicit faults. Reference-journey facts come from the frozen adapter-1 extractors |
| `p03acceptance/cases.py` | Case-set schema, commitment digest, proofs from visible facts, single-case bridge key views, private-store rules |
| `p03acceptance/evaluate.py` | Evaluator mapping around the unchanged bridge-1 `score_run` and #90 `account`. Adds per-category and paired listings and the reconciliation audit |
| `p03acceptance/plan.py` | Acceptance plan: the calibration rotation and seed function with a renamed schedule |
| `p03acceptance/review.py` | Writes the private review files inside the private store and prints only digests |
| `commitments/reviewed-1.json` | Digest and general criteria of the independently approved 10-case set, committed before the driver |
| `p03acceptance/faults.py` | Fault-only target subclasses, importable by the target process without the adapter |
| `p03acceptance/targetproc.py` | Acceptance target process: frozen line protocol and record schema, fixtures by opaque reference |
| `p03acceptance/stage.py` | Evaluator-side stager: digest, schema, store and withheld gates; fixtures without expectations; host schedule |
| `p03acceptance/boundary.py` | Candidate boundary: frozen read profile, writes denied except the candidate workspace; probe |
| `p03acceptance/driver.py` | Gated driver on the unchanged `host.run_case`: HTTP or Playwright driver, scripted or model strategies, approval and ledger gates, nonruns |
| `evidence/preflight-1.json` | Curated counts of the live preflight on public fixtures; no withheld content |
| `p03acceptance/monitor.py` | Memory pressure, free disk and foreign-workload readings; stop reasons |
| `approvals/execution-1.json` | Execution authorization for the reviewed digest: the paired A/B run and the scripted reference, committed before the withheld cases are used |
| `p03acceptance/evaluator.py`, `audit.py` | Evaluator process: frozen bridge verdicts, then observation support, ambiguity writes, reference alignment, reconciliation and telemetry audits kept separate |

## Commands

Standard library only, from this directory:

```sh
python3 -m p03acceptance.freeze verify --manifest freeze/manifest-4fdb062.json --tree
python3 -m p03acceptance.review --private PRIVATE_STORE   # evaluator only; prints digests
# Model-free development control on a disposable synthetic-control set:
python -m p03acceptance.driver control --cases SET/cases.json --sha256 HEX --run-dir NEW_DIR \
  --config ../p03-agent/configs/scripted.json --repeats 1
```

Live runs use the isolated #85 environments and a staged browser outside the repository (`$P`), with the #85 model server already running on loopback:

```sh
PYTHONDONTWRITEBYTECODE=1 PLAYWRIGHT_BROWSERS_PATH=$P/browsers DO_NOT_TRACK=1 \
PYDANTIC_AI_NO_VERSION_CHECK=1 $P/venv-agent/bin/python -m p03acceptance.driver acceptance \
  --commitment commitments/reviewed-1.json --approval approvals/execution-1.json \
  --approved-run paired-ab --ledger $LEDGER --cases STORE/cases.json --run-dir NEW_DIR \
  --driver playwright --repeats 3 --model-base-url http://127.0.0.1:PORT/v1 \
  --model-dir MODEL_DIR --server-pid PID \
  --config ../p03-agent/configs/pydantic-ai-a.json --config ../p03-agent/configs/pydantic-ai-b.json
```

Exit status: 0 for a complete run, 1 when the evaluator failed, 2 for an incomplete or interrupted run (any stop, breach or nonrun), 3 when a gate refused. Verdicts never change it.

`acceptance` mode refuses anything except an approved run with its exact configurations, repeats and driver, refuses a run already in the ledger, and refuses model files that differ from the #85 evidence.

Offline tests: `uv run --frozen python -m pytest tests/test_p03_acceptance.py tests/test_p03_acceptance_freeze.py tests/test_p03_acceptance_driver.py` (the driver tests need macOS `sandbox-exec` and otherwise skip). They use a public example case set, not the withheld one.

## Rules

- Never copy the private case set, its review files or any fixture value into the repository, a candidate workspace, a PR, telemetry or a log.
- The store must be outside the repository, outside any git work tree and outside the temporary directory, with owner-only permissions (`cases.location_problems`).
- A change to anything listed in the manifest needs a new manifest, a new case-set binding and a new run.
