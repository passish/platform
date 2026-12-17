# Gate before executing protocol p04-acceptance-112-prereg-3

**P3-G1 through P3-G3 recorded.** Rehearsal and fresh case generation remain closed.

Gate ids carry the `P3-` prefix so they cannot be confused with prereg-2's G1–G9, which stay as recorded in [the prereg-2 gate](../p04_acceptance_next/gate.md). Each condition is recorded before the step that depends on it, strictly in order.

| # | Before | Condition | Prereg-2 equivalent | Record |
| --- | --- | --- | --- | --- |
| P3-G0 | anything below | Design reviewed. Decisions on Q1–Q12 recorded in [review.md](review.md). Final review confirms README, case-design, coverage, gate and `protocol.json` agree. Coordinator review recorded with date | design reviewed | Phase 4 coordinator, 2026-12-16, revision 3 |
| P3-G1 | P3-G2 | Combined system freeze at one named commit with a freeze manifest of sha256 values. The record states whether the #126 numeric exploration, #127 operator input-edit and #129 decision-expiry revisions are included. Targets unchanged from `b0f73ae` | G1 | [System manifest](system-g1.json) at `f7485a1676fc0265951d57c8526b5543b5b45174` with 209 files. Includes #126 numeric discovery 1, #127 operator edits 3 and #129 expiry 1.1 through #134 governed replay. Target tree identical to `b0f73ae`. Manifest SHA-256 `299fe276e67b56003d48189a7119b8d04346744c6e604876bf6087848810ee95` |
| P3-G2 | P3-G3 | Frozen checks in an isolated archive: exact command, counts, failures and skips. Implementers' own controls run here, never in P3 or H | G2 | [Archived checks](#archived-checks) on the P3-G1 system. 530 tests and 1,167 subtests passed. No failures or skips. |
| P3-G3 | P3-G4 | A public case author, who is not the protocol, evaluator, binding or system author, writes 54 P3 cases and the H traceability map from this design, the target source and the fixture interface only. All [static checks](case-design.md#static-checks-run-at-p3-g3-and-p3-g9) pass. P3 committed publicly with its digest. H pinned by the prereg-2 public digest | part of G3–G4 | [Public cases and trace](public/README.md) at `71d2157`. [Static review](#public-case-review) passed. SHA-256 of `public/SHA256SUMS` is `b3ed8cd6f6acd6813d4cf2d931f7ccd5c515226252bdb14322eb8af7f69603f4`. |
| P3-G4 | P3-G5 | Evaluator, fixture wrapper, start checker, binding and the three stubs pinned. Every verdict, refusal reason, record kind and precondition quantifier mapped to an observable record of the frozen system or listed as unsupported. Every stub supports every P3, H and F case shape (no stub is unsupported anywhere) | G6 | Not recorded |
| P3-G5 | capability rehearsal | At P3-G5 use disposable synthetic learner probes for both products. Repeat the controls on copies of every actual model export in rehearsal and execution. Missing anchors abort under A12. Verify evaluator validity on synthetic material including self-check, 18 model controls (SELF plus eight mutations per product, planted on copies of actual serialized exports; a missing anchor aborts under A12, no substitution), supplementary key-derived synthetic checks reported separately without control credit, 16 record controls, precondition grammar controls, wrapper starting-state and pass-through checks, tamper single-dimension checks | G7 | Not recorded |
| P3-G6 | P3-G7 | **Public capability rehearsal** on all P3 and H cases with stubs, tamper twins, freshness and model controls. Final rehearsal pinned: zero binding errors, zero open `input_defect` or `evaluation_defect` items, every stub's credit earned by exercise, every P3 tamper twin accepted for review, freshness refused for both products, every `product_gap` listed with record evidence. Apply F21 to historical input defects and scope gaps. Keep every rehearsal | G8 | Not recorded |
| P3-G7 | P3-G8 | **New freeze.** System unchanged since P3-G1 (otherwise void from P3-G1). Final evaluator, binding, wrapper, stubs, case-design specification and schemas pinned together. **Zero open `product_gap` items.** If any is open, the protocol stops here; the only route is a system revision and a new freeze from P3-G1. No override exists, automatic or by sign-off (Q8) | none (new) | Not recorded |
| P3-G8 | P3-G9 | **Fresh case author.** A new clean-context author, who has no other role and has not read the system, its tests or controls, prereg-1 or prereg-2 private material, any rehearsal, stub or execution output, attests its inputs (this design at the P3-G7 commit, the target source, the fixture interface) before any F material exists. Then F is generated privately, sealed owner-only and read-only, and only the aggregate manifest hash and counts are published | G3 and G4 | Not recorded |
| P3-G9 | execution | A private independent verifier, holding no other role, runs the static checks and the novelty checks against every corpus, including the sealed prereg-2 F. Only pass or fail and counts are published; nothing from prior F is published (Q9). Any defect is fixed by the F author regenerating, then P3-G8 sealing and P3-G9 are repeated. Then all pins, seals and permissions re-verified, environment conditions confirmed (synthetic in-memory targets only, no network, external service, production data or real credential, per-case reset, isolated stub and twin copies, separate sealing of results and diagnostics). Owner sign-off with date naming the exact staged tree. One execution only, no retries | G5 and G9 | Not recorded |

If the frozen system changes after P3-G1, every later condition is void, any F material is discarded, and a new protocol id is required. A change to the case-design specification after P3-G7 voids P3-G7 onward. An execution started before P3-G9 is invalid for acceptance, and its records are still kept and reported.

Prereg-1, prereg-2, rehearsal 1 and their records stay unchanged.

## Archived checks

After recording P3-G1 in `56e1801`, the coordinator extracted the named system commit into a new temporary directory. All 209 files matched the SHA-256 values in `system-g1.json` before testing. The archive had no working copy metadata and used its own environment with CPython 3.15.3 and uv 0.13.15.

```sh
stage=$(mktemp -d)
base=$(git rev-parse 56e1801^)
git archive "$base" | tar -x -C "$stage"
# Check each extracted file against the P3-G1 manifest before running tests.
( cd "$stage"; uv run --offline --frozen --all-packages python -B -m pytest -q -rs $(find tests -maxdepth 1 -name "test_p04_*.py" ! -name test_p04_storage.py | sort) )
```

All 35 learning test files ran. The separate PostgreSQL storage comparison is outside this system freeze. The archive was removed after testing. These are implementer controls and contribute no cases to the independent results.

The historical stratum H retains the prereg-2 public digest `d935c02b1d99b590c31622d6c41933ebe3e55828dcd41f87c019b5ea9e67783a` for `public/SHA256SUMS`. All 108 case and key files matched.

## Public case review

The public author held no implementation, protocol or evaluator role. The [input record](public/inputs.json) discloses automatic context about earlier work. P3 provides public regression coverage only. A separate author with clean context is required for F.

`uv run --frozen python experiments/p04_acceptance_3/public/validate.py --self-test` passed all 13 checks and detected all 37 planted defects. All 115 P3 and 108 H checksums matched. The coordinator compared the 54 pairs directly against the historical keys. Forty-six have identical effect template sets. Two add a model demonstration and six add the failed locator required for a real repair. No historical template was dropped. No fresh dataset identifier was shared with H.

All nine refusal reasons appear once per product in the design. Both evidence tamper kinds and their twins request promotion but are tested at the approval stage. The twin must earn explicit approval. Across both products all 24 evidence and holdout references in those submissions retain the candidate, procedure, role and release. Both repeated datasets retain their backup sequences.

At P3-G4 select variants by their declared identifier even when V1 and V2 share a release. Preserve the target rejection requirement, positive twin records and evidence refusals. Map all phases and stub hypotheses to observable behavior or record a gap. These checks do not establish that the system can execute the cases.
