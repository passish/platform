# Public scenario: harbor-desk 4.6 with Cancel booking

This file is a **deviation from the original P restriction**. It was added after the G3 attestation (`2490c97`) and before any case in either stratum was generated.

## Why it is needed

The README restricts P to the target defaults and to the release and label sets that already appear in public scenarios. The coordinator supplied the existing public harbor label sets: `harbor-desk 4.3` and `harbor-desk 4.6`, both of which rename `Confirm reservation` to `Book berth`. Neither renames a control on the cancellation path.

The P masked-regression case for harbor needs exactly that. `effects.md` defines a masked regression as a relabel combined with `cancellation_works=False`, so the relabel must fall on the harbormaster's cancellation path. The coordinator chose to resolve this by adding the public definition below.

## Definition

- **Release and label set:** release `harbor-desk 4.6`, with `Cancel reservation` renamed to `Cancel booking`. The machine-readable form is [scenario-harbor-desk-4.6-cancel.json](scenario-harbor-desk-4.6-cancel.json).
- **Role and starting state:** a harbormaster, with a confirmed reservation provisioned by the evaluator-owned fixture wrapper on a fresh base.
- **Effect templates:** the original H-CAN predicate is preserved. H-CAN-0 is required when `cancellation_works=False`.
- **Separate from the existing set:** the existing public reservation example (`harbor-desk 4.6`, `Confirm reservation` renamed to `Book berth`) stays a separate label set.

## Status and limits

This is new public metadata. It is not a historically used label set.

It does not change any frozen file, count, role or scoring rule. The release and this label set are excluded from stratum F, and they are included in G5 overlap verification.
