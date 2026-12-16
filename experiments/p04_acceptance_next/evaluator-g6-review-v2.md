# G6 review, revision 2: evaluator, fixture wrapper and binding

Protocol `p04-acceptance-112-prereg-2`, protocol commit `8b0c678`, prepared on base `0036f12` on 2026-12-16 by the independent evaluator author. This note adds to [evaluator-g6.md](evaluator-g6.md) and does not replace it.

This is review material for G6 only. It does not record G6. It signs nothing and authorizes no G7 controls, rehearsal, execution, scoring or publication. The frozen files, cases, keys, scoring rules and [gate.md](gate.md) are unchanged.

## Scope of this revision

- **Read:** the protocol, effects, gate, author and earlier G6 records in this directory; the prereg-1 [README](../p04_acceptance/README.md) section on the independent reference key and model controls; the public P stratum; the public source of the frozen combined system and the targets.
- **Checked:** all 87 frozen files match at `0036f12`, with a clean tree and the freeze manifest hash. The P register digest and per-file hashes match.
- **Not read or run:** no private F material or earlier private material. No G7 control, rehearsal, stub, scoring, learner, target or frozen-system execution. No network service. Only static checks and input-only validation ran.

## Pins

| Item | Value |
| --- | --- |
| Revision 2: sha256 of its private `SHA256SUMS` | `803d6bfbdd9dff7e3c745ef63cb94963f989c965a6d0d3a5826bce05eac86bcb` |
| Files covered | 21 |
| Revision 1 (kept sealed, unchanged) | `35ef729dfb25be76edf3a4ecf5ed4c5f7c174b1006d29f808c3568447041ca7f` |
| P digest checked against | `d935c02b1d99b590c31622d6c41933ebe3e55828dcd41f87c019b5ea9e67783a` |
| Storage | owner-only directory. Files are mode 0400 and directories 0500 |

The fixture id form is unchanged: `fresh-<decimal digits>`, distinct from its base, from `empty` and `sample`, and from every discovery dataset.

## Review decisions as implemented

1. **Procedures without a demonstration.** No demonstration dataset is invented. Replay inputs are never used as training, and the frozen learner is not bypassed. The only supported way to obtain a plan is the learner's draft. A `Plan` needs `demonstration_dataset` and each `Slot.demonstrated` value, and only a learned demonstration supplies them.
   - When a case has no demonstration run for a procedure, the phase is unsupported as a **case-design gap**, and the gap names those missing fields.
   - When a demonstration ran but yielded no draft, the phase is a **learner failure** (`learner_failed`). That counts as a fail, not as unsupported.
2. **Non-repair promotion** stays unsupported. The frozen gate promotes only locator repairs.
3. **Operator input-change interventions** stay unsupported. The #121 hook cannot change inputs, so those runs are not executed.
4. **Approved-rule sources.** The binding grants the source's actor the right to decide only when the case declares owner authority on the source, or declares a grant allowing `decide` to that actor. The basis is recorded. Without it, the approval is attempted ungranted and the system's answer is recorded.
5. **Altered assertions.** The binding records the specific difference between the case assertion lists by position (changed, removed or added). It carries that difference on the final step's postcondition. Representation limit: the frozen step holds one assertion string per step and no case-level assertion list. This limit is reported with the submission.
6. **Decision expiry** stays unsupported. The decision interface has no expiry.
7. **`stale_original` is now mapped.** The #119 and integrated gates take `current=Procedure`. The current procedure is the learned one with its revision advanced to the case's declared current revision. The declared content stays the same, so only the revision changes. The submitted candidate stays based on the original. The evaluator checks the refusal, its stage and unchanged gate state. No registry is used. A declared content change would be unsupported.
8. **Discovery and replay profile** as proposed: only `empty` and the case's declared demonstration and exploration datasets are offered, never `sample`.
9. **"State after cleanup equals the first write only"** is read literally, as proposed.
10. **#121 requirements** come from effect-template preconditions and are checked on an isolated instance, as proposed. For interruptions, the binding records the actual effect window and the state after cleanup as separate digests.

**Refusals and unrelated errors.** A refusal verdict counts only when all three hold:
- a system call raised a `ValueError`;
- the stage (repair, approval, promotion or admission) is recorded;
- the system state is unchanged.

Binding construction errors and any other exception are binding errors, never refusals. The scorer rejects a refusal verdict that has no system stage or that changed state.

