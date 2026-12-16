"""A drop-in ``Session`` that searches numeric inputs within bounds (frozen contract).

``NumericSession`` is a subclass of the frozen ``p04-discovery-learner-1.1``
``Session``. It changes one thing: during breadth-first exploration, a button on a
screen with number fields that no demonstration filled is submitted through a bounded
search (``search.py``) instead of once with ``1``. Everything else is inherited
unchanged: demonstrations, statement probing, derivation, verification, drafts,
maturity, the action budget, roles and datasets.

Rules kept by the search:

* Demonstrated values are never replaced. Choice and text fields keep the frozen
  learner's values. Only undemonstrated number fields are searched.
* Every submission is a replay from ``reset`` on the resettable synthetic copy, and
  spends the same action budget as any other exploration step.
* Only a visible rejection lets the search continue. After an acceptance, an
  ambiguous effect or an interruption, nothing more is submitted for that form in
  that role and dataset.
* Every submission that returned an observation is recorded as exploration evidence,
  rejections included. Interruptions and unreachable steps are recorded in
  ``searches``. Values are exploration inputs only; no bound is claimed from them.

The overridden method reuses the frozen learner's private helpers. They are pinned by
the learner's own manifest, so this coupling is fixed for this contract.
"""

from __future__ import annotations

from collections import deque

from experiments.p04_discovery.learner import Effect, Origin, Session, effect, template
from experiments.p04_discovery.limits import Budget, BudgetExhausted, Limits
from experiments.p04_discovery.port import (
    Application,
    Control,
    InputKind,
    Locator,
    LocatorError,
    Observation,
)
from experiments.p04_learning.claims import Scope
from experiments.p04_numeric_discovery.search import (
    Inputs,
    Search,
    SearchLimits,
    SearchOutcome,
    Trial,
    TrialOutcome,
    assignments,
    candidates,
    classify,
    stop,
    visible_integers,
)

__all__ = ["CONTRACT", "NumericSession"]

CONTRACT = "p04-numeric-discovery-1"

Path = tuple[tuple[Locator, Inputs], ...]


class NumericSession(Session):
    """The frozen discovery ``Session`` with bounded numeric search on forms."""

    def __init__(
        self, scope: Scope, limits: Limits | None = None, search: SearchLimits | None = None
    ) -> None:
        super().__init__(scope, limits)
        self.search = search or SearchLimits()
        self.searches: list[Search] = []

    def _searchable(self, observation: Observation) -> tuple[str, ...]:
        screen = template(observation.route)
        return tuple(
            sorted(
                element.name
                for element in observation.elements
                if element.control is Control.FIELD
                and element.input is InputKind.NUMBER
                and (screen, element.name) not in self._values
            )
        )

    def _breadth_first(
        self, app: Application, budget: Budget, role: str, dataset: str, later: int
    ) -> None:
        """The frozen breadth-first pass, with numeric search on eligible buttons."""
        start = app.reset(dataset=dataset, role=role)
        self._record(Origin.RESET, role, dataset, (), None, None, (), start)
        queue: deque[tuple[Path, Observation]] = deque([((), start)])
        tried: set[tuple[str, str, str | int]] = set()
        while queue:
            path, observation = queue.popleft()
            if len(path) >= self.limits.max_depth:
                continue
            searchable = self._searchable(observation)
            for locator, inputs, mark in self._candidates(observation):
                if mark in tried:
                    continue
                tried.add(mark)
                self._pending = later + 1 + len(queue)
                if searchable and locator.control is Control.BUTTON:
                    found = self._numeric(
                        app, budget, role, dataset, path, observation, locator, inputs, searchable
                    )
                    if found is not None:
                        queue.append(found)
                    continue
                step: Path = (*path, (locator, inputs))
                try:
                    before, after = self._replay(app, budget, role, dataset, step)
                except LocatorError:
                    continue
                self._record(
                    Origin.EXPLORATION, role, dataset, path, before, locator, inputs, after
                )
                kind, _ = effect(before, after)
                if kind not in (Effect.NONE, Effect.REJECT):
                    queue.append((step, after))

    def _numeric(
        self,
        app: Application,
        budget: Budget,
        role: str,
        dataset: str,
        path: Path,
        observation: Observation,
        locator: Locator,
        inputs: Inputs,
        fields: tuple[str, ...],
    ) -> tuple[Path, Observation] | None:
        """Submit bounded alternatives until one is accepted or the search must stop."""
        values = candidates(visible_integers(observation), self.search)
        trials: list[Trial] = []
        outcome = SearchOutcome.EXHAUSTED
        found: tuple[Path, Observation] | None = None

        def close(result: SearchOutcome) -> None:
            self.searches.append(
                Search(
                    role,
                    dataset,
                    observation.release,
                    template(observation.route),
                    str(locator),
                    fields,
                    values,
                    tuple(trials),
                    result,
                )
            )

        for assignment in assignments(fields, values, self.search):
            changed: Inputs = tuple(sorted({**dict(inputs), **assignment}.items()))
            step: Path = (*path, (locator, changed))
            try:
                before, after = self._replay(app, budget, role, dataset, step)
            except BudgetExhausted:
                close(SearchOutcome.BUDGET)
                raise
            except LocatorError as error:
                trials.append(Trial(changed, TrialOutcome.UNREACHABLE, None, str(error)))
            except Exception as error:  # an unknown effect stops the search
                detail = f"{type(error).__name__}: {error}"
                trials.append(Trial(changed, TrialOutcome.INTERRUPTED, None, detail))
            else:
                item = self._record(
                    Origin.EXPLORATION, role, dataset, path, before, locator, changed, after
                )
                trials.append(Trial(changed, classify(before, after), item.id))
                if trials[-1].outcome is TrialOutcome.ACCEPTED:
                    found = (step, after)
            ended = stop(trials[-1].outcome)
            if ended is not None:
                outcome = ended
                break
        close(outcome)
        return found

    def export(self) -> dict[str, object]:
        """The frozen export plus the numeric search records."""
        record = super().export()
        record["numeric"] = {
            "contract": CONTRACT,
            "limits": {
                "max_values": self.search.max_values,
                "max_attempts": self.search.max_attempts,
            },
            "searches": [
                {
                    "role": s.role,
                    "dataset": s.dataset,
                    "release": s.release,
                    "screen": s.screen,
                    "locator": s.locator,
                    "fields": list(s.fields),
                    "outcome": str(s.outcome),
                    "trials": [
                        {
                            "inputs": dict(t.inputs),
                            "outcome": str(t.outcome),
                            "evidence": t.evidence,
                            "detail": t.detail,
                        }
                        for t in s.trials
                    ],
                }
                for s in self.searches
            ],
        }
        return record
