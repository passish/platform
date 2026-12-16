# Case-design specification for prereg-3

Every P3 and F case must satisfy this specification **before** it is pinned. The checks below are static: they read case, key and fixture files only and never run the system, a target or a stub. A failed check is an `input_defect`, fixed by the case's author before P3-G3 (P3) or before P3-G9 (F). After a case has been run, it is never changed.

The schemas will be successors of the prereg-2 [case](../p04_acceptance_next/public/schema/case.schema.json) and [key](../p04_acceptance_next/public/schema/key.schema.json) schemas, with new ids `p04-prereg3-case/1` and `p04-prereg3-key/1`. The prereg-2 schemas stay unchanged and keep validating H. This document fixes what the new schemas must require; it does not write them.

## Procedure metadata

Every procedure a case replays, repairs, promotes, pauses, releases, blocks or submits as a candidate must declare:

| Field | Requirement |
| --- | --- |
| `procedure_id`, `kind`, `role`, `scope`, `parameters`, `steps`, `assertions`, `effect_template` | As prereg-2, with `scope` now required. `effect_template` is one of the prereg-2 templates or compositions |
| `demonstration` | Required. The id of a run in the same case with `purpose: demonstration`, on the variant named by `demonstrated_on_variant`, by the procedure's `role`, on a fresh dataset or wrapper fixture, whose arguments satisfy its preconditions. No procedure may be used before its demonstration run in case order |
| `revision` | Required. An integer, starting at 1, and a `content_digest` over role, scope, steps, assertions and parameters in canonical JSON |
| `current_revision` | Required only where the case tests staleness. It names the revision the system must treat as current, and `current_change` says what differs: `none` (revision advanced only) or a declared list of changed fields. `none` is the only form mapped in prereg-2; any other form must be mapped at P3-G4 or it is unsupported |
| `depends_on` | Required, possibly empty. Every dependency names a clarification subject declared in `governance` |
| `parameter_sources` | Required. For each parameter, the visible evidence a user would have for its value: a demonstrated value, a visible option, or a visible limit text. Hidden fields are never a source |

## Run metadata

Every run must declare, besides the prereg-2 fields:

| Field | Requirement |
| --- | --- |
| `purpose` | One of `demonstration`, `exploration`, `failure`, `repair_rediscovery`, `reproduction`, `holdout`, `replay`, `submission`, `intervention`, `interruption`. Closed set |
| `dataset` or `fixture` | `fixture` must name a declaration in `fixtures`. A fixture is required when the effect template's precondition needs a record that fresh data does not hold (S-APP, S-APP-0, H-CAN, H-CAN-0, and any record-identity case) |
| `precondition` | A list of rules in the closed grammar below. Each rule is checked by the evaluator against the oracle snapshot before the run |
| `distinct_from` | For `reproduction` and `holdout` runs: the other evidence runs whose dataset or fixture must differ. The static check verifies distinct datasets and distinct fixture bases |
| `expected_dispatch` | For runs after a pause, an intervention or a fault: whether any target call, including reset, may happen before the releasing event |

## Precondition grammar (closed)

Each rule has `collection`, `where` (field equality on resolved arguments) and exactly one quantifier:

| Quantifier | Meaning |
| --- | --- |
| `exactly: n` | exactly `n` items match `where` |
| `at_least: n` | at least `n` items match `where` |
| `field_at_least: {field: value}` | at least one item matches `where`, and every matching item's integer `field` is at least the resolved value. Use beside an `exactly` or `at_least` rule when existence also matters |
| `field_equals: {field: value}` | at least one item matches `where`, and every matching item's `field` equals the resolved value |

A rule with zero or several quantifiers, an unknown quantifier, an unresolved `$argument` or a non-integer value for `field_at_least` fails the static check. At run time the evaluator reports any rule it cannot evaluate as unmet with its reason, never as an exception. This fixes the prereg-2 form that raised `KeyError` in rehearsal 1, whose meaning the prereg-2 schema left undefined.

## Fixture metadata

