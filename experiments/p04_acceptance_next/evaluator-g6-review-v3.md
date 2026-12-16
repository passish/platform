# G6 review, revision 3: F identity, G9 sequence and fail-closed model controls

Protocol `p04-acceptance-112-prereg-2`, protocol commit `8b0c678`, prepared on branch head `842d394` on 2026-12-16 by the independent evaluator author. This note adds to [evaluator-g6.md](evaluator-g6.md) and [evaluator-g6-review-v2.md](evaluator-g6-review-v2.md) and does not replace either.

This is review material for G6 only. It does not record G6. It signs nothing and authorizes no G7 controls, rehearsal, execution, scoring or publication. The protocol, frozen files, cases, keys, scoring rules and [gate.md](gate.md) are unchanged. No new gate signature is proposed.

## Scope of this revision

- **Read:** the records in this directory, the public P stratum and register, and the earlier private revisions. The coordinator described the F format without the evaluator reading F.
- **Not read or run:** no F material and no earlier private trial material. No G7 command, rehearsal, stub, scoring, learner, target or frozen-system execution. No network service.
- **Ran:** static checks, input-only validation of public P, `verify-pins` at the branch head, and synthetic fixture checks. The fixtures use invented hash-only F and P layouts, small throwaway git repositories, fake observations and the evaluator's own synthetic model exports.

## Pins

| Item | Value |
| --- | --- |
| Revision 3: sha256 of its private `SHA256SUMS` | `16cdb9db845095eb6b4b3379b6780b71797aaf5af1b5df13bd71bdac2af10ea7` |
| Files covered | 21 |
| Revision 2 (kept sealed, unchanged) | `803d6bfbdd9dff7e3c745ef63cb94963f989c965a6d0d3a5826bce05eac86bcb` |
| Revision 1 (kept sealed, unchanged) | `35ef729dfb25be76edf3a4ecf5ed4c5f7c174b1006d29f808c3568447041ca7f` |
| P digest (SHA256SUMS method, unchanged) | `d935c02b1d99b590c31622d6c41933ebe3e55828dcd41f87c019b5ea9e67783a` |
| F aggregate (sha256 of the F manifest file) | `16dfb8f6749588e81b0803f8b81fbbee6fbdba10400200e4cc3ae46cc4434049` |
| Storage | owner-only directory. Files are mode 0400 and directories 0500 |

All three revisions were re-verified after sealing: every listed file matched, nothing was unlisted, and permissions were owner-only and read-only.

## F identity

Revision 2 assumed that F followed the P method. It does not. F has no `SHA256SUMS`. Its committed aggregate is the sha256 of the F `manifest.json` file itself. That object holds `protocol`, `revision` r2, `stratum` F and a `cases` list of 87 entries. Each entry has `case_id`, `category`, `product`, `case_sha256` and `key_sha256`.

The evaluator now checks F as follows. Each check reports every problem rather than stopping at the first.

1. The sha256 of the manifest bytes must equal the pin. The public register must carry the same aggregate and revision.
2. The protocol, revision and stratum must match. Every entry must have exactly the five fields. No case id may appear twice. There must be 87 entries, and the counts per category and product must equal the public register.
3. Every `cases/*.json` and `keys/*.json` is parsed from the bytes that are hashed. Each file is matched to its entry by its parsed `case_id`, not by file name. The sha256 of its actual bytes must equal `case_sha256` or `key_sha256`. The case's category and product must match its entry, and its stratum label must be F.
4. Any of these is a problem:
   - a file not listed in the manifest
   - an entry with no case or key file
   - a duplicate parsed id
   - a file that does not parse
   - a file with no id
   - any other entry under `cases/` or `keys/`
5. Other top-level files are listed in the record, not hidden.

P keeps its own method: the sha256 of `SHA256SUMS`, every listed file matching, nothing unlisted under `cases/` or `keys/`, and the same parsed identity, label and count checks.

After the P and F runs and before F scoring, the driver repeats both identity checks in full. The parsed content must also equal the preflight copy. The driver also rechecks:

- the evaluator aggregate against the pin
- the binding-only listing
- the G9 sequence
- the frozen files
- the environment and permissions

