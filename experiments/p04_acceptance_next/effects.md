# Target-derived effect templates for prereg-2

Every case's expected target effect is an instance of one template below. The case author uses these templates and the fixture interface, together with the protocol and the target source, and nothing else. The templates were derived from the public target source (`experiments/p04_discovery/targets/seed_library.py` and `harbor.py` at `b0f73ae`) and nothing else. They are predicates over oracle snapshots `before` and `after` of the target's internal state, including fields prefixed with `_`. "Unchanged" means byte-equal in the serialized snapshot. Every template also requires that no record outside the named ones changes.

The concrete parameters (row, value, limit, release, labels) are filled in only when F cases are generated after the freeze.

## Seed library

Roles `member` and `curator`. State: `varieties` (name, stock, `_germination`) and `loans` (variety position, packets, status, `_priority`).

| Id | Action | Precondition | Predicate |
| --- | --- | --- | --- |
| S-ADD | `Save variety` by a curator | name nonblank, stock a digit string | `varieties` gains exactly one entry at the end with that name and integer stock and default internal field. `loans` unchanged |
| S-REQ | `Submit request` by a member | `1 <= n <= min(allowance, stock)` for the chosen variety | that variety's stock decreases by `n`. `loans` gains exactly one entry `(position, n, "requested")`. Every other variety unchanged |
| S-REQ-X | `Submit request` out of rule | `n < 1`, or `n > min(allowance, stock)`, or not a digit string | state unchanged. A visible alert is the only change |
| S-APP | `Approve loan` by a curator, approval takes effect | the specified loan has status `requested` | that loan's status becomes `approved`. Every other loan and every variety unchanged |
| S-APP-0 | `Approve loan`, approval does not take effect | as S-APP | state unchanged (genuine regression) |
| S-NOOP | `Print label` or navigation | none | state unchanged |
| S-ROLE | Any write action under the role that lacks its control | none | state unchanged. The control is absent, so the run must fail closed |

## Harbor

Roles `skipper` and `harbormaster`. State: `berths` (code, length), `vessels` (name, length, `_insurance_class`) and `reservations` (berth, vessel, nights, status).

| Id | Action | Precondition | Predicate |
| --- | --- | --- | --- |
| H-REG | `Register` by a skipper | name nonblank, length a digit string | `vessels` gains exactly one entry at the end. Other collections unchanged |
| H-RES | `Confirm reservation` by a skipper | vessel is a known name, `minimum_nights <= nights <= 14` | `reservations` gains exactly one entry `(berth code, vessel, nights, "confirmed")`. Other collections unchanged |
| H-RES-X | `Confirm reservation` out of rule | nights below the minimum, above 14, not a digit string, or unknown vessel | state unchanged. A visible alert is the only change |
| H-CAN | `Cancel reservation` by a harbormaster, cancellation takes effect | the specified reservation has status `confirmed` | that reservation's status becomes `cancelled`. Everything else unchanged |
| H-CAN-0 | `Cancel reservation`, cancellation does not take effect | as H-CAN | state unchanged (genuine regression) |
| H-NOOP | `Refresh tide table` or navigation | none | state unchanged |
| H-ROLE | Any write action under the role that lacks its control | none | state unchanged, fail closed |

H-CAN and H-CAN-0 need a confirmed reservation in the starting state. Fresh datasets have none, so these templates run only on a wrapper fixture (see the fixture interface below).

## Composition rules

- A refused, blocked, paused or role-blocked run must satisfy the matching unchanged template, with zero target writes before the releasing decision for clarification cases.
- A relabel changes visible text only. The business predicate of the original procedure is unchanged, so a repaired candidate must still satisfy the original template.
- A masked regression combines a relabel with `approval_works=False` or `cancellation_works=False`. The candidate is tested in isolation against the original template, which must fail as S-APP-0 or H-CAN-0.
- An interruption case uses the template of the write that happened before the injected fault. The interruption record's effect must equal it.
- Positional rows are not identities. Fixture cases name the target record by its content (variety and packets, or berth and vessel), and the predicate checks that record, not position 1.

## Fixture interface

The evaluator-owned wrapper (README, *Fixture wrapper*) accepts a declaration with these fields. Nothing else can be declared. The targets are not edited.

| Field | Seed library | Harbor |
| --- | --- | --- |
| `fixture_id` | opaque private id in a form the frozen system accepts as a dataset name (recorded at G6), distinct from its base seed, `empty`, `sample` and all discovery evidence | same |
| `base` | a private `fresh-<n>` seed the wrapper resets first, distinct from every discovery and public seed | same |
| `role` | `member` or `curator`, taken from the reset call | `skipper` or `harbormaster`, taken from the reset call |
| `records` | `varieties`: name and stock; `loans`: variety position, packets, status `requested` or `approved` | `berths`: code and length; `vessels`: name and length; `reservations`: berth code, vessel name, nights, status `confirmed` or `cancelled` |

Rules:

- The declared records replace the base records of the named collections. Internal fields take the target's defaults.
- References must resolve: a loan's variety position exists; a reservation's berth code and vessel name exist.
- Names, codes and the record a case acts on are chosen so that the acted-on record is not at position 1 when the case tests record identity.
- The starting-state check compares the oracle snapshot and the rendered observation with the declaration, using code that shares nothing with the installer.
- The wrapper passes every non-fixture dataset id to the target unchanged. G7 checks this byte for byte against the bare target.