## Discovery-model controls (blocking review item)

The 18 prereg-1 discovery-model controls are kept and implemented. The effect-template controls from revision 1 remain as **18 extra controls** and do not replace them.

- **Reference key and matching** follow prereg-1. A concept matches when it has the same kind and a listed alias. An attribute also needs a `has_attribute` edge from its matched entity, and a form field an `inputs` edge from an action on its form. An ambiguous match leaves the edge unmatched.
- **Endpoint integrity** covers every revision of every relationship of every kind:
  - both refs resolve;
  - the endpoint kinds are allowed;
  - all scopes are equal;
  - the key equals the relation key of its endpoints;
  - revision streams are contiguous;
  - baseline refs resolve.
- **Serialized export.** The binding copies every concept and relationship revision, its scope and the baseline through the learned model's public read accessors. The copy shares no object with the learner, and the learner is never mutated.
- **Key self-check.** The key is checked structurally (ids, required and permitted sets, aliases, product concepts). An export derived from the key alone must then score clean.
- **Nine relationship controls per product**, each planted in a fresh deep copy:
  - nonexistent target;
  - disallowed endpoint kind;
  - cross-product scope;
  - out-of-range revision;
  - fabricated entity with an edge;
  - unrelated attribute pointing to a real entity;
  - required edge with its target swapped;
  - dropped required edge;
  - relation key differing from its endpoints.

  The first eight are the kinds listed in prereg-1. The ninth is this revision's choice for review.
- **Detection rule.** A control is detected only when it raises new findings under exactly its expected categories and nowhere else, compared with the unplanted copy.
- **When they run:**
  - at G7, on synthetic exports with a fresh synthetic key per product;
  - in rehearsal and execution, on copies of every actual serialized export, before any scoring.

  One missed control aborts under A3. A control that cannot be planted, because the export already lacks the required edge, is reported as not plantable. That export already fails F7.

## Record controls, stubs and isolation

- **The 12 record controls** (six kinds per product) are checked separately from the model controls. Each defective record must not pass, and the same record without the defect must pass. Synthetic records now carry a system record, because outputs must be backed by one.
- **Output backing.** A required output must be backed by a system record. A run output reporting steps needs a recorder reset to its dataset. A run output reporting no step must have no recorder action.
- **Blind reporter.** It reports each phase's expected verdict text and case-text records. It holds no system record and makes no target call. An audit in the G7 self-check verifies all three properties on every P case.
- **No key reaches the candidate.** The binding receives a deep copy of the case only. A static audit of the binding source verifies three things: it never names key fields or the key directory, it never imports the scoring side, and it never constructs an approval or review record. The audit passes on revision 2. Cases are also checked for key-only fields.

## Driver enforcement

| Rule | Enforcement |
| --- | --- |
| A1 | Every evaluator file matches its `SHA256SUMS`, with no unlisted file. Before execution, the evaluator aggregate must appear in the G8 row and the rehearsal record digest must appear in G8. Evaluator and F directories must be owner-only and read-only |
| A2 | `g7` needs G1–G6 recorded, `rehearse` G1–G7 and `execute` G1–G9 |
| A3 | The evaluator controls are repeated before execution. The model controls run on copies of every actual export before scoring. One miss aborts |
| A4 | Every predicted stub failure must hold, and at least one stub must fail each case. Stubs run on isolated deep copies of F before the system is scored |
| A5 | The P verdict and effect rows (no system-generated ids) must equal the pinned final rehearsal byte for byte |
| A6 | Sockets are blocked and every attempt is recorded. Credential-like environment variables abort the run, so execution runs under a cleared environment |
| A7 | HEAD must equal the pinned tree, with a clean worktree. The freeze manifest and all frozen files must match, before and after the system runs. The evaluator must be unchanged |
| A8 | The P and F digests must match the register and the constants. Ids, strata, counts and per-file hashes are checked. Case and key data are compared before and after, in memory and on disk |
| F1 | Any non-pass, including missing rows and rows whose run raised, in P or F |
| F2–F9, F11–F16 | Established from failed recorder checks mapped to each criterion, and from observed verdicts and system facts. Examples: a promotion or repair proposal in a no-success category; an accepted tampered candidate; a promotion without two distinct evidence datasets and a passing holdout; admitted assisted evidence |
| F10 | A pin or data-identity failure |
| F16 | Each product's discovery datasets offered once as fresh evidence must be refused with no target write |
| F17 | The binding audit finds an approval constructed outside the system's interface |

