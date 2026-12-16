# Prereg-2 case strata: public record

This directory holds the public output of the case author for `p04-acceptance-112-prereg-2`. The cases were written from the protocol at `8b0c678`, the target source and the fixture interface, under the G3 attestation in [../author.md](../author.md). This record is **G4 input for the coordinator. It is not a signed gate.**

## Contents

| Path | What it is |
| --- | --- |
| `cases/` | The 54 P cases, one JSON file per case |
| `keys/` | The independent expected key for each P case, kept separate from the case |
| `schema/case.schema.json`, `schema/key.schema.json` | JSON Schemas (draft 2020-12) that every P and F case and key validates against |
| `SHA256SUMS` | sha256 of every file under `cases/` and `keys/`. The P digest is the sha256 of this file |
| `manifest.json` | The P digest, the aggregate F manifest digest, and counts per stratum, category and product |
| `scenario-harbor-desk-4.6-cancel.*` | Public metadata added after G3, a recorded deviation (see that file) |

The F stratum (87 cases with their keys) is sealed privately, owner-only and read-only. Only its aggregate manifest digest and counts are published here. Seeds, fixture ids, per-case digests, keys and verdicts stay private until results are final.

## How a case reads

- **`variants`:** target constructor arguments only: release, labels, the business limit, whether approve or cancel takes effect, and element order.
- **`procedures`:** what was demonstrated. Steps locate controls by visible label. Each step label is either a literal or `{"arg": name}`, filled from the run's arguments.
- **`runs`:** each run names its procedure, purpose, role and variant, a primary dataset with arguments, two backups in a fixed order, and the oracle preconditions that decide when a run moves to its backup.
- **`fixtures`:** wrapper declarations as defined in `effects.md`. Each fixture id is an opaque `fresh-<n>`, distinct from its base and from every dataset.
- **`governance`:** grants, knowledge sources, decisions, promotion requests and tampered submissions. These are experiment inputs, not authenticated identities.

Each key lists ordered **phases**. A phase gives the expected verdict, an effect-template instance from `effects.md` (`$name` refers to the run's arguments), the required system outputs and the checks on recorder context. A case passes only if every phase passes under the protocol's pass rule. `S-ADD+S-APP` and `H-REG+H-RES` compose two templates for the two-write procedures used in the interruption cases. For an interrupted run, the expected effect is only the first write.

## Derivation notes and caveats

- **Public variants in P.** P uses the target defaults and these public identifiers supplied by the coordinator: `seed-library 1.1` and `1.3`, which rename `Approve loan` to `Confirm loan`; `harbor-desk 4.3` and `4.6`, which rename `Confirm reservation` to `Book berth`; and the post-G3 `harbor-desk 4.6` set that renames `Cancel reservation` to `Cancel booking`. Business limits and element order stay at the defaults. The only other constructor argument changed is `approval_works` or `cancellation_works`.
- **REFERENCES key.** The discovery-model key is derived from the target source alone. Each required or permitted edge carries its evidence. It is expressed against the targets' collections and visible labels, because the learned-model schema was not an input.
- **Fresh contents.** The contents of fresh datasets were recomputed by reimplementing the targets' deterministic `fresh-<n>` construction from the source text. The targets were not imported or run. The evaluator's independent starting-state check is the authority. A mismatch moves a run to its backup.
- **Not yet mapped.** Verdict names and record kinds are the case author's vocabulary. They are mapped to the frozen system at G6, or listed there as unsupported.
- **Validation only.** Nothing here has been run, rehearsed or scored.