Each check records its problem list, not only an aggregate.

## G9 sign-off sequence

A commit cannot contain its own hash. The sign-off therefore names the commit before it:

1. Stage everything for execution and commit it on a clean tree, with G1–G8 recorded and the G9 row still `Not recorded`. Call this the staged commit S.
2. The owner records the dated G9 sign-off in a direct child commit H of S. The G9 row names S by its full 40-character hash. H changes nothing else, only that single line of `gate.md`.
3. `execute` receives the full hash of H as `--tree`.

The driver requires all of the following:

- H is HEAD and the working tree is clean, with no untracked files.
- H has exactly one parent, S.
- `git diff S H` lists only `gate.md`, and an explicit diff excluding `gate.md` is empty. Every other byte of H therefore equals S.
- Between S and H, `gate.md` has the same number of lines and exactly one changed line, which is the G9 row in both.
- The G9 row is unrecorded at S and names S as a whole word at H.

`gate.md` is not a frozen file, so the frozen-file check at H still covers all 87 files.

The synthetic git fixtures confirmed the positive case. They also confirmed that each of these is refused:

- the staged commit passed as `--tree`
- a short hash
- a dirty tree
- a second changed gate row
- a second changed file
- a grandchild of the named commit
- a row naming another commit
- a merge commit
- a G9 row already recorded at S

## Execute preflight before the single consumption

`execute` now checks every precondition before it creates the single-use record directory, and prints each one with its problems. If any fails, it refuses with exit code 2 and consumes nothing. The checks are:

- the environment
- that the record directory does not yet exist
- G1–G9 rows recorded
- the G9 sequence
- the frozen files
- the evaluator aggregate against `--evaluator-sha256` and the G8 row
- the binding-only check against the G6 listing
- the rehearsal record digest in the G8 row
- owner-only read-only permissions of the evaluator and F
- P and F identity
- schema and coverage of P and F inputs
- the binding isolation audit

A synthetic fixture with every precondition unmet confirmed refusal with no directory created. `g7` and `rehearse` also refuse with printed diagnostics before creating their record directories. No real execution path was tested.

## Unchanged evaluator outside binding-only rehearsal revisions

- `g7` needs the evaluator to be byte-identical to the aggregate recorded at G6.
- `rehearse` and `execute` need `--g6-sums`: a copy of the evaluator `SHA256SUMS` whose sha256 is the aggregate in the G6 row. Outside `binding/`, every file must equal that listing. Any added, removed or changed file is a problem.
- The evaluator's own `SHA256SUMS` must still match its files.
- A binding revision during rehearsal goes into a new sealed sibling directory, so every revision is kept. G8 then pins that directory's aggregate.

## Model controls: 18 registered, one extra

Prereg-1 used SELF plus eight planted mutations per product. Revision 3 keeps these 18 explicitly. Relation-key mismatch is an extra control. It is reported separately and never counted in the 18.

| Product | Registered rows | Extra |
| --- | --- | --- |
| seed_library | SELF, nonexistent target, disallowed endpoint kind, cross-product scope, out-of-range revision, fabricated entity, unrelated attribute edge, required target swapped, dropped required edge | relation key mismatch |
| harbor | the same nine | relation key mismatch |

- **SELF:** checks the key's structure, then requires an export derived from the key to score clean.
- **Detection:** a mutation counts as detected only when its planted copy raises new findings under exactly its expected flags and under no other flag, compared with the unplanted copy.

Fail-closed behaviour on actual exports:

- **Revision 2 bugs:** cases with no export or no observation were skipped. Absent rows went unchecked. `not_plantable` did not count as a miss. Any of these could let a run clear without its controls.
- **Now explicit:** each of these is a failing row or problem with its reason, and so are a stratum with no model case, a model case without a key, a missing model action and a duplicated or missing registered row.
- **Planting:** planting no longer needs the first required edge for every control. Only the swapped and dropped controls need it. If it is absent, those two are `not_plantable` with a reason, and the run fails.
- **Order:** for each stratum, the registered controls run on copies of every actual serialized export before that stratum is scored:
  - P: the P repeat run, then the P controls, then P scoring and the determinism comparison.
  - F: the F run, then the F controls, then the re-verification, then F scoring.
