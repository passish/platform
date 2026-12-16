# P04 bounded discovery on two unfamiliar applications (#110)

[Issue #110](https://github.com/passish/platform/issues/110) · [Issue #111](https://github.com/passish/platform/issues/111) · [Issue #112](https://github.com/passish/platform/issues/112) · [ADR 0030](adr/0030-governed-learning.md) · [BC02](contexts/bc02.md) · [BC03](contexts/bc03.md) · [BC04](contexts/bc04.md) · [BC05](contexts/bc05.md) · [O021–O028](requirements/o021-o028.md)

Scope: P04, BC02/BC04, with BC03 claims and a BC05 hand-off. Covers [O021](requirements/o021-o028.md#o021), [O022](requirements/o021-o028.md#o022), [O023](requirements/o021-o028.md#o023), [O024](requirements/o021-o028.md#o024), [O025](requirements/o021-o028.md#o025) and [O027](requirements/o021-o028.md#o027). It prepares [O026](requirements/o021-o028.md#o026) and [O028](requirements/o021-o028.md#o028) for #111. The separate [V006 storage trial](p04-storage.md) is in progress.

This page records an offline, deterministic experiment from one host on 2026-12-16. It is experimental evidence. It is not product code, an agent benchmark or release evidence. No model, browser, network, account, shared service or external effect was used. Expectations are public, so none of these results measures performance on unseen applications. That is the job of #112.

## Summary

- A generic learner explores two new resettable synthetic applications only through a visible interaction port. Each run is bounded by an action budget, a depth limit and a per-list row limit.
- The learner, its typed model, the port and the limits were frozen in commit `a858f43` before either target existed. A hash manifest (`experiments/p04_discovery/freeze.json`) pins them. One deviation, [1.1](#deviations), was recorded after the targets ran.
- On both targets the separate evaluator found every expected screen, entity, state, relationship, permitted role action and question. It reported no unexpected screens or entities, and all four negative controls passed. The evaluator reads only the learner's plain export.
- Disagreeing explanations open a question with competing explanations, sources, impact and qualitative confidence. Only the dependent assertion is blocked; the independent postcondition still runs and passes.
- Only an actor with authority for that subject can approve an answer. Any other answer is stored as feedback. A late correction must name the decision revision it read.
- A relabel in a new release revises the same semantic action and keeps the failed demonstration step. A genuine regression, where the behavior changed, is not treated as a relabel. Evidence from an older release does not verify the current one.

## Freeze and deviations

| Contract | Commit | Change |
| --- | --- | --- |
| `p04-discovery-learner-1` | `a858f43` | Port, limits, model, knowledge and learner frozen. Contract tests used a tiny generic port double only. |
| `p04-discovery-learner-1.1` | `16b7848` | Deviation 1.1, described below. |

<a id="deviations"></a>Deviation 1.1: the harbor target has two explanations for one subject. That exposed a duplicated `decision:` reference in `Session.drafts()`. The fix de-duplicates that projection only. Discovery, probing, gating and the model are unchanged. The fix was found by a target test, which is recorded here rather than hidden in a re-freeze.

## Components and boundaries

| Path | Role | May import |
| --- | --- | --- |
| `experiments/p04_discovery/port.py` | Visible interaction port: `Observation`, `Element`, `Locator`, `Profile`, `Application` | standard library |
| `experiments/p04_discovery/limits.py` | `Limits` and the action `Budget` | standard library |
| `experiments/p04_discovery/model.py` | BC02 typed concepts and relationships with immutable revisions | ADR 0030 `Scope` |
| `experiments/p04_discovery/knowledge.py` | BC03/BC04 hypotheses, questions, authority, assertion gate | ADR 0030 claims journal |
| `experiments/p04_discovery/learner.py` | Generic exploration, probing, derivation, verification, projections | the above, ADR 0030 procedure contract |
| `experiments/p04_discovery/targets/` | Seed library (A) and harbor berth desk (B) | port only |
| `experiments/p04_discovery/evaluation/` | Expectations and scorer over the export | evaluation only |

Tests enforce these boundaries with an AST import check. A vocabulary check also confirms that no frozen learner file contains target terms.

## Visible port

`Application.profile()` returns the registered roles and the resettable datasets. `reset(dataset=, role=)` returns the first `Observation`. `act(Locator, inputs)` returns the next one. An observation holds the route, the visible release marker, the signed-in role and ordered elements. Element kinds are heading, text (label and value), link, row (with href), button, field (markup name, input kind and options) and alert. A locator is a control kind plus a visible label. It raises `LocatorError` unless exactly one element matches.

The learner never receives domain keys, hidden record fields, expected results or target code. Its only other input is demonstrations: visible journeys from a named source. These can carry structured explanations of a numeric bound on a submitted field (O021).

## Derivation rules

| Concept | Rule | Key |
| --- | --- | --- |
| Screen | A route template where any segment containing a digit becomes `{id}` | `screen:/varieties/{id}` |
| State | Separate dimensions per screen. Data is empty or populated (rows); an alert is shown or absent | `state:/loans:data=empty` |
| Action | Source screen, control kind, observed effect (navigate, create, update, reject, none) and destination. The label is a revisable attribute | `action:/loans/{id}\|button\|update\|/loans/{id}` |
| Entity | A template `/<collection>/{id}` | `entity:loans` |
| Attribute | A text label on the entity's detail screen | `attribute:loans.variety` |
| Field | A form field's markup name on its screen | `field:/varieties/{id}/request#packets` |
| Role | A registered identity that was observed performing an action | `role:curator` |

Relationships are typed and check their endpoint kinds. The kinds are `offers`, `leads_to`, `creates`, `updates`, `shows`, `has_attribute`, `inputs`, `references`, `permits` and `has_state`. A field or attribute `references` an entity when every observed value is a row title of that entity. Endpoints pin exact concept revisions. A baseline pins every current revision, so a later relabel cannot rewrite an earlier baseline or relationship.

Every revision lists the evidence ids that produced it. Corroborating evidence for unchanged content goes to a separate support log and creates no new revision. Writes name the revision they read, and the model rejects stale writes. If one effect signature shows two labels within a single release, the learner keeps two label-qualified actions instead of merging them.

## Hypotheses, questions and clarification

A demonstrated bound is a hypothesis. The learner tests it with bounded probes: the stated value, the value just outside it, then at most `max_probes` further steps to locate the observed bound. Each result records its support, counterexamples and tested conditions (role, dataset, release), as O025 requires.

When explanations for a subject disagree, a question opens. It records the subject, the explanation keys, the sources, the impact (the dependent assertion keys), an optional owner and a confidence value. Confidence is qualitative: either `uncorroborated` or `observation favors one explanation`. The learner never picks a winner.

Statements, probe observations, feedback and decisions are written to the ADR 0030 journal under distinct keys. A query therefore returns every alternative with its provenance.

Assertions are of two kinds. A postcondition depends on no rule. A bound assertion depends on its subject. The gate blocks a bound assertion while its question is open or no approved decision exists. An authorized answer writes an `approved` decision revision and queues the dependent assertions for verification. Any other answer is written as `observed` feedback, and the question stays open (O024).

## Results

Run on 2026-12-16 with default limits (budget 2000, depth 6, two rows per list, six probes).

| Target | Actions used | Evidence records | Concepts | Relationships | Expected items found | Negative controls |
| --- | --- | --- | --- | --- | --- | --- |
| A, seed library (roles member and curator) | 115 | 65 | 42 (20 actions, 6 screens, 5 states, 4 attributes, 3 fields, 2 entities, 2 roles) | 87 | 24 of 24 | 4 of 4 |
| B, harbor berth desk (roles skipper and harbormaster) | 208 | 101 | 63 (33 actions, 8 screens, 7 states, 6 attributes, 4 fields, 3 entities, 2 roles) | 145 | 27 of 27 | 4 of 4 |

- **A:** the member guide says a request may hold up to 5 packets. Probing refuted this: 5 and 4 were rejected and 3 was accepted. The question offers `max 5` and `max 3`. When an owner approved `max 5`, the bound assertion failed with "5 rejected". The decision was kept and was not rewritten to match the application.
- **B:** the harbor guide says the minimum stay is 2 nights, and a dock volunteer says 1. Probing supported 2 and refuted 1. The question stays open until the subject's owner answers. Two other answers stayed feedback: one from the volunteer and one from an owner of a different subject.
- **Changed labels:** release 1.1 of A renames two buttons. The learner revised the same two action keys, recorded both label changes, and kept the failed demonstration steps. The postcondition became `inconclusive` with an `automation:` reason, not `failed`. The change also fed a locator-only repair proposal through the ADR 0030 `propose` function.
- **Genuine regressions:** in a release of A where approval has no effect, the learner recorded no label change. The old action's evidence became stale, and the curator postcondition failed. In B, raising the enforced minimum to 3 made the approved bound assertion fail with "2 rejected".
- **Maturity** (O023, O027): the dimensions are reported independently. For example, a booking had an automation draft while verification was still `blocked`. After a new release, verification returned to `unverified` until the assertions were re-run on that release.

## Negative controls

- **Hidden fields:** the targets hold internal fields that the port never renders. No such token appears in the export.
- **Decoys:** the "Print label" and "Refresh tide table" controls have no effect, and the learner recorded them with effect `none`.
- **Role boundaries:** no `permits` relationship exists for an action the role never saw. The learner records absence of evidence and makes no prohibition claim.
- **Budget:** with a budget of 4, coverage is marked incomplete and four role/dataset pairs remain unexplored. The explained bound stays `inconclusive`, and no question opens.
- **Determinism:** repeated runs give identical exports. Reversing element order gives identical concept and relationship keys on both targets.
- **Demonstration values:** demonstrated input values become `demonstrated` parameters only. No claim adopts them as a bound, and draft constraints list approved decisions only.

## Interface for #111 fresh-data replay

- `Session.drafts() -> tuple[ProcedureDraft, ...]` returns one draft per completed demonstration.
  - Each `DraftStep` holds the semantic `action` key, the original `Locator`, its `parameters` and a `postcondition` in the form `"<effect>|<destination template>"`.
  - Each `Parameter` holds `name`, the `field` key, the `demonstrated` value and `kind=demonstrated`.
  - `constraints` holds only `decision:<subject>` keys that have an approved decision.
- `to_procedure(draft, scope, revision=1)` maps a draft onto `experiments.p04_learning.procedures.Procedure`. Each step gets `action`, `locator="<control>:<label>"` and `assertion=postcondition`. It is accepted by `Failure`, `propose` and `promote`.
- `Session.failures` holds the preserved original failure: demonstration, step, locator, release and reason. `Session.label_changes` holds the candidate replacement label for the same action key, with the before label, the after label and the release.
- Both targets accept unseen deterministic datasets named `fresh-<n>`. These are not listed in `profile()`, and their row titles differ from the sample data. Row locators such as `row:Amber Tomato` are demonstration values too. #111 must parameterize row selection before replaying on a fresh dataset.
- `Session.verify(app)` runs gated assertions on the application's current release. It separates `failed` (a business result) from `inconclusive` (an automation or budget problem). The knowledge `queue` lists assertions awaiting re-verification after a decision.

## Plan for #112 independent evaluation

- Pin `p04-discovery-learner-1.1` by its manifest hash before any unseen run.
- Write new expectations outside this repository's learner, in the frozen key grammar or a mapping onto it.
- Vary the targets through their public constructor parameters (labels, release, enforced bounds, broken effects, element order) and through unseen applications built on the port.
- Count misses, false relationships, incomplete runs and interventions, and report the denominators.
- Keep both these public expectations and any failed attempts.

## Review of the public scores

A rerun at `3130e07` reproduced both totals and found zero missing endpoint keys among 87 seed-library and 145 harbor relationships. The evaluator checks eight specified relationships per target. It counts unexpected screens and entities, but does not check every extra relationship. In a separate in-memory control, adding a `references` relationship from `invented` to `unknown` to each export left both scores passing. The original exports were unchanged.

The totals measure coverage of selected expectations. They cannot establish precision across the exported graph. [Independent acceptance](https://github.com/passish/platform/issues/112) must check endpoint integrity, extra relationships and incorrect links between otherwise valid endpoints. Freeze expectations before reading those results.

## Limitations

- These expectations were written by the same author as the learner, after a first exploratory run. They demonstrate mechanics, not independent accuracy.
- Identifier detection relies on digits. Slug identifiers without digits split into separate screens. A screen whose route changes with state, or two templates sharing one route, are not modelled.
- An attribute label change creates a new attribute key. Only action labels have revisable identity. A relabel combined with an effect change in the same release cannot be told apart from a removal plus an addition.
- Explanations are structured numeric bounds. Free-text documentation, other rule shapes, cross-field rules and server-side time are out of scope. A probe changes one field at a time.
- Probing mutates the resettable target. On a real system the same probes would be external side effects that need approval. The learner assumes resets are complete, isolated and deterministic.
- The `references` relationship relies on exact title matches. Coincidental matches are possible on small data.
- Authority uses caller-supplied actor names with exact-subject or scope-wide grants. There is no authentication, persistence, concurrency or tenant isolation beyond the `Scope` value.
- Maturity uses qualitative labels. No L0–L6 summary, reliability rate or performance figure is derived.

## Reproduce

From the repository root:

```sh
uv run --frozen python -m pytest -q tests/test_p04_discovery_contracts.py tests/test_p04_discovery.py
```
