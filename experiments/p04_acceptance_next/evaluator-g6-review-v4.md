# G6 review, revision 4: wrapper pass-through fix after the first G7 attempt

Protocol `p04-acceptance-112-prereg-2`, prepared on branch head `8b81d45` on 2026-12-16 by the independent evaluator author. This note adds to [evaluator-g6-review-v3.md](evaluator-g6-review-v3.md) and does not replace it.

It records no gate and signs nothing. The coordinator decides whether to re-pin G6 with this aggregate, and runs G7. Revision 3, the recorded G6 aggregate and the first G7 record stay as they are. [gate.md](gate.md), the cases, keys, observations, scoring rules and manifests are unchanged.

## First G7 attempt

G7 ran once with revision 3 (`16cdb9db…0ea7`) after G6 was recorded. All preconditions passed. The record is sealed as incomplete, with the SHA256SUMS digest `2e9d49f5037bee1b791f6f24ceda53ef15569bf8f7e64479c82f366c9dd07002`. It stopped on `ValueError: only links, rows and buttons are actionable`.

**Cause:** the wrapper pass-through control built a `port.Locator` for every element of the start page, headings and text included. The port allows locators only for links, rows and buttons. The control also acted on only the first 12 elements. Its own start-page resets were not compared, and it had no check that it compared anything at all.

## Delta: `evaluator/controls.py` only, `wrapper_pass_through`

- Locators are created only for `Control.LINK`, `Control.ROW` and `Control.BUTTON`.
- Every distinct actionable element of the start page is acted on, not only the first 12.
- Each interaction comes after a compared reset. Every compared step holds:
  - the complete returned observation (route, release, role and all elements, noninteractive ones included), or the exception;
  - the full state snapshot.
- Both sides use the port signatures `reset(*, dataset, role)` and `act(locator, inputs)`. The bare targets and the fixture wrapper match them.
- **Non-vacuity:** a row for a target profile dataset passes only in these conditions:
  - its reset returned an observation;
  - it had at least one actionable element;
  - at least one interaction returned an observation.

  Rows report the step, actionable, acted and noninteractive counts.

Every other file is byte-identical to revision 3. That includes the version string and README, which still say revision 3.

## Pins

| Item | Value |
| --- | --- |
| Revision 4: sha256 of its private `SHA256SUMS` | `d310340bf6a3c6a69468afb3d309288e87ea9e0bef02bf0618878c55616ef16a` |
| Files covered | 21, of which only `evaluator/controls.py` differs from revision 3 |
| Revisions 1–3 (kept sealed, unchanged) | `35ef729d…ca7f`, `803d6bfb…bcb`, `16cdb9db…0ea7` |
| Storage | owner-only directory. Files are mode 0400 and directories 0500 |

## Checks run

| Check | Result |
| --- | --- |
| Ruff lint and format, ty | passed |
| File comparison with revision 3 | only `evaluator/controls.py` differs |
| Seals of revisions 1–4 | all files matched, owner-only and read-only |
| Isolated wrapper pass-through check, sealed revision 4, public synthetic targets, sockets blocked | 12 of 12 rows passed, 0 vacuous, 154 compared steps, 65 actionable elements all acted on, no network attempt |
| Same check with a planted wrapper that drops noninteractive elements from `act` results (in memory) | detected in 12 of 12 rows |

The `g7` command, the other G7 controls, rehearsal, scoring and F were not run.

## Command after re-pinning G6 (not run)

```sh
env -i PATH="$PATH" HOME="$HOME" uv run --frozen python -I -B <evaluator>/driver.py g7 --repo . --authorized-g7 --evaluator-sha256 d310340bf6a3c6a69468afb3d309288e87ea9e0bef02bf0618878c55616ef16a --out <new G7 record dir>
```
