"""Structural comparison of submitted components with the original, before any repair.

``structure`` compares the submitted steps with the original procedure revision that
the evaluator recorded as failing, and the submitted role with the demonstrated role.
It reports every difference it can attribute without guessing:

- equal step counts and the same (action, assertion) sequence: per-position locator
  differences only;
- equal counts and a non-identity permutation of the same (action, assertion) pairs:
  ``step_order``, then locators of the uniquely aligned steps. If a pair occurs more
  than once the alignment is not unique and ``alignment`` is reported instead;
- equal counts and a different multiset: per-position action and assertion
  differences, plus ``alignment`` when more than one position differs, because a
  reorder could also be present;
- different counts: ``step_count``. Locators are compared under every alignment that
  deletes steps from the longer sequence. If no alignment exists, or alignments
  disagree, ``alignment`` is reported.

This module is pure. It has no target vocabulary and changes nothing.
"""

from __future__ import annotations

from itertools import combinations

from experiments.p04_learning.procedures import Procedure
from experiments.p04_refusals.model import Difference, Dimension, StepSpec

__all__ = ["structure"]

Key = tuple[str, str]


def _key(action: str, assertion: str) -> Key:
    return (action, assertion)


def _locators(
    original: Procedure,
    failed: int,
    pairs: list[tuple[int, StepSpec]],
    rediscovered: str | None = None,
) -> list[Difference]:
    """Locator differences of aligned (original index, submitted step) pairs.

    ``rediscovered`` is the exact locator the frozen diagnosis derived from the label
    change observed on the failed release. When it is known, the failing step must use
    exactly that locator (since 1.1).
    """
    found: list[Difference] = []
    for index, step in pairs:
        before = original.steps[index].locator
        if index == failed:
            if step.locator == before:
                found.append(
                    Difference(
                        Dimension.FAILING_LOCATOR_UNCHANGED,
                        f"step {index}",
                        "changed locator",
                        step.locator,
                    )
                )
            elif rediscovered is not None and step.locator != rediscovered:
                found.append(
                    Difference(
                        Dimension.FAILING_LOCATOR_NOT_REDISCOVERED,
                        f"step {index}",
                        rediscovered,
                        step.locator,
                    )
                )
        elif step.locator != before:
            found.append(
                Difference(Dimension.LOCATOR_OUTSIDE_FAILURE, f"step {index}", before, step.locator)
            )
    return found


def _same_count(
    original: Procedure, failed: int, steps: tuple[StepSpec, ...], rediscovered: str | None
) -> list[Difference]:
    before = [_key(s.action, s.assertion) for s in original.steps]
    after = [_key(s.action, s.assertion) for s in steps]
    if before == after:
        return _locators(original, failed, list(enumerate(steps)), rediscovered)
    if sorted(before) == sorted(after):
        found = [
            Difference(
                Dimension.STEP_ORDER,
                "steps",
                " > ".join(a for a, _ in before),
                " > ".join(a for a, _ in after),
            )
        ]
        if len(set(before)) != len(before):
            found.append(Difference(Dimension.ALIGNMENT, "steps", "unique steps", "repeated steps"))
            return found
        pairs = [(before.index(key), step) for key, step in zip(after, steps, strict=True)]
        return found + _locators(original, failed, sorted(pairs, key=lambda p: p[0]), rediscovered)
    found = []
    differing = 0
    for index, (old, new) in enumerate(zip(original.steps, steps, strict=True)):
        changed = False
        if new.action != old.action:
            found.append(Difference(Dimension.ACTION, f"step {index}", old.action, new.action))
            changed = True
        if new.assertion != old.assertion:
            found.append(
                Difference(Dimension.ASSERTION, f"step {index}", old.assertion, new.assertion)
            )
            changed = True
        differing += changed
    if differing > 1:
        found.append(
            Difference(Dimension.ALIGNMENT, "steps", "one changed step", f"{differing} changed")
        )
        return found
    return found + _locators(original, failed, list(enumerate(steps)), rediscovered)


def _other_count(
    original: Procedure, failed: int, steps: tuple[StepSpec, ...], rediscovered: str | None
) -> list[Difference]:
    before = [_key(s.action, s.assertion) for s in original.steps]
    after = [_key(s.action, s.assertion) for s in steps]
    found = [Difference(Dimension.STEP_COUNT, "steps", str(len(before)), str(len(after)))]
    removing = len(before) > len(after)
    longer, shorter = (before, after) if removing else (after, before)
    outcomes: set[tuple[Difference, ...]] = set()
    for kept in combinations(range(len(longer)), len(shorter)):
        if [longer[i] for i in kept] != shorter:
            continue
        if removing:
            pairs = [(index, steps[n]) for n, index in enumerate(kept)]
        else:
            pairs = [(n, steps[index]) for n, index in enumerate(kept)]
        outcomes.add(tuple(_locators(original, failed, pairs, rediscovered)))
    if outcomes != {()}:
        observed = "no alignment" if not outcomes else f"{len(outcomes)} outcomes"
        found.append(Difference(Dimension.ALIGNMENT, "steps", "one clean alignment", observed))
    return found


def structure(
    original: Procedure,
    role: str,
    failed: int,
    submitted_role: str,
    steps: tuple[StepSpec, ...],
    rediscovered: str | None = None,
) -> tuple[Difference, ...]:
    """Every attributable difference between the submission and the original."""
    found: list[Difference] = []
    if submitted_role != role:
        found.append(Difference(Dimension.ROLE, "candidate", role, submitted_role))
    if len(steps) == len(original.steps):
        found += _same_count(original, failed, steps, rediscovered)
    else:
        found += _other_count(original, failed, steps, rediscovered)
    return tuple(found)