- **Failure:** any registered failure aborts under A3. The rows and problem list are kept in the sealed partial record, and system outputs go to a separate diagnostics record.
- **Rehearsal (G8):** the rehearsal calls the same function and aborts before scoring in the same way.
- **G7:** the synthetic suite stays separate. It requires the 18 registered rows to be present and detected, and both unplanted synthetic exports to score clean. Extra-control misses are listed apart.

## Records of aborts

- `g7` and `rehearse` write and seal their record on completion, abort or unexpected error. The record holds the preflight results, the abort rule and the detail. A rehearsal also writes a separate diagnostics file.
- `execute` seals `partial.json` (the preflight, controls and model-control rows), `diagnostics.json` (system outputs) and `status.json`, with the abort rule and full detail.
- Record files are never overwritten.

## Checks run

| Check | Result |
| --- | --- |
| Ruff lint and format, revision 3 | passed |
| ty, revision 3 | passed |
| `validate` on public P | 54 cases, 0 schema, 0 coverage and 0 isolation problems. 14 statically unsupported, as in revision 2 |
| `verify-pins` at `842d394` | evaluator pin matched, 0 frozen problems, 0 P problems |
| Synthetic fixtures | 44 of 44: 15 F identity, 2 P identity, 3 binding-only, 10 G9 sequence, 8 export-control, 4 refusal-before-consumption and 2 digest-matching checks |
| Seals of revisions 1–3 | all files matched, owner-only and read-only |

As a unit check during development, the model-control functions also ran on the evaluator's own synthetic exports. All 18 registered rows were detected, the extra was detected for both products and both unplanted exports scored clean. That was not the `g7` command, and no record was made.

## Limitations

- The `g7`, `rehearse` and `execute` paths past their preconditions have not run. Their first real run is at the authorized stages.
- The F checks are proven only on invented fixtures in the format the coordinator described. The first check against real F is the `execute` preflight.
- Other top-level files in F are listed but not refused, because the format description covers only the manifest, `cases/` and `keys/`.
- The previous revision-2 limitations still apply, except the F method assumption and the nine-control count.

## Commands for later authorized stages (not run)

Run from the repository with the locked environment, isolated mode, no bytecode and a cleared environment. `<evaluator>` is the private revision-3 directory, or a sealed sibling with a binding revision. `<g6 sums>` is a copy of the revision-3 `SHA256SUMS`.

```sh
env -i PATH="$PATH" HOME="$HOME" uv run --frozen python -I -B <evaluator>/driver.py verify-pins --repo . --tree <commit> --evaluator-sha256 16cdb9db845095eb6b4b3379b6780b71797aaf5af1b5df13bd71bdac2af10ea7
env -i PATH="$PATH" HOME="$HOME" uv run --frozen python -I -B <evaluator>/driver.py validate --repo .
# after G6 is recorded with the revision-3 aggregate
env -i PATH="$PATH" HOME="$HOME" uv run --frozen python -I -B <evaluator>/driver.py g7 --repo . --authorized-g7 --evaluator-sha256 16cdb9db845095eb6b4b3379b6780b71797aaf5af1b5df13bd71bdac2af10ea7 --out <new G7 record dir>
# after G7 is recorded; every rehearsal goes to a new directory
env -i PATH="$PATH" HOME="$HOME" uv run --frozen python -I -B <evaluator>/driver.py rehearse --repo . --authorized-g8 --tree <staged commit> --g6-sums <g6 sums> --out <new rehearsal dir>
# after G8 pins the final evaluator aggregate and determinism-p.bytes, and the G9 child of the staged commit is HEAD
env -i PATH="$PATH" HOME="$HOME" uv run --frozen python -I -B <evaluator>/driver.py execute --repo . --authorized-g9 --tree <full signed G9 commit> --evaluator-sha256 <G8 aggregate> --g6-sums <g6 sums> --rehearsal <final rehearsal>/determinism-p.bytes --f-dir <sealed F>
```

The G6 review and G7 stay separate. Recording G6 is the coordinator's decision. G7 runs only after that record, through the `g7` command above.
