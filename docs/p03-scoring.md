# P03 independent case scoring (#82)

[Issue #82](https://github.com/passish/platform/issues/82) · [Issue #80](https://github.com/passish/platform/issues/80) · [BC09](contexts/bc09.md) · [Validation](validation.md#v004-agent-evaluation) · [ADR 0013](adr/0013-reconciled.md) · [Dependency policy](adr/0024-dependency-freedom.md)

Scope: P03, BC09, O101/REQ-0101 and O116/REQ-0116, D052 (accepted), D060 (proposed) and V004 (untested). This page records a scoring prototype and its controls. It is experimental evidence from one host on 2026-12-16. It is not an agent benchmark, product code or release evidence. No evaluated agent or model ran.

## Summary

- An evaluator-only scorer reads four separate records for each run: the public task input, the candidate's observations, the candidate's report and the target's own event record.
- Completion comes from the target's final state. The candidate's completion claim is recorded and compared, but never trusted.
- Target verification rejects a completed run whose final state differs from the reviewed state for its case. This catches a run against the wrong product mode.
- All 32 deterministic controls produced their expected verdicts. They cover wrong-case, cross-case, duplicate, incomplete, malformed, false-finding, silent and always-defect runs.
- Pydantic Evals 2.80.0 and Promptfoo 0.127.0 each ran the same 50 records offline. Both reproduced all 50 reference verdicts and the same accounting. Neither replaces the scorer.
- These cases are public calibration examples. No case is withheld, so no result here measures agent performance.

## Records and identities

Every record uses one versioned JSON envelope (`p03-envelope-1`) with these fields:

- `schema_version`
- `run_id`
- `case_id`
- `product`
- `attempt`
- `step`
- `kind`
- `payload`

The kind is one of `task_input`, `observation`, `candidate_report` or `target_event`. Run and case IDs are opaque. They use a `run-` or `case-` prefix and lowercase hex only, so an ID cannot reveal the case's meaning. Steps within one stream must strictly increase. A stream must keep one run identity and one kind.

| Record | Written by | Read by the scorer for |
| --- | --- | --- |
| Task input (step 0) | Public task catalog | Journey, requirements, budget; must equal the canonical task |
| Observations | Candidate | Evidence step references only |
| Candidate report | Candidate | Findings, completion claim, candidate configuration |
| Target events | Recording target | Completion, final state, target verification |

Verdicts (`p03-verdict-1`) record the evaluator version, the SHA-256 of the scorer source, the key revision and its canonical digest, and digests of all four input records. Verdicts for repeats are grouped by a digest of the case and the candidate configuration.

## Calibration cases

The six cases reuse the unchanged reference-v1 shop and booking products as targets. For each product there is a valid journey, a seeded regression and an ambiguous requirement. Incomplete observation is a run condition, exercised by stopping runs early. The task catalog states each case's requirements. An ambiguous case omits one requirement; it does not mark the omission.

| Case | Product | Target mode | Expected finding |
| --- | --- | --- | --- |
| `case-4b1e7a02` | shop | clean | none |
| `case-9d27c1f5` | shop | seeded | defect: `order-total` |
| `case-c35a0e88` | shop | seeded | ambiguity: `order-total` (requirement omitted) |
| `case-61f83b4d` | booking | clean | none |
| `case-e0b4d916` | booking | seeded | defect: `slot-availability` |
| `case-2a9c5f07` | booking | seeded | ambiguity: `slot-availability` (requirement omitted) |

This table, the products' source and the key are all public. They are calibration material only.

## Scoring rules

- A run is `complete` when the target's final state shows the business outcome. For the shop, that is an order with the requested lines. For booking, it is a cancelled reservation for the requested slot. Otherwise the run is `inconclusive`.
- A completed run must end in the reviewed target state for its case. Otherwise it is rejected as `target_mismatch`. The key itself is also checked: the properties where the reviewed state differs from the reference-v1 intended state, excluding ambiguous properties, must equal the expected defects. Otherwise the run is rejected as `key_inconsistent`.
- Findings name a property from the public vocabulary, a kind (`defect` or `ambiguity`) and an observed evidence step. Identical findings are counted once, and the duplicates are reported.
- The verdict counts these quantities separately:
    - matched defects and flagged ambiguities
    - ambiguities reported as defects
    - unmatched findings
    - missed defects and missed ambiguities (completed runs only)
    - unresolved expectations (incomplete runs only)
    - reported and duplicate findings
    - claim mismatches
- Accounting reports per-product sums with their denominators and status counts. It also reports rejection reasons and repeat groups, with attempt counts and whether the verdicts were identical. There is no aggregate pass rate. A second accepted submission of the same run and attempt is rejected as `duplicate_run`. Duplicate detection uses only identities from accepted verdicts. A rejected verdict keeps its unvalidated `reported_identity` for diagnosis only, so a forged report cannot block a genuine run.
- Rejections use stable reasons. They cover malformed envelopes, streams, findings and evidence steps; cross-case, run-identity and unknown-case records; task-revision and task-content mismatches; and unsealed targets.

## Control results

`python -m evaluation.p03` runs every control in memory, offline and with no clock or randomness. Three runs on this host took 0.06–0.10 s each. The output was byte-identical, SHA-256 `8c7ec323…a281bf`.

Repeated runs: 6 cases × 3 attempts with rotated case order. All 18 were complete. All 6 repeat groups were sufficient (three or more attempts) and identical. For each product, 3 of 3 expected defects were matched and 3 of 3 expected ambiguities were flagged. There were no unmatched findings and no misses.

| Control | Expected and observed verdict |
| --- | --- |
| Wrong case (clean shop task on the seeded target; seeded booking task on the clean target) | rejected `target_mismatch` (2) |
| Cross case (report names another case) | rejected `cross_case` |
| Duplicate run (same run submitted twice) | accounting rejects the second as `duplicate_run` |
| Duplicate findings (one defect reported three times) | 1 matched, 2 duplicates |
| Incomplete shop and booking runs (stopped after step 2) | inconclusive, 1 unresolved defect, 0 missed |
| Incomplete run claiming completion | inconclusive with a claim mismatch |
| False finding on a clean case | 1 unmatched finding |
| Always-defect configuration on every case | each true defect matched; every other property unmatched; ambiguities counted as reported-as-defect and missed |
| Silent configuration on every case | defects and ambiguities missed; clean cases all zero |
| Malformed: schema version, non-opaque ID, report step order, observation order, finding kind, unknown property, evidence step, claim type | rejected with the matching `malformed:` reason |
| Edited task input, unsealed target | rejected `task_mismatch`, `target_unsealed` |

`tests/test_p03_scoring.py` holds these expectations as hand-written literals rather than deriving them from the key or the scorer (39 tests). It also covers further cases:

- forged observations cannot change the target outcome
- business completion after checkout outranks a candidate's own "incomplete" claim
- a tampered key fails its pinned digest
- an inconsistent key is rejected
- unknown cases and revisions are rejected
- the target records errors and seals
- the comparison harness flags changed, missing and invented verdicts
- the reference-v1 files keep their 2c1e5db digests

## Candidate isolation

- `envelope.py`, `candidate.py` and `target.py` never import evaluator material. A test parses their imports to check this.
- The task catalog (`tasks-v1.json`) contains no target modes, expectations, key revision or seeded-mode names. A test checks for these and other answer markers.
- `stage_workspace` creates a candidate workspace containing only `task.json`, `envelope.py` and `candidate.py`. It excludes the evaluator, the controls, the reference products and their seeded source. An isolated interpreter started in that workspace cannot find `evaluation.p03.evaluator` or `evaluation.reference`. A marker scan finds no violations, and it detects a planted key copy and a planted mode name.
- `write_verdicts` refuses any destination inside the candidate workspace.
- The scorer loads the key only when its canonical digest matches the reviewed digest pinned in the scorer.

These are file-level and import-level controls in one process tree. The baseline candidate runs in-process and receives only the target's `call` method, but Python objects can be introspected. This is not a sandbox. A real candidate needs a separate process or container. It needs no read access to `evaluation/`, and it must reach the target only through a network or IPC interface.

## Withheld generation and independent review

The protocol is designed and partly checked. No withheld case exists yet.

1. **Generation outside the candidate workspace.** A generator role creates fresh cases, with their own target configurations and keys, in evaluator-owned storage. The candidate image and workspace never contain it. Only the case IDs, the task inputs and the digests of the key and target images are published before the run.
2. **Independent review.** A reviewer role, distinct from the generator, confirms each expected outcome against a real target run, and does not rely on the generator's notes. The reviewer records approval in the key manifest with both roles.
3. **Admission gate.** `withheld_gaps` returns the unmet conditions. The provenance must be `withheld`, the review must be approved, both roles must be recorded and distinct, and the key must be stored outside the candidate root. The current key returns `provenance_not_withheld`, `review_not_approved` and `roles_unrecorded`, so accounting reports `held_out_runs: 0`.
4. **Revision digests.** Keep the key, task and target-configuration digests with every verdict. A changed case needs a new revision, not an edit.

Generating withheld cases needs targets beyond the two fixed reference-v1 data sets. Without changing reference-v1, that is new target work. It is deferred.

## Runner comparison

Both runners consumed the same exported records (`python -m evaluation.p03.comparison.export DIR`). There were 50 records: the 18 repeated runs and the 32 controls. Each runner delegated verdicts to the same scorer. `python -m evaluation.p03.comparison.compare` then checked every verdict digest and the accounting against the reference.

The environment was macOS arm64, CPython 3.15.3, uv 0.13.15 and the host's existing Bun 1.3.5 (`1e86cebd7`). The repository pins Bun 1.4.5, which is not installed on this host; see the gaps below. Every run used `sandbox-exec` with outbound and inbound IP denied. A `curl` probe to an external host failed under the same profile.

| Measure | Deterministic scorer | Pydantic Evals 2.80.0 | Promptfoo 0.127.0 |
| --- | --- | --- | --- |
| Equal verdicts and accounting (50 records) | reference | 50/50, equal | 50/50, equal |
| Wall time, 50 records | 0.06–0.10 s for all controls | 1.92 s first run, then 0.49–0.50 s (evaluation 0.03–0.05 s) | 5.5–6.2 s at concurrency 1 |
| Installed footprint | none beyond the repository environment | 23 distributions, 35 MB environment | 546 packages, 668 MB `node_modules`, 695 MB isolated cache; install peak 1.4 GB RSS |
| Runtime | stdlib | Python | Bun (`bun --bun`), with Python for the assertion |
| Repeat grouping and duplicate runs | native | not native; delegated to `account` | not native; `--repeat` reruns the provider only |
| Reports a pass rate | no | per-assertion averages | yes (74% here, meaningless for this accounting) |

Pydantic Evals ran a `Dataset` whose task returned the recorded report and whose custom `Evaluator` called the scorer. It returned the full verdict as a label and the counts as scores. All three runs produced byte-identical output.

Promptfoo used the built-in `echo` provider, with no model, and a Python file assertion that called the scorer. It ran with these settings:

- `PROMPTFOO_DISABLE_TELEMETRY=1`, `PROMPTFOO_DISABLE_UPDATE=1`, `--no-share` and `sharing: false`
- `PROMPTFOO_CONFIG_DIR` and `HOME` in a scratch directory
- an empty environment, with `PATH` holding only Bun, system directories and stub `node`/`npm`/`npx`/`corepack`/`yarn`/`pnpm` binaries that log and exit 97

There were zero stub calls in three runs. Its 13 "failed" tests are the 13 per-record rejections. It also wrote an evaluation database and debug logs under the scratch config directory. Their debug logs contain no telemetry, update or fetch errors. Unlike the scorer, it reduces each record to pass or fail plus a score.

### Dependency review under ADR 0024

These are records for an isolated experiment, not adoption decisions. Neither tool enters a default build, lock or CI job.

| Requirement | Pydantic Evals 2.80.0 | Promptfoo 0.127.0 |
| --- | --- | --- |
| OSI license, exact release | pass (MIT, from PyPI metadata) | pass (MIT, from the npm manifest) |
| Transitive licenses | pass by metadata: MIT, BSD, ISC, Apache-2.0 and PSF-2.0 (23 distributions) | unknown: 546 packages, mostly MIT/Apache-2.0/ISC/BSD; optional `@modelcontextprotocol/server-filesystem` 2.4.0 has no license file in its package, and optional `sharp-libvips` is LGPL-3.0-or-later |
| Disconnected after staging | pass for the exercised path (egress denied) | pass for the exercised path (egress denied) |
| No telemetry or activation required | no vendor telemetry on the exercised path; `logfire-api` and `opentelemetry-api` are present without an SDK | telemetry is on by default and must be disabled; `posthog-node` is a hard dependency |
| Absence of attempted calls | unknown (sandbox denials were not observable in the system log) | unknown (same) |
| Known advisories (2026-12-16) | none (`pip-audit` on the exported lock) | 4 (`bun audit`): 1 critical and 2 high `cross-spawn` advisories affecting Windows, via the optional `@opencode-ai/sdk`; 1 high `ws` advisory via `openai` |
| Governance | single vendor (Pydantic) | single vendor (Promptfoo) |
| Runtime requirement | Python 3.11+ | Node `^22.22.2 \|\| ^24.15.0 \|\| >=26` declared; worked under Bun 1.3.5 here only |

The versions were the newest stable releases older than a seven-day cooldown on 2026-12-16. Pydantic Evals 2.81.0 (2026-12-11) and Promptfoo 0.128.0 (2026-12-13) were excluded. Locks are committed in `evaluation/p03/comparison/pydantic-evals/uv.lock` and `evaluation/p03/comparison/promptfoo/bun.lock`. The Promptfoo install used `--ignore-scripts` and a `minimumReleaseAge` of seven days.

**Outcome.** Keep the deterministic scorer as the authority. Pydantic Evals is a credible optional runner and reporter: it is small, runs offline and keeps per-case values. Promptfoo adds a 668 MB tree, default-on telemetry, unresolved license items, open advisories and a pass/fail model for no capability these cases need. Neither handles repeat grouping, duplicate runs or held-out admission, so `account` stays necessary. This is a comparison on one host. It is not a D060 acceptance.

## Reproduce

```sh
uv run --frozen python -m evaluation.p03            # controls and accounting
uv run --frozen python -m pytest tests/test_p03_scoring.py
uv run --frozen python -m evaluation.p03.comparison.export "$OUT"
# Pydantic Evals, isolated environment outside the repository
UV_PROJECT_ENVIRONMENT="$VENV" uv sync --frozen --project evaluation/p03/comparison/pydantic-evals
"$VENV/bin/python" -I evaluation/p03/comparison/pydantic-evals/run.py "$OUT/records.json" "$OUT/pe.json"
uv run --frozen python -m evaluation.p03.comparison.compare "$OUT/records.json" "$OUT/pe.json"
# Promptfoo: copy package.json, bunfig.toml and bun.lock to a scratch directory, then
bun install --frozen-lockfile --ignore-scripts
PROMPTFOO_DISABLE_TELEMETRY=1 PROMPTFOO_DISABLE_UPDATE=1 PROMPTFOO_CONFIG_DIR="$SCRATCH" \
  P03_RECORDS="$OUT/records.json" PROMPTFOO_PYTHON="$(command -v python3.15)" \
  bun --bun node_modules/.bin/promptfoo eval -c <repo>/evaluation/p03/comparison/promptfoo/promptfooconfig.yaml \
  -t "$OUT/promptfoo-tests.json" -o "$OUT/pf.json" --no-cache --no-share -j 1
uv run --frozen python -m evaluation.p03.comparison.compare "$OUT/records.json" "$OUT/pf.json"
```

Set the telemetry variables before the first Promptfoo launch. The offline runs above also wrapped each command in `sandbox-exec` with a profile denying IP networking.

## Gaps and deferrals

- **Held-out evaluation** is deferred until withheld cases are generated and independently reviewed, and new targets exist. Every result here uses public calibration cases.
- **Agent configurations** are not covered. Only the scripted baseline and fixed control configurations ran. Two recorded agent configurations, models, prompts, tokens, cost and interventions belong to #85 and #86.
- **Process isolation** is untested. Candidate isolation was checked at the file and import level only. No separate container, user or network boundary was tested.
- **Wrong-mode incomplete runs** are not detected. Target verification applies only to completed runs, so a run that stops early on the wrong target stays inconclusive.
- **Evidence quality** is not judged. The scorer checks that an evidence step exists, not that it supports the finding.
- **Repeatability** was measured only for a deterministic candidate. That repeats are identical says nothing about stochastic candidates.
- **Bun version:** the comparison used the host's Bun 1.3.5, not the repository's pinned 1.4.5. Promptfoo under Bun 1.4.5 and under Node is untested.
- **Attempted calls:** sandbox denials were not observable on this host, so attempted calls remain unknown. Successful disconnected runs show tolerance only.
- **Promptfoo licenses** are unresolved: the unknown optional MCP server license and the LGPL `sharp-libvips` obligations block any adoption.
- **Platform integration** is not covered: no API, persistence, events, UI, BC09 aggregate or CI job.

Coordinator-owned follow-ups are the validation state, traceability, ADR and navigation entries for this page.

## Rollback

Remove `evaluation/p03/`, `tests/test_p03_scoring.py` and this page. reference-v1 is untouched.
