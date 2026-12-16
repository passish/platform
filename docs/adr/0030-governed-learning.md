# ADR 0030: Govern learned claims and procedure revisions

## Metadata

Proposed for [P04](../roadmap.md#p04-phase-4-autonomous-learning) in [#9](https://github.com/passish/platform/issues/9). Implementation is experimental. Validation of V006 is in progress. This refines [D010, D011 and D021](0004-reconciled.md) and [D058](0006-reconciled.md). The offline contract leaves the persistence choice, production access policy and automatic promotion open.

## Why keep three records?

In the [Phase 3 comparison](../p03-holdout.md), a model sometimes called a completed transaction incomplete. A browser observation, an approved business rule and a recipe for repeating a task answer different questions. A replay can reproduce a defect perfectly.

## Proposed contract

A concept revision identifies a tenant, product, stable concept key, positive revision, type, display name and source references. Relationship endpoints name exact concept revisions in the same scope. A baseline pins these references so a later rename cannot rewrite an older demonstration. [BC02](../contexts/bc02.md) owns this model. Screen identity and merge decisions belong to [#110](https://github.com/passish/platform/issues/110).

[BC03](../contexts/bc03.md) keeps a separate revision stream for each scoped claim key. Competing sources use distinct keys for the same subject. A query returns all applicable alternatives with their provenance. A conflict opens a question with the disputed subject, sources, impact, owner if known, and competing answers. Only dependent assertions pause. An authorized answer records a new decision and queues affected expectations for verification.

A write names the revision its author read. Reject a stale revision before changing history. Approval requires explicit authority for the scope and subject. A successful replay supplies evidence only. A less authoritative source must use its own key and cannot revoke an approved rule. Production enforcement needs authenticated actors and source ownership. The experiment trusts its caller to supply these inputs.

### Example of a late correction

A policy recorded at tick 4 says a return is allowed within 30 days. At tick 12 a correction arrives, effective from tick 6, limiting returns to 14 days. The browser independently displays 30 days at tick 8.

| Effective tick | Known by tick | Policy | Observation |
| --- | --- | --- | --- |
| 8 | 9 | 30 days | 30 days |
| 8 | 12 | 14 days | 30 days |
| 5 | 12 | 30 days | No observation yet |

Choose the latest recorded revision per key eligible at both cutoffs, then check its exclusive expiry. Expiry removes that answer without restoring an older one. The second row preserves the disagreement for review.

## Learning and repair

[BC04](../contexts/bc04.md) records objective, observation, hypothesis, counterexample and uncertainty separately. [BC05](../contexts/bc05.md) retains the demonstrated action sequence, parameters, business assertions and failed revision. A repair replaces only the failed locator. Reject changes to action order, scope, step count or assertions. Compare against the exact original again at promotion.

For this experiment require review and successful reproduction on at least two distinct fresh datasets. This minimum exercises parameter variation and does not establish a reliability rate. The offline contract checks dataset labels and supplied outcomes. The [replay trial](../p04-replay.md) in [#111](https://github.com/passish/platform/issues/111) verifies target effects and requires distinct run IDs for promotion. All six baseline runs had the expected effects. R1 still failed because two different datasets both displayed the first loan as `Loan 1`. Position alone cannot identify a specific loan across reordered lists. A changed expected amount or a removed business step requires a new review. Preserve the original failure even after a successful repair.

## Alternatives and evidence

Overwriting a single current value loses what the system knew at the time. A similarity score alone cannot establish scope, temporal validity or authority. [V006](../validation.md#v006-knowledge-storage) [compared](../p04-storage.md) structured lookup, dependency traversal and vector retrieval with lexical hashes under [#109](https://github.com/passish/platform/issues/109). Use relational history for the prototype. Both runs reproduced the scoped answers. Semantic relevance remains unmeasured, so pgvector remains optional.

[Independent acceptance](https://github.com/passish/platform/issues/112) must exercise two unfamiliar synthetic applications, conflicting evidence, fresh replay, changed labels and genuine regressions. Pin the learner and evaluator revisions before unseen runs. Keep failed attempts and unresolved questions. The trial introduces no production schema or external provider.

## Contract checks

Run `uv run --frozen python -m pytest -q tests/test_p04_contracts.py` from the repository root. The offline fixtures use integer ticks and independent keys for contradictory sources. An approval at revision 1 can be corrected at revision 2 by a caller with matching authority. Another writer still expecting revision 1 fails. Neither an observation nor an inference can replace that approved stream, even after expiry. Both can coexist under separate keys.

The procedure checks construct altered candidates directly as well as through the proposal function. They reject changed assertions, edits outside the failed step, stale originals, repeated dataset labels and mixed replay outcomes. The original failure and procedure remain available through the repair record. The experiment has no authenticated identity, persistent store, concurrent writers or live browser. The [discovery prototype](../p04-discovery.md) implements typed concept and relationship revisions in memory. Its public scores cover selected relationships. Independent evaluation of additional links and unseen data remains open.

## Acceptance evidence

[Trial 2](../p04-acceptance-trial-2.md) exposed four invalid promotions across two synthetic applications. Two submissions altered the role in the evidence after execution. Two supplied a reviewer without authority. The real target effects were correct in all four cases.

Before promoting a repair, compare the submitted evidence with the evaluator’s original record and verify the reviewer’s authority for that scope and procedure. A successful replay alone cannot authorize promotion. [#119](https://github.com/passish/platform/issues/119) records the [public promotion checks](../p04-promotion.md). Only autonomous reproductions qualify. Check the [replay intervention record](../p04-resilient-replay.md) before passing evidence to the promotion gate because the earlier replay format omits assistance. The original measurements remain tied to their frozen revisions.

A single ambiguous requirement can trigger a question. Pause only the procedures that depend on the unresolved rule, before any target call. An authorized reviewer can approve an uncontested rule. Keep later observations separate from the decision and queue affected assertions for re-verification. The [clarification experiment](../p04-clarification.md) tests these rules with typed numeric requirements. Detecting ambiguity in free text and processing the queue remain open.