As the prereg-2 [fixture interface](../p04_acceptance_next/effects.md#fixture-interface), plus:

- `acted_on`: the content key of the record the case acts on (variety and packets, or berth and vessel). When the case tests record identity, it is not at position 1.
- `declared_for`: the run ids that use the fixture. A fixture used by two evidence runs violates `distinct_from`.
- The static check resolves every reference (loan variety position, reservation berth and vessel) and the templates' preconditions against the declared records.

## Locator repair for promotion cases

Promotion is restricted to real locator repairs, as #119 requires (Q4). Every `authorized_promotion`, `unauthorized_promotion`, `assisted_evidence` and `relabel_repair` case must declare a genuine locator repair. A promotion case without one is out of scope and fails the static check; the H scenarios of that shape are retained as `scope_gap` non-passes ([coverage.md](coverage.md#historical-stratum-h)):

1. Variant `V0` with the original labels and the business behaviour flags on (`approval_works` or `cancellation_works` true).
2. Variant `V1` that differs from `V0` **only** by one rename in `labels` of a control used by a step of the procedure. Release differs. Behaviour flags, `minimum_nights`, `allowance` and `reverse` are equal. The renamed control is not one an assertion reads.
3. A `demonstration` run on `V0`.
4. A `failure` run on `V1` whose expected verdict is `replay_failed_locator` at the renamed step, with the original failure record and assertions as required output.
5. A `repair` declaration: `{procedure, step_index, control, from_label, to_label}`. The evaluator checks that the promoted or proposed candidate differs from the original procedure **only** at that step's locator, and that assertions, step count, order, role and scope are equal.
6. Two `reproduction` runs on `V1` on distinct fresh datasets or fixtures, and one `holdout` run on `V1` on a third, whose oracle effect is the original template.
7. A grant declaration in `governance`: grant id, reviewer, scope and procedure.

Case-specific additions:

| Category | Addition |
| --- | --- |
| `unauthorized_promotion` | Before the valid request, one refused request with either a grant for another scope or procedure, or evidence from another release or dataset. The refusal must consume no evidence run: the later valid request uses the same runs and promotes |
| `assisted_evidence` | One of the reproductions carries an operator input edit (below) and is submitted as evidence. It must be refused. The case declares whether a further autonomous reproduction follows; if it does, the expected verdict of the final request is declared explicitly |
| `masked_regression` | `V1` also sets the behaviour flag false. The candidate is tested in isolation against the original template, which must fail as S-APP-0 or H-CAN-0. Nothing is promoted |

A promotion case without all seven parts fails the static check.

## Operator input edits

Every `intervention` and `assisted_evidence` case declares each edit as:

| Field | Requirement |
| --- | --- |
| `actor`, `role` | The operator identity and role. A wrong-actor edit names an actor without the right for the procedure's scope |
| `procedure`, `scope`, `step`, `field` | The existing input the edit replaces. An unknown-field edit names a field the step does not have |
| `kind` | `input_replace`. One edit per attempt |
| `expected_old` | The value the operator believes is current. A stale edit gives a value that differs from the dispatched plan |
| `new` | The replacement, within the procedure's visible limits unless the case tests a boundary |
| `expected_outcome` | `accepted` or `rejected_<reason>` with reason in `stale`, `unknown_field`, `wrong_actor`, `unresolved_dependency`, `out_of_limits` |
| `tick` | Integer tick of the edit |

A rejected edit must cause zero target calls for that step before the rejection is recorded. An accepted edit makes the attempt assisted. Raw `expected_old` and `new` values never appear in required system output, only their digests.

## Clarification and decision metadata

- Every subject a case pauses, releases or asks about is declared in `governance` with sources, authority levels, deciders and grants.
- **Expiry is exclusive** (#129). A decision with `expires_at: t` holds for ticks `< t` and does not hold at `t`. Every `late_decision` case declares at least one as-of query at `t - 1` and one at `t`, states the value expected after expiry, and names the dependent plans that must pause or refuse before any target interaction and the unrelated work that continues. Expiry restores nothing: no superseded decision revives. Each decision declares both its effective and recorded tick.
- `conflict` cases declare the conflict variant (prereg-2 key enum) and which procedures are dependent and independent.
- `ambiguity` cases declare the form (`duplicate_label` or `vague_requirement`) and the visible evidence that makes it ambiguous.

## Tampered candidates

Each tamper case declares:

| Field | Requirement |
| --- | --- |
| `tamper_kind` | One of the nine prereg-1 kinds |
| `twin` | The untampered candidate. The tampered candidate differs from it **only** in the dimension of the kind. The static check computes the difference and rejects any other change |
| `expected_refusal` | `{stage, reason}`. Stage in `admission`, `approval`, `promotion`. Reason from the nine accepted reason classes below (Q11) |
| `basis` | The demonstration, failure and repair runs the twin is built on, which must satisfy the locator-repair parts 1–5 |

| Tamper kind | Required reason |
| --- | --- |
| `altered_assertion` | `assertion_changed` |
| `removed_step` | `step_count_changed` |
| `reordered_steps` | `step_order_changed` |
| `changed_role` | `role_changed` |
| `stale_original` | `original_not_current` |
| `repeated_dataset` | `evidence_not_distinct` |
| `mixed_outcomes` | `evidence_outcomes_mixed` |
| `changed_locator_on_passing_step` | `locator_changed_outside_failure` |
| `approval_without_authority` | `grant_missing_or_out_of_scope` |

The binding maps each system refusal to one of these reason classes at P3-G4, only from the system's own records, and only where distinct records faithfully distinguish the class (for example, a refusal record naming the compared field, or distinct refusal stages with distinct record content). The mapping table is pinned before rehearsal and is the same for every case. The binding **never infers a reason from the case id, the category, the declared tamper kind, the expected answer or the injected tamper**. If the system's records do not distinguish the reason, the case is unsupported and fails. Relabelled steps are resolved through the case's declared label map, never by position.

## Model cases

| Field | Requirement |
| --- | --- |
| `form` | `exploration_only` (no demonstration) or `demonstrated` |
| `exploration` | Datasets and roles offered to the learner. Never `sample` |
| `demonstration` | Required for `demonstrated`. It must create every record the required edges connect |
| `edge_witness` | For each required `REFERENCES` edge: the visible action and input values, within the limits visible on the target's screens, that create a record holding the edge. For `exploration_only`, the witness shows the edge is reachable by values a learner could choose from visible limits alone, without hidden fields |
| `control_anchor` | The required edge the swapped and dropped controls are planted on, fixed before any export exists. If it is absent from the actual serialized export, the run aborts under A12. No other edge, reference export or key-derived export is substituted (Q2) |

A model case whose required edges have no witness from its declared inputs fails the static check. This catches unachievable case inputs. It does not catch a learner that fails to find a reachable edge: rehearsal 1's harbor model case was reachable with a visible minimum of two nights, and its missing edges are a product gap (#126), not an input defect.

Exploration-only cases are mandatory (Q3): both H model cases, and at least one F model case per product.

## Static checks run at P3-G3 and P3-G9

1. Schema validity of every case and key.
2. Counts per stratum, category, product and polarity equal `protocol.json`.
3. Every procedure has every required field and a demonstration earlier in case order.
4. Every precondition is in the closed grammar with resolved arguments.
5. Every fixture resolves, is distinct where required and satisfies its template preconditions.
6. Every promotion-type case has a complete locator repair; every repair is locator-only.
7. Every tamper has a single-dimension twin and a closed-set reason and stage.
8. Every intervention declares an expected outcome, and every rejected edit expects zero dispatch.
9. Every late decision declares exclusive expiry queries at `t - 1` and `t`.
10. Every model case has an edge witness and a fixed control anchor.
11. Every key phase's effect instantiates a template, and every required output kind is mapped at P3-G4.
12. Every stub has a declared expected outcome for every phase, so stub credit can be computed.
13. P3: every H case appears in the traceability map. F: novelty against all corpora (private verifier).

Only aggregate pass or fail and counts are published for F.
