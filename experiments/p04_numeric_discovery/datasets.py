"""A port adapter that names which resettable datasets a session may explore.

``Datasets`` passes every call through unchanged and replaces only the dataset list in
``profile()``. It lets a run explore unseen ``fresh-<n>`` datasets, or leave out a
sample dataset, without editing a target or the frozen learner. A reset with any other
dataset is refused, so the session cannot read data it was not given. This module has
no target vocabulary.
"""

from __future__ import annotations

from collections.abc import Mapping

from experiments.p04_discovery.port import Application, Locator, Observation, Profile

__all__ = ["Datasets"]


class Datasets:
    """Expose ``datasets`` instead of the application's own profile datasets."""

    def __init__(self, app: Application, datasets: tuple[str, ...]) -> None:
        self._app = app
        self._profile = Profile(roles=app.profile().roles, datasets=datasets)

    def profile(self) -> Profile:
        return self._profile

    def reset(self, *, dataset: str, role: str) -> Observation:
        if dataset not in self._profile.datasets:
            raise ValueError(f"dataset {dataset!r} is not exposed")
        return self._app.reset(dataset=dataset, role=role)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        return self._app.act(locator, inputs)
