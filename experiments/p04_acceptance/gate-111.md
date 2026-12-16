# Mandatory #111 freeze gate before executing protocol p04-acceptance-112-prereg-1

Status: **PENDING. Not recorded. No execution is permitted.**

This gate is separate from the protocol and was not met when the protocol was registered. [#111](https://github.com/passish/platform/issues/111) is still in progress. The protocol may be executed only after an owner records every item below in a new commit that changes nothing else.

| # | Condition | Record |
| --- | --- | --- |
| G1 | #111 work is merged or tagged at a named commit. The procedure and claim contract has its own contract id and a freeze manifest with sha256 values for its files. | pending |
| G2 | The #111 contract checks pass at that commit. The exact command and its output summary are recorded. Failing or skipped checks are listed. | pending |
| G3 | Every file in [digests.json](digests.json) still has its pinned sha256, apart from the files marked "re-pinned at the #111 gate". Their new hashes are recorded here. Any change to the discovery manifest, learner files or targets voids this protocol. A new protocol id is then required. | pending |
| G4 | The private evaluator and the #111 binding exist and are pinned by sha256. The binding maps demonstrate, parameterize, replay, propose repair, review, promote, claim write and query, intervention and incomplete-run records onto #111 APIs. Each verdict in the protocol is mapped to an observable record. A verdict with no mapping is recorded as unsupported, and its cases count as failures. | pending |
| G5 | The private checksums verify (`shasum -a 256 -c SHA256SUMS`). The files are still read-only. No case, verdict, effect or key entry has changed since registration. | pending |
| G6 | The evaluator self-check and all 18 validity controls pass before any learner or #111 output is scored. | pending |
| G7 | Only synthetic in-memory targets are used. There are no external side effects, production data, credentials or network calls. Every target is reset after each case. | pending |
| G8 | Owner sign-off with date. Execution may start only after this sign-off. | pending |

If #111 changes its contract after G1, the gate must be recorded again. Results from an execution that started before this gate was recorded are invalid for acceptance. They must still be kept and reported.
