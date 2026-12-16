"""Shared target-side helpers. Targets depend only on the visible port."""

from __future__ import annotations

import random
from collections.abc import Mapping

from experiments.p04_discovery.port import Element, Locator, LocatorError, Observation

FRESH = "fresh-"


def find(observation: Observation, locator: Locator) -> Element:
    """Resolve a label locator exactly as a user agent would: one visible match."""
    matches = [
        element
        for element in observation.elements
        if element.control is locator.control and element.label == locator.label
    ]
    if len(matches) != 1:
        raise LocatorError(f"{locator} matched {len(matches)} visible elements")
    return matches[0]


def fresh_rng(dataset: str) -> random.Random | None:
    """Deterministic generator for unseen ``fresh-<n>`` datasets used by replay (#111)."""
    if not dataset.startswith(FRESH):
        return None
    seed = dataset.removeprefix(FRESH)
    if not seed.isdigit():
        raise ValueError(f"unknown dataset {dataset!r}")
    return random.Random(int(seed))


def label(labels: Mapping[str, str], text: str) -> str:
    """Apply a release's relabelling to visible control text."""
    return labels.get(text, text)
