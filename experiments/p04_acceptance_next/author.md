# Case author record for protocol p04-acceptance-112-prereg-2

## G3: pre-generation attestation

Recorded 2026-12-16, before any F or P case material exists.

- **Protocol:** `p04-acceptance-112-prereg-2`, revision 2.
- **Reviewed protocol commit:** `8b0c678cfbeed97b6ba391cc149512ee92bb90ea`. All inputs below were read as text at this commit with `git show`. No module was imported or run.
- **G1 and G2:** cited from coordinator record `358ba8c`, as the coordinator instructed. The author has not read the outputs of that record. `gate.md` at the reviewed commit still shows G1 and G2 as not recorded. The author relies on the coordinator's statement for their status.
- **Case author:** a separate agent session, dispatched by the coordinator only to write cases. It did not write this protocol and has no other role in it: it is not the evaluator, the binding, the fixture wrapper or any frozen component.

### Exact inputs (sha256 of the file content at the reviewed commit)

| sha256 | Path |
| --- | --- |
| `673eef4e67c23b7f0a537807f692c05bf4b0aecaa4c8bdffd19d5eb5f8af3cdd` | `experiments/p04_acceptance_next/README.md` |
| `2485e48d66956c5455fe27ad2a53fdbf0259126bd3f93a367198f35d73576a9d` | `experiments/p04_acceptance_next/protocol.json` |
| `06e1964d1031fbc35e4bdd8ac6078d84e16846750406a8d674d192452636c08b` | `experiments/p04_acceptance_next/effects.md` (includes the fixture interface) |
| `5f93c7a9735662549da5914b8af4386b1a87381d90e595c1126ae1fdfc27ca05` | `experiments/p04_acceptance_next/gate.md` |
| `1e5b129a377fe9082eaaaba0729eba0112079036df9b101e20c8d723e74693b3` | `experiments/p04_discovery/targets/common.py` |
| `a0f733a7357cc6413811d35ad76098ea72a942cd5ea34d67ee3ddcf78912851f` | `experiments/p04_discovery/targets/seed_library.py` |
| `13298db3c73a4d54f0a3d202fe811dcb4388bd33e56999fd9eae339b2cc06011` | `experiments/p04_discovery/targets/harbor.py` |

### Protocol clarifications supplied by the coordinator (metadata, no further files)

The author asked about four ambiguities before attesting. The coordinator answered them as follows. They are recorded here as supplied metadata, and no further file was read to obtain them.

1. **Public variants for P only.** These public release identifiers exist: `seed-library 1.1` and `seed-library 1.3`, which rename `Approve loan` to `Confirm loan`; `harbor-desk 4.3` and `harbor-desk 4.6`, which rename `Confirm reservation` to `Book berth`. P may use them. F must not use these release strings or label sets. Journeys, effects and expectations are derived independently from the target source.
2. **Discovery model key.** Relationships and aliases are derived from the target source only. The source evidence is stated for each edge, and permitted edges are kept separate from required ones.
3. **Fixture id form.** Fixture ids are opaque `fresh-<n>` ids with unique decimal digits, distinct from every base seed and dataset. The wrapper explicitly provisions the declared base and records, and the starting state is checked independently.
4. **G1 and G2.** These are cited from coordinator record `358ba8c`, as stated above.

### Not read

The author did not read any of the following: the frozen implementation and the learner, knowledge, limits, replay, repair, clarification, promotion, intervention and interruption modules; any test; the implementers' public controls; `experiments/p04_discovery/port.py` or any other discovery file beyond the three target files above; `freeze-1.json`; prereg-1 private cases, keys, bindings, evaluator, diagnostics or sealed records; any public scenario, document or test outside the inputs above; any rehearsal, stub or execution output; issue bodies or comments; other worktrees; and any sibling of the private case directory.

### Disclosed limits of the clean context

- **Automatic context.** The session started with an automatic local memory note. It summarized the prereg-2 design (strata counts, P failures failing under F1, the G1–G9 order, the evaluator-owned wrapper, the separate author) and listed titles of unrelated project pull requests. The session also showed the subjects of recent commits on this branch, which name the integrated P04 work. None of this context contained implementation code, tests, controls, prereg-1 private material, case material or execution output.
- **What the author cannot check.** The author's access to the port types is limited to the names imported by the target source. Element, locator and observation fields are inferred from how the targets use them. Discovery-model edges and aliases are therefore expressed against the target's own collections and visible labels, not against a learned-model schema.
- **No technical guarantee.** As the README says, this attestation is a statement, not a technical guarantee. Overlap with public variants is checked independently at G5.

**Attestation.** No F material exists at the time of this record: no case, seed, fixture, key or verdict. My inputs were only the reviewed protocol above, the target source and the fixture interface in `effects.md`, together with the coordinator's clarifications listed above. I have not read the frozen implementation, its tests, its controls, prereg-1 private material, or any rehearsal, stub or execution output.