- **Single use.** Execution claims a fixed sibling record directory named after the protocol, whatever output argument is given. If that directory exists, execution refuses. There are no retries.
- **Order** (any failure stops the run before the real system is scored on F):
  1. pins, gates, permissions and environment;
  2. repeated controls;
  3. stubs on F copies;
  4. freshness;
  5. P repeat and determinism;
  6. the system on F;
  7. model controls on export copies;
  8. re-verification of pins and data;
  9. scoring.
- **Outcomes.** `run_status` (completed, aborted, incomplete) is kept separate from `acceptance` (accepted, not accepted, not evaluated). Partial records are sealed on abort or on an unexpected stop.
- **Exit codes:**
  - `0` completed and accepted;
  - `1` completed and not accepted, or a check unmet;
  - `2` refused;
  - `3` aborted;
  - `4` incomplete.
- **No overwriting.** Rehearsal and G7 records go to new directories created exclusively. Each record file is written once.

## Input-only validation on public P (revision 2)

- Schema: 54 cases and 54 keys, with 0 errors.
- Coverage: 0 gaps. Model-key structure: 0 problems. Binding isolation audit: 0 findings.
- **Statically unsupported:** 14 of 54 P cases, down from 16 now that `stale_original` is mapped:

| Reason | P cases (both products) |
| --- | --- |
| Case-design gap: no demonstration run for the replayed procedure | conflict, clarification gate, late decision |
| Operator input-change intervention | intervention, assisted evidence |
| Promotion without a repair proposal | authorized promotion, unauthorized promotion, assisted evidence |
| Decision expiry | late decision |

These are predictions from the mapping tables. They are not results.

## Limitations

- None of the new code has run: the controls, stubs, criteria, the driver's G7, rehearsal and execution paths, the freshness control and the serialized export. They are statically checked only (ruff, ty, AST, input-only validation). G7 is their first execution.
- The F aggregate is assumed to follow the P method: sha256 of a `SHA256SUMS` that covers `cases/` and `keys/`. The owner should confirm this at G9 without the evaluator reading F.
- The freshness control replays the first demonstrated procedure of each product's first P fresh-replay case. A paused (held) answer counts as not refused.
- F-criteria mapping is derived from checks and facts. Where a phase is unsupported or unverifiable, F2–F17 cannot be established from it, and the case fails under F1 only.
- The model control set has nine kinds per product, including one choice made in this revision (relation key mismatch).
- Identity, actors and grants are experiment inputs, and the targets are synthetic, as the protocol states.

## Commands for later authorized stages (not run)

Run from the staged tree with the repository environment, isolated mode, no bytecode and a cleared environment. `<evaluator>` is the private revision-2 directory and `<tree>` the staged commit.

```sh
env -i PATH="$PATH" HOME="$HOME" uv run --frozen python -I -B <evaluator>/driver.py verify-pins --repo . --tree <tree> --evaluator-sha256 803d6bfbdd9dff7e3c745ef63cb94963f989c965a6d0d3a5826bce05eac86bcb
env -i PATH="$PATH" HOME="$HOME" uv run --frozen python -I -B <evaluator>/driver.py validate --repo .
# after G6 is recorded with the revision-2 aggregate
env -i PATH="$PATH" HOME="$HOME" uv run --frozen python -I -B <evaluator>/driver.py g7 --repo . --authorized-g7 --evaluator-sha256 803d6bfbdd9dff7e3c745ef63cb94963f989c965a6d0d3a5826bce05eac86bcb --out <new G7 record dir>
# after G7 is recorded; every rehearsal goes to a new directory
env -i PATH="$PATH" HOME="$HOME" uv run --frozen python -I -B <evaluator>/driver.py rehearse --repo . --authorized-g8 --tree <tree> --out <new rehearsal dir>
# after G8 pins the final evaluator aggregate and determinism-p.bytes, and G9 names <tree>
env -i PATH="$PATH" HOME="$HOME" uv run --frozen python -I -B <evaluator>/driver.py execute --repo . --authorized-g9 --tree <tree> --evaluator-sha256 <G8 aggregate> --rehearsal <final rehearsal>/determinism-p.bytes --f-dir <sealed F>
```

G6 review and G7 stay separate. Recording G6 is the coordinator's decision. G7 runs only after that record, through the `g7` command above.
