# Gate before executing protocol p04-acceptance-112-prereg-2

Status: **G1 through G5 recorded.** G6 through G9 remain open. Conditions are recorded strictly in the order G1 to G9, and each one before the step that depends on it. Generation needs G1–G3. Rehearsal needs G1–G7. The single private execution needs G1–G9. Nothing here authorizes generation, rehearsal, execution, scoring or publication.

| # | Before | Condition | Record |
| --- | --- | --- | --- |
| G1 | anything below | The combined learner, replay, clarification, promotion, intervention and interruption code is merged or tagged at one named commit. Each contract has its own id. One freeze manifest lists sha256 values for every file. The targets are unchanged from `b0f73ae`. | Local experiment tag `p04-acceptance-112-prereg-2-local` at `8b0c678cfbeed97b6ba391cc149512ee92bb90ea`. [Manifest](freeze-1.json) SHA-256 `4d199d236595f7cb001bad012f12f666e6b310c56b36b0c63d12aea6cf334bcf`. All 87 file hashes matched. No target changes since `b0f73ae`. |
| G2 | G3 | The frozen contract checks pass at that commit in an isolated archive. The exact command, counts and any failing or skipped checks are recorded. The implementers' own public controls for #119–#121 run here, not in stratum P. | Isolated archive check below. |
| G3 | generation | **Pre-generation attestation.** The clean-context case author names the reviewed protocol commit and attests that its inputs are only that protocol, the target source and the fixture interface in `effects.md`, and that it has not read the frozen implementation, its tests, its controls, prereg-1 private material or any rehearsal, stub or execution output. No F material exists when this is recorded. | [Author attestation](author.md) before generation. The [public cancellation variant](public/scenario-harbor-desk-4.6-cancel.md) was added after attestation and before generation as a documented deviation. |
| G4 | G5 | **Post-generation pinning.** F is sealed privately, owner-only and read-only. The public record holds only the aggregate manifest hash and the counts per stratum, category and product, which match `protocol.json`. Seeds, fixture ids, keys, verdicts and per-case digests stay private. P is committed publicly with its digest. | [Public register](public/manifest.json) verified for both revisions. Counts and schema checks passed for 54 public cases and 87 fresh cases with their keys. The public digest stayed unchanged. Both private seals verified. Revision r2 is current. |
| G5 | G6 | **Independent overlap verification.** A verifier other than the case author finds no F release or label set in any public scenario, test or document. Only pass or fail and the number of compared variants are published. A regeneration repeats G4 and G5. | First check failed across 118 variants. After regeneration and renewed G4 verification, r2 passed across 118 variants. |
| G6 | G7 | The private evaluator, the fixture wrapper and the initial binding are pinned by sha256. Binding revisions made during rehearsal are pinned at G8. The accepted fixture id form is recorded. Every verdict and required system output maps to an observable record of the frozen system, or is listed as unsupported, and its cases count as failures. No simulated approval is used. | Not recorded |
| G7 | rehearsal | Evaluator validity on synthetic material: self-check, 18 model controls, 12 record controls, wrapper starting-state checks, and wrapper pass-through equal to the bare target byte for byte. | Not recorded |
| G8 | G9 | **Final public rehearsal.** All 54 P cases ran end to end with zero binding errors. All three stubs met their predicted failures on P. The freshness control was refused. Every rehearsal and binding revision is kept. The final rehearsal output and binding are pinned. | Not recorded |
| G9 | execution | All pins, the F seal and permissions re-verified. Only synthetic in-memory targets, no network, external service, production data or real credential, per-case reset, isolated stub copies of F, and separate sealing of results and diagnostics. Owner sign-off with date naming the exact staged tree. One execution only, no retries. | Not recorded |

If the frozen code changes after G1, every later condition is void. Any generated F material is discarded, and a new protocol id is required. An execution that started before G9 is invalid for acceptance, and its records are still kept and reported. Prereg-1, both trials and their records stay unchanged.

## G2 archive check

The coordinator extracted `git archive 8b0c678` outside the worktree and used the locked worktree Python environment from the archive root. The command below uses `$py` for that interpreter.

```sh
"$py" -B -m pytest -q -p no:cacheprovider tests/test_p04_{contracts,discovery*,replay*,promotion*,clarification*,resilient_replay*,integration*}.py
```

All 237 tests and 322 subtests passed. No tests failed or skipped. An initial run selected the same tests by excluding the 17 storage tests. Storage is outside the combined replay contract. Neither run used P or F cases.
