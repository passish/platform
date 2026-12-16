# Gate before executing protocol p04-acceptance-112-prereg-2

Status: **unsigned template.** No condition below is recorded. Case generation needs G1–G3. Rehearsal needs G1–G4. The single private execution needs G1–G9.

| # | Condition | Record |
| --- | --- | --- |
| G1 | The combined learner, replay, clarification, promotion, intervention, interruption and fixture code is merged or tagged at one named commit. Each contract has its own id. One freeze manifest lists sha256 values for every file, including any fixture seam added to the targets. | Not recorded |
| G2 | The frozen contract checks pass at that commit in an isolated archive. The exact command, counts and any failing or skipped checks are recorded. The implementers' own public controls for #119–#121 run here, not in stratum P. | Not recorded |
| G3 | The case author attests to having read only this protocol, the target source and the fixture seam's interface, not the frozen implementation, its tests or its controls. F is generated privately and P publicly. A public digest file pins every F and P checksum, all seeds and all fixture ids. Counts match `protocol.json`. | Not recorded |
| G4 | The private evaluator and the binding are pinned by sha256. Every verdict and every required record maps to an observable record of the frozen system. Unmapped verdicts are listed as unsupported, and their cases count as failures. No simulated approval is used in F. | Not recorded |
| G5 | All pins and private checksums verify, with owner-only read-only permissions. The overlap check finds no F release or label set in any public scenario, test or document. No case, key, verdict or effect has changed since G3. | Not recorded |
| G6 | The evaluator self-check, the 18 model controls and the 12 record controls pass on synthetic records before any system output is scored. | Not recorded |
| G7 | The final public rehearsal ran all 54 P cases end to end with zero binding errors, all three stubs met their predicted failures, and the freshness control was refused. Every rehearsal and binding revision is kept. The final rehearsal output is pinned. | Not recorded |
| G8 | Only synthetic in-memory targets. No network, external service, production data or real credential. Each target is reset per case. Results and diagnostics are sealed separately outside the repository. | Not recorded |
| G9 | Owner sign-off with date, naming the exact staged tree. One execution only, no retries. | Not recorded |

If the frozen code changes after G1, every later condition must be recorded again and any cases generated must be discarded and regenerated under a new protocol id. Results from an execution that started before G9 are invalid for acceptance and must still be kept and reported.
