"""Generic bounded, deterministic discovery over the visible port (frozen learner).

The learner knows only the port vocabulary: routes, visible elements, roles, datasets
and releases. It contains no target vocabulary and no target-specific branches.

Derivation rules (all generic and documented in docs/p04-discovery.md):

* Canonical screen: route template where every path segment containing a digit is an
  identifier ``{id}``. Data (empty or populated rows) and alert states stay separate
  state concepts of the same screen.
* Semantic action: source screen, control kind, observed effect and destination. The
  visible label is a revisable attribute, so a relabel in a later release revises the
  same action. Two labels for one signature within one release are kept as separate
  label-qualified actions instead of being merged.
* Entity: a template ``/<collection>/{id}``. Attributes are read-only label/value
  pairs on its detail screen. A field or attribute references an entity when all its
  observed values are titles of that entity's rows.
* Demonstration values are parameters, never constraints. Explained bounds are tested
  with bounded probes; disagreement opens a question instead of picking a winner.
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum

from experiments.p04_discovery.knowledge import (
    Assertion,
    AssertionKind,
    Bound,
    Hypothesis,
    HypothesisStatus,
    Knowledge,
    QuestionStatus,
    Result,
    Verdict,
    unique,
)
from experiments.p04_discovery.limits import Budget, BudgetExhausted, Limits
from experiments.p04_discovery.model import ConceptKind, Model, RelationKind, Relationship
from experiments.p04_discovery.port import (
    Application,
    Control,
    Element,
    InputKind,
    Locator,
    LocatorError,
    Observation,
)
from experiments.p04_learning.claims import Kind, Scope
from experiments.p04_learning.procedures import Procedure, Step

__all__ = [
    "Coverage",
    "Demonstration",
    "DraftStep",
    "Effect",
    "Evidence",
    "Failure",
    "LabelChange",
    "Maturity",
    "Origin",
    "Parameter",
    "ProcedureDraft",
    "Session",
    "Statement",
    "template",
    "to_procedure",
]

Inputs = tuple[tuple[str, str], ...]
Path = tuple[tuple[Locator, Inputs], ...]
IDENTIFIER = "{id}"
ROW_LABEL = "(row)"
_DETAIL = re.compile(r"^/([^/{}]+)/\{id\}$")


def template(route: str) -> str:
    """Generalize identifier-like segments (any digit) to ``{id}``."""
    segments = [segment for segment in route.split("/") if segment]
    return "/" + "/".join(
        IDENTIFIER if any(character.isdigit() for character in segment) else segment
        for segment in segments
    )


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "blank"


def _collection(screen: str) -> str | None:
    match = _DETAIL.match(screen)
    return match.group(1) if match else None


def _inputs(values: dict[str, str]) -> Inputs:
    return tuple(sorted(values.items()))


class Origin(StrEnum):
    RESET = "reset"
    DEMONSTRATION = "demonstration"
    EXPLORATION = "exploration"
    PROBE = "probe"
    VERIFICATION = "verification"


class Effect(StrEnum):
    NAVIGATE = "navigate"
    CREATE = "create"
    UPDATE = "update"
    REJECT = "reject"
    NONE = "none"


def _alerted(observation: Observation) -> bool:
    return any(element.control is Control.ALERT for element in observation.elements)


def _fields(observation: Observation) -> tuple[Element, ...]:
    return tuple(e for e in observation.elements if e.control is Control.FIELD)


def effect(before: Observation, after: Observation) -> tuple[Effect, str]:
    """Classify the visible effect of one interaction and its destination template."""
    destination = template(after.route)
    if after.route == before.route:
        if _alerted(after):
            return Effect.REJECT, destination
        if after.elements != before.elements:
            return Effect.UPDATE, destination
        return Effect.NONE, destination
    if _fields(before) and _collection(destination) is not None:
        return Effect.CREATE, destination
    return Effect.NAVIGATE, destination


@dataclass(frozen=True, slots=True)
class Evidence:
    """One recorded interaction (or reset) with the path that led to it."""

    id: str
    origin: Origin
    role: str
    dataset: str
    release: str
    path: Path
    before: Observation | None
    locator: Locator | None
    inputs: Inputs
    after: Observation


@dataclass(frozen=True, slots=True)
class Statement:
    """A demonstrator's explanation of a numeric bound on a submitted field."""

    source: str
    step: int
    field: str
    bound: Bound
    value: int

    def __post_init__(self) -> None:
        for name in ("source", "field"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a nonblank string")
        if not isinstance(self.bound, Bound):
            raise ValueError("bound must be a Bound")
        if type(self.step) is not int or self.step < 0 or type(self.value) is not int:
            raise ValueError("step and value must be integers")


@dataclass(frozen=True, slots=True)
class Demonstration:
    """A visible demonstrated journey with optional explanations."""

    source: str
    role: str
    dataset: str
    steps: Path
    statements: tuple[Statement, ...] = ()

    def __post_init__(self) -> None:
        for name in ("source", "role", "dataset"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a nonblank string")
        if not isinstance(self.steps, tuple) or not self.steps:
            raise ValueError("steps must be a nonempty tuple")
        for step in self.steps:
            if (
                not isinstance(step, tuple)
                or len(step) != 2
                or not isinstance(step[0], Locator)
                or not isinstance(step[1], tuple)
            ):
                raise ValueError("each step is a (Locator, inputs) pair")
        for statement in self.statements:
            if not isinstance(statement, Statement):
                raise ValueError("statements must be Statement values")
            if statement.step >= len(self.steps):
                raise ValueError("statement step is outside the demonstration")
            if statement.field not in dict(self.steps[statement.step][1]):
                raise ValueError("statement field is not submitted at that step")


@dataclass(frozen=True, slots=True)
class Coverage:
    release: str
    used: int
    limit: int
    complete: bool
    unexplored: int
    roles: tuple[str, ...]
    datasets: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Failure:
    """A demonstration step that no longer matched; kept for repair (#111)."""

    demonstration: int
    step: int
    locator: Locator
    release: str
    reason: str


@dataclass(frozen=True, slots=True)
class LabelChange:
    action: str
    before: str
    after: str
    release: str
    revision: int


class ParameterKind(StrEnum):
    DEMONSTRATED = "demonstrated"


@dataclass(frozen=True, slots=True)
class Parameter:
    """A demonstrated input value. It is an example, never a constraint."""

    name: str
    field: str
    demonstrated: str
    kind: ParameterKind = ParameterKind.DEMONSTRATED


@dataclass(frozen=True, slots=True)
class DraftStep:
    action: str
    locator: Locator
    parameters: tuple[Parameter, ...]
    postcondition: str


@dataclass(frozen=True, slots=True)
class ProcedureDraft:
    """Parameterized demonstration for fresh-data replay in #111."""

    key: str
    demonstration: int
    source: str
    role: str
    release: str
    steps: tuple[DraftStep, ...]
    constraints: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Maturity:
    """Independent dimensions; no single summary level is derived here."""

    discovery: str
    understanding: str
    reproducibility: str
    automation: str
    verification: str
    freshness: str


def to_procedure(draft: ProcedureDraft, scope: Scope, revision: int = 1) -> Procedure:
    """Map a draft onto the ADR 0030 procedure contract used by repair and promotion."""
    return Procedure(
        scope=scope,
        key=draft.key,
        revision=revision,
        steps=tuple(
            Step(action=step.action, locator=str(step.locator), assertion=step.postcondition)
            for step in draft.steps
        ),
    )


class Session:
    """A scoped discovery session; explore() may run against successive releases."""

    def __init__(self, scope: Scope, limits: Limits | None = None) -> None:
        self.scope = scope
        self.limits = limits or Limits()
        self.model = Model(scope)
        self.knowledge = Knowledge(scope)
        self.coverage: list[Coverage] = []
        self.failures: list[Failure] = []
        self.label_changes: list[LabelChange] = []
        self._evidence: list[Evidence] = []
        self._releases: list[str] = []
        self._demonstrations: list[Demonstration] = []
        self._demo_runs: dict[int, list[str]] = {}
        self._values: dict[tuple[str, str], str] = {}
        self._action_of: dict[str, str] = {}
        self._pending = 0

    # evidence -------------------------------------------------------------
    @property
    def release(self) -> str:
        if not self._releases:
            raise ValueError("nothing has been explored yet")
        return self._releases[-1]

    def evidence(self, evidence_id: str | None = None) -> tuple[Evidence, ...]:
        if evidence_id is None:
            return tuple(self._evidence)
        return tuple(e for e in self._evidence if e.id == evidence_id)

    def _record(
        self,
        origin: Origin,
        role: str,
        dataset: str,
        path: Path,
        before: Observation | None,
        locator: Locator | None,
        inputs: Inputs,
        after: Observation,
    ) -> Evidence:
        if after.release not in self._releases:
            self._releases.append(after.release)
        item = Evidence(
            f"ev-{len(self._evidence) + 1:05d}",
            origin,
            role,
            dataset,
            after.release,
            path,
            before,
            locator,
            inputs,
            after,
        )
        self._evidence.append(item)
        return item

    def _replay(
        self, app: Application, budget: Budget, role: str, dataset: str, path: Path
    ) -> tuple[Observation, Observation]:
        """Reset and replay a path; return the observation before and after its last step."""
        observation = app.reset(dataset=dataset, role=role)
        before = observation
        for locator, inputs in path:
            budget.spend()
            before = observation
            observation = app.act(locator, dict(inputs))
        return before, observation

    # exploration ----------------------------------------------------------
    def explore(self, app: Application, demonstrations: tuple[Demonstration, ...] = ()) -> Coverage:
        """Run demonstrations, probe explained bounds, then explore breadth-first."""
        profile = app.profile()
        budget = Budget(self.limits.max_actions)
        start = len(self._demonstrations)
        self._demonstrations.extend(demonstrations)
        complete = True
        pairs = [(role, dataset) for role in profile.roles for dataset in profile.datasets]
        self._pending = len(pairs)
        try:
            for index in range(start, len(self._demonstrations)):
                self._demonstrate(app, budget, index)
            for index in range(start, len(self._demonstrations)):
                self._probe_all(app, budget, index)
            for position, (role, dataset) in enumerate(pairs):
                self._breadth_first(app, budget, role, dataset, len(pairs) - position - 1)
            self._pending = 0
        except BudgetExhausted:
            complete = False
            for index in range(start, len(self._demonstrations)):
                self._inconclusive(index)
        coverage = Coverage(
            release=self._releases[-1] if self._releases else "unknown",
            used=budget.used,
            limit=budget.limit,
            complete=complete,
            unexplored=self._pending,
            roles=profile.roles,
            datasets=profile.datasets,
        )
        self.coverage.append(coverage)
        self._finalize()
        return coverage

    def _demonstrate(self, app: Application, budget: Budget, index: int) -> None:
        demo = self._demonstrations[index]
        observation = app.reset(dataset=demo.dataset, role=demo.role)
        self._record(Origin.RESET, demo.role, demo.dataset, (), None, None, (), observation)
        path: Path = ()
        run: list[str] = []
        for position, (locator, inputs) in enumerate(demo.steps):
            budget.spend()
            try:
                after = app.act(locator, dict(inputs))
            except LocatorError as error:
                self.failures.append(
                    Failure(index, position, locator, observation.release, str(error))
                )
                return
            item = self._record(
                Origin.DEMONSTRATION,
                demo.role,
                demo.dataset,
                path,
                observation,
                locator,
                inputs,
                after,
            )
            run.append(item.id)
            screen = template(observation.route)
            for name, value in inputs:
                self._values[(screen, name)] = value
            path = (*path, (locator, inputs))
            observation = after
        self._demo_runs.setdefault(index, run)

    def _value(self, screen: str, field: Element) -> str:
        demonstrated = self._values.get((screen, field.name))
        if field.input is InputKind.CHOICE:
            if demonstrated in field.options:
                return demonstrated or ""
            return field.options[0] if field.options else ""
        if demonstrated is not None:
            return demonstrated
        return "1" if field.input is InputKind.NUMBER else f"probe {field.name}"

    def _candidates(
        self, observation: Observation
    ) -> Iterator[tuple[Locator, Inputs, tuple[str, str, str | int]]]:
        screen = template(observation.route)
        inputs = _inputs({field.name: self._value(screen, field) for field in _fields(observation)})
        rows = 0
        for element in observation.elements:
            if element.control is Control.LINK:
                yield Locator(Control.LINK, element.label), (), (screen, "link", element.label)
            elif element.control is Control.BUTTON:
                yield (
                    Locator(Control.BUTTON, element.label),
                    inputs,
                    (screen, "button", element.label),
                )
            elif element.control is Control.ROW and rows < self.limits.rows_per_list:
                yield Locator(Control.ROW, element.label), (), (screen, "row", rows)
                rows += 1

    def _breadth_first(
        self, app: Application, budget: Budget, role: str, dataset: str, later: int
    ) -> None:
        """Explore one role and dataset; ``later`` counts pairs not yet started."""
        start = app.reset(dataset=dataset, role=role)
        self._record(Origin.RESET, role, dataset, (), None, None, (), start)
        queue: deque[tuple[Path, Observation]] = deque([((), start)])
        tried: set[tuple[str, str, str | int]] = set()
        while queue:
            path, observation = queue.popleft()
            if len(path) >= self.limits.max_depth:
                continue
            for locator, inputs, mark in self._candidates(observation):
                if mark in tried:
                    continue
                tried.add(mark)
                self._pending = later + 1 + len(queue)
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

    # probing --------------------------------------------------------------
    def _subject(self, index: int, statement: Statement) -> str | None:
        run = self._demo_runs.get(index)
        if not run or statement.step >= len(run):
            return None
        before = next(e for e in self._evidence if e.id == run[statement.step]).before
        if before is None:
            return None
        return f"field:{template(before.route)}#{statement.field}"

    def _attempt(
        self,
        app: Application,
        budget: Budget,
        demo: Demonstration,
        statement: Statement,
        value: int,
    ) -> tuple[bool, str]:
        prefix = demo.steps[: statement.step]
        locator, inputs = demo.steps[statement.step]
        changed = _inputs({**dict(inputs), statement.field: str(value)})
        before, after = self._replay(
            app, budget, demo.role, demo.dataset, (*prefix, (locator, changed))
        )
        item = self._record(
            Origin.PROBE, demo.role, demo.dataset, prefix, before, locator, changed, after
        )
        accepted = not (_alerted(after) and after.route == before.route)
        return accepted, item.id

    def _probe_all(self, app: Application, budget: Budget, index: int) -> None:
        demo = self._demonstrations[index]
        for statement in demo.statements:
            subject = self._subject(index, statement)
            if subject is None:
                continue
            self.knowledge.claim(
                key=f"statement:{subject}:{statement.source}",
                subject=subject,
                value=f"{statement.bound} {statement.value}",
                kind=Kind.INFERRED,
                source=f"demonstration:{statement.source}",
            )
            key = f"hypothesis:{subject}:{statement.source}"
            conditions = (f"role={demo.role}", f"dataset={demo.dataset}", f"release={self.release}")
            self.knowledge.hypothesize(
                Hypothesis(
                    key,
                    subject,
                    statement.bound,
                    statement.value,
                    statement.source,
                    HypothesisStatus.OPEN,
                    conditions=conditions,
                )
            )
            self._probe(app, budget, demo, statement, subject, key, conditions)

    def _probe(
        self,
        app: Application,
        budget: Budget,
        demo: Demonstration,
        statement: Statement,
        subject: str,
        key: str,
        conditions: tuple[str, ...],
    ) -> None:
        outward = 1 if statement.bound is Bound.MAX else -1
        inside, first = self._attempt(app, budget, demo, statement, statement.value)
        outside, second = self._attempt(app, budget, demo, statement, statement.value + outward)
        evidence = [first, second]
        if inside and not outside:
            self.knowledge.hypothesize(
                Hypothesis(
                    key,
                    subject,
                    statement.bound,
                    statement.value,
                    statement.source,
                    HypothesisStatus.SUPPORTED,
                    tuple(evidence),
                    (),
                    conditions,
                )
            )
            return
        counter = (second,) if outside else (first,)
        observed: int | None = None
        direction = outward if outside else -outward
        value = statement.value + outward if outside else statement.value
        for _ in range(self.limits.max_probes):
            value += direction
            accepted, item = self._attempt(app, budget, demo, statement, value)
            evidence.append(item)
            if outside and not accepted:
                observed = value - direction
                break
            if not outside and accepted:
                observed = value
                break
        self.knowledge.hypothesize(
            Hypothesis(
                key,
                subject,
                statement.bound,
                statement.value,
                statement.source,
                HypothesisStatus.REFUTED,
                (),
                counter,
                conditions,
            )
        )
        if observed is None:
            return
        same = [
            h
            for h in self.knowledge.hypotheses(subject)
            if h.bound is statement.bound and h.value == observed and h.key != key
        ]
        if same:
            for hypothesis in same:
                self.knowledge.hypothesize(
                    Hypothesis(
                        hypothesis.key,
                        subject,
                        hypothesis.bound,
                        hypothesis.value,
                        hypothesis.origin,
                        HypothesisStatus.SUPPORTED,
                        unique((*hypothesis.support, *evidence)),
                        hypothesis.counter,
                        hypothesis.conditions,
                    )
                )
            return
        self.knowledge.claim(
            key=f"observation:{subject}",
            subject=subject,
            value=f"{statement.bound} {observed}",
            kind=Kind.OBSERVED,
            source="probe",
        )
        self.knowledge.hypothesize(
            Hypothesis(
                f"hypothesis:{subject}:observed:{statement.bound}{observed}",
                subject,
                statement.bound,
                observed,
                "probe",
                HypothesisStatus.SUPPORTED,
                tuple(evidence),
                (),
                conditions,
            )
        )

    def _inconclusive(self, index: int) -> None:
        for statement in self._demonstrations[index].statements:
            subject = self._subject(index, statement)
            if subject is None:
                continue
            key = f"hypothesis:{subject}:{statement.source}"
            try:
                current = self.knowledge.hypothesis(key)
            except KeyError:
                current = None
            if current is None or current.status is HypothesisStatus.OPEN:
                self.knowledge.hypothesize(
                    Hypothesis(
                        key,
                        subject,
                        statement.bound,
                        statement.value,
                        statement.source,
                        HypothesisStatus.INCONCLUSIVE,
                    )
                )

    # derivation -----------------------------------------------------------
    def _put(
        self, kind: ConceptKind, key: str, label: str, attributes: dict[str, str], ids: list[str]
    ) -> None:
        current = self.model.concept(key)
        revised = self.model.revise(
            kind=kind,
            key=key,
            label=label,
            attributes=tuple(attributes.items()),
            evidence=unique(ids),
            expected=current.revision if current else 0,
        )
        if (
            kind is ConceptKind.ACTION
            and current is not None
            and revised.revision != current.revision
            and current.attribute("label") != revised.attribute("label")
        ):
            self.label_changes.append(
                LabelChange(
                    key,
                    current.attribute("label") or "",
                    revised.attribute("label") or "",
                    self.release,
                    revised.revision,
                )
            )

    def _link(self, kind: RelationKind, source: str, target: str, ids: list[str]) -> Relationship:
        source_concept = self.model.concept(source)
        target_concept = self.model.concept(target)
        if source_concept is None or target_concept is None:
            raise ValueError("relationship endpoints must exist")
        key = f"{kind}:{source}->{target}"
        current = self.model.relationship(key)
        return self.model.relate(
            kind=kind,
            source=source_concept.ref,
            target=target_concept.ref,
            evidence=unique(ids),
            expected=current.revision if current else 0,
        )

    def _observations(self) -> Iterator[tuple[str, Observation]]:
        for item in self._evidence:
            if item.before is not None:
                yield item.id, item.before
            yield item.id, item.after

    def _finalize(self) -> None:
        screens: dict[str, list[str]] = {}
        rows: dict[str, list[tuple[str, int]]] = {}
        alerts: dict[str, list[str]] = {}
        titles: dict[str, set[str]] = {}
        attributes: dict[tuple[str, str], tuple[str, list[str], set[str]]] = {}
        fields: dict[tuple[str, str], tuple[Element, list[str], set[str]]] = {}
        shows: dict[tuple[str, str], list[str]] = {}
        forms: set[str] = set()
        for item_id, observation in self._observations():
            screen = template(observation.route)
            screens.setdefault(screen, []).append(item_id)
            if _fields(observation):
                forms.add(screen)
            listed = [e for e in observation.elements if e.control is Control.ROW]
            rows.setdefault(screen, []).append((item_id, len(listed)))
            if _alerted(observation):
                alerts.setdefault(screen, []).append(item_id)
            for row in listed:
                collection = _collection(template(row.target))
                if collection is not None:
                    titles.setdefault(collection, set()).add(row.label)
                    shows.setdefault((screen, collection), []).append(item_id)
            owner = _collection(screen)
            if owner is not None:
                shows.setdefault((screen, owner), []).append(item_id)
                for element in observation.elements:
                    if element.control is Control.TEXT:
                        slot = attributes.setdefault(
                            (owner, slug(element.label)), (element.label, [], set())
                        )
                        slot[1].append(item_id)
                        if element.value:
                            slot[2].add(element.value)
            for element in _fields(observation):
                slot = fields.setdefault((screen, element.name), (element, [], set()))
                slot[1].append(item_id)
                slot[2].update(element.options)

        for screen, ids in sorted(screens.items()):
            form = str(screen in forms)
            self._put(ConceptKind.SCREEN, f"screen:{screen}", screen, {"form": form}, ids)
            listing = rows[screen]
            if any(count for _, count in listing):
                for state, chosen in (
                    ("empty", [i for i, count in listing if count == 0]),
                    ("populated", [i for i, count in listing if count > 0]),
                ):
                    if chosen:
                        key = f"state:{screen}:data={state}"
                        self._put(ConceptKind.STATE, key, f"data {state}", {"data": state}, chosen)
                        self._link(RelationKind.HAS_STATE, f"screen:{screen}", key, chosen)
            if screen in alerts:
                key = f"state:{screen}:alert=shown"
                self._put(ConceptKind.STATE, key, "alert shown", {"alert": "shown"}, alerts[screen])
                self._link(RelationKind.HAS_STATE, f"screen:{screen}", key, alerts[screen])

        for collection in sorted({c for (_, c) in shows} | {c for (c, _) in attributes}):
            ids = [i for (_, c), found in shows.items() if c == collection for i in found]
            self._put(ConceptKind.ENTITY, f"entity:{collection}", collection, {}, ids)
        for (screen, collection), ids in sorted(shows.items()):
            self._link(RelationKind.SHOWS, f"screen:{screen}", f"entity:{collection}", ids)
        for (collection, name), (label, ids, values) in sorted(attributes.items()):
            key = f"attribute:{collection}.{name}"
            self._put(ConceptKind.ATTRIBUTE, key, label, {"entity": collection}, ids)
            self._link(RelationKind.HAS_ATTRIBUTE, f"entity:{collection}", key, ids)
            self._reference(key, values, ids, titles, exclude=collection)
        for (screen, name), (element, ids, options) in sorted(fields.items()):
            key = f"field:{screen}#{name}"
            kind = element.input or InputKind.TEXT
            self._put(ConceptKind.FIELD, key, element.label, {"input": str(kind)}, ids)
            if kind is InputKind.CHOICE:
                self._reference(key, options, ids, titles, exclude=None)

        self._derive_actions()
        self._derive_knowledge()

    def _reference(
        self,
        key: str,
        values: set[str],
        ids: list[str],
        titles: dict[str, set[str]],
        exclude: str | None,
    ) -> None:
        if not values:
            return
        for collection, known in sorted(titles.items()):
            if collection != exclude and values <= known:
                self._link(RelationKind.REFERENCES, key, f"entity:{collection}", ids)

    def _derive_actions(self) -> None:
        groups: dict[tuple[str, str, str], list[Evidence]] = {}
        for item in self._evidence:
            if item.before is None or item.locator is None:
                continue
            label = ROW_LABEL if item.locator.control is Control.ROW else item.locator.label
            groups.setdefault(
                (template(item.before.route), str(item.locator.control), label), []
            ).append(item)
        signatures: dict[str, dict[str, set[str]]] = {}
        members: dict[tuple[str, str], list[Evidence]] = {}
        for (screen, control, label), items in sorted(groups.items()):
            outcomes = [
                (item, *effect(item.before, item.after))
                for item in items
                if item.before is not None
            ]
            successful = [o for o in outcomes if o[1] is not Effect.REJECT]
            chosen = successful or outcomes
            for item, kind, destination in chosen:
                base = f"action:{screen}|{control}|{kind}|{destination}"
                signatures.setdefault(base, {}).setdefault(item.release, set()).add(label)
                members.setdefault((base, label), []).append(item)
            if successful:
                rejected = [o[0] for o in outcomes if o[1] is Effect.REJECT]
                first = successful[0]
                base = f"action:{screen}|{control}|{first[1]}|{first[2]}"
                members.setdefault((base, label), []).extend(rejected)
        for base, by_release in sorted(signatures.items()):
            collided = any(len(labels) > 1 for labels in by_release.values())
            ordered = [r for r in self._releases if r in by_release]
            for member_base, label in sorted(members):
                if member_base != base:
                    continue
                key = f"{base}|{slug(label)}" if collided else base
                if not collided and label not in by_release[ordered[-1]]:
                    continue
                self._action(key, base, label, collided, members)

    def _action(
        self,
        key: str,
        base: str,
        label: str,
        collided: bool,
        members: dict[tuple[str, str], list[Evidence]],
    ) -> None:
        items = (
            members[(base, label)]
            if collided
            else [item for (b, _), found in members.items() if b == base for item in found]
        )
        _, screen_part = base.split(":", 1)
        screen, control, kind, destination = screen_part.split("|")
        ids = [item.id for item in items]
        attributes = {
            "control": control,
            "effect": kind,
            "label": label,
            "leads_to": destination,
            "identity": "label-qualified" if collided else "effect",
        }
        self._put(ConceptKind.ACTION, key, label, attributes, ids)
        for item in items:
            self._action_of[item.id] = key
        self._link(RelationKind.OFFERS, f"screen:{screen}", key, ids)
        if kind in (Effect.NAVIGATE, Effect.CREATE):
            self._link(RelationKind.LEADS_TO, key, f"screen:{destination}", ids)
        if kind == Effect.CREATE:
            collection = _collection(destination)
            if collection is not None:
                self._link(RelationKind.CREATES, key, f"entity:{collection}", ids)
        if kind == Effect.UPDATE:
            collection = _collection(screen)
            if collection is not None:
                self._link(RelationKind.UPDATES, key, f"entity:{collection}", ids)
        if control == Control.BUTTON and kind != Effect.NAVIGATE:
            for item in items:
                if item.before is None:
                    continue
                for element in _fields(item.before):
                    field = f"field:{screen}#{element.name}"
                    if self.model.concept(field) is not None:
                        self._link(RelationKind.INPUTS, key, field, [item.id])
        for role in sorted({item.role for item in items}):
            role_key = f"role:{role}"
            role_ids = [item.id for item in items if item.role == role]
            self._put(ConceptKind.ROLE, role_key, role, {}, role_ids)
            self._link(RelationKind.PERMITS, role_key, key, role_ids)

    def _derive_knowledge(self) -> None:
        for index, run in sorted(self._demo_runs.items()):
            demo = self._demonstrations[index]
            last = next(e for e in self._evidence if e.id == run[-1])
            if last.before is None:
                continue
            kind, destination = effect(last.before, last.after)
            self.knowledge.propose(
                Assertion(
                    key=f"assertion:demonstration-{index}:postcondition",
                    kind=AssertionKind.POSTCONDITION,
                    description=f"journey ends on {destination} after {kind}",
                    subjects=(),
                    demonstration=index,
                    expected=f"{kind}|{destination}",
                )
            )
            for statement in demo.statements:
                subject = self._subject(index, statement)
                if subject is None:
                    continue
                self.knowledge.propose(
                    Assertion(
                        key=f"assertion:{subject}",
                        kind=AssertionKind.BOUND,
                        description=f"{subject} enforces the approved bound",
                        subjects=(subject,),
                        demonstration=index,
                        expected=f"{statement.step}|{statement.field}",
                    )
                )
        for subject in self.knowledge.subjects():
            self.knowledge.reconcile(subject)

    # verification ---------------------------------------------------------
    def verify(self, app: Application) -> tuple[Result, ...]:
        """Run every assertion the gate allows on the application's current release."""
        budget = Budget(self.limits.max_actions)
        results: list[Result] = []
        for assertion in self.knowledge.assertions():
            verdict, reasons = self.knowledge.gate(assertion.key)
            demo = self._demonstrations[assertion.demonstration]
            release = app.reset(dataset=demo.dataset, role=demo.role).release
            if release not in self._releases:
                self._releases.append(release)
            if verdict is Verdict.BLOCKED:
                results.append(
                    self.knowledge.record(
                        Result(assertion.key, release, verdict, reasons, (), self.knowledge.tick())
                    )
                )
                continue
            try:
                verdict, reasons, ids = self._check(app, budget, assertion, demo)
            except LocatorError as error:
                verdict, reasons, ids = Verdict.INCONCLUSIVE, (f"automation: {error}",), ()
            except BudgetExhausted:
                verdict, reasons, ids = Verdict.INCONCLUSIVE, ("budget exhausted",), ()
            results.append(
                self.knowledge.record(
                    Result(assertion.key, release, verdict, reasons, ids, self.knowledge.tick())
                )
            )
        return tuple(results)

    def _check(
        self, app: Application, budget: Budget, assertion: Assertion, demo: Demonstration
    ) -> tuple[Verdict, tuple[str, ...], tuple[str, ...]]:
        if assertion.kind is AssertionKind.POSTCONDITION:
            before, after = self._replay(app, budget, demo.role, demo.dataset, demo.steps)
            locator, inputs = demo.steps[-1]
            item = self._record(
                Origin.VERIFICATION,
                demo.role,
                demo.dataset,
                demo.steps[:-1],
                before,
                locator,
                inputs,
                after,
            )
            kind, destination = effect(before, after)
            observed = f"{kind}|{destination}"
            if observed == assertion.expected:
                return Verdict.PASSED, (), (item.id,)
            return Verdict.FAILED, (f"observed {observed}",), (item.id,)
        (subject,) = assertion.subjects
        decided = self.knowledge.decision(subject)
        if decided is None:
            return Verdict.BLOCKED, (f"unapproved:{subject}",), ()
        bound, value = decided
        step_text, field = assertion.expected.split("|")
        statement = Statement("verification", int(step_text), field, bound, value)
        outward = 1 if bound is Bound.MAX else -1
        inside, first = self._attempt(app, budget, demo, statement, value)
        outside, second = self._attempt(app, budget, demo, statement, value + outward)
        ids = (first, second)
        if inside and not outside:
            return Verdict.PASSED, (), ids
        reasons = []
        if not inside:
            reasons.append(f"{value} rejected")
        if outside:
            reasons.append(f"{value + outward} accepted")
        return Verdict.FAILED, tuple(reasons), ids

    # projections ----------------------------------------------------------
    def drafts(self) -> tuple[ProcedureDraft, ...]:
        drafts: list[ProcedureDraft] = []
        for index, run in sorted(self._demo_runs.items()):
            demo = self._demonstrations[index]
            steps: list[DraftStep] = []
            release = ""
            for item_id in run:
                item = next(e for e in self._evidence if e.id == item_id)
                if item.before is None or item.locator is None:
                    continue
                release = item.release
                screen = template(item.before.route)
                kind, destination = effect(item.before, item.after)
                steps.append(
                    DraftStep(
                        action=self._action_of.get(item.id, "unmapped"),
                        locator=item.locator,
                        parameters=tuple(
                            Parameter(name, f"field:{screen}#{name}", value)
                            for name, value in item.inputs
                        ),
                        postcondition=f"{kind}|{destination}",
                    )
                )
            decisions = unique(
                f"decision:{statement_subject}"
                for statement in demo.statements
                if (statement_subject := self._subject(index, statement)) is not None
                and self.knowledge.decision(statement_subject) is not None
            )
            drafts.append(
                ProcedureDraft(
                    key=f"procedure:demonstration-{index}",
                    demonstration=index,
                    source=demo.source,
                    role=demo.role,
                    release=release,
                    steps=tuple(steps),
                    constraints=decisions,
                )
            )
        return tuple(drafts)

    def maturity(self, action: str, role: str) -> Maturity:
        """Report capability maturity for one action and role on the current release."""
        current = self.release
        items = [
            e for e in self._evidence if self._action_of.get(e.id) == action and e.role == role
        ]
        concept = self.model.concept(action)
        discovery = "observed" if items else "unobserved"
        fields = {
            r.target.key
            for r in self.model.relationships(RelationKind.INPUTS)
            if r.source.key == action
        }
        contested = any(self.knowledge.open_for(field) for field in fields)
        if not items or concept is None:
            understanding = "unknown"
        elif contested:
            understanding = "contested"
        elif concept.attribute("effect") in (Effect.NONE, Effect.REJECT):
            understanding = "inconclusive"
        else:
            understanding = "described"
        datasets = {e.dataset for e in items}
        reproducibility = "repeated" if len(datasets) > 1 else "single" if datasets else "unknown"
        automation = (
            "draft"
            if any(
                step.action == action and draft.role == role
                for draft in self.drafts()
                for step in draft.steps
            )
            else "none"
        )
        relevant = [
            a.key
            for a in self.knowledge.assertions()
            if set(a.subjects) & fields
            or (
                a.kind is AssertionKind.POSTCONDITION
                and any(
                    self._action_of.get(i) == action
                    for i in self._demo_runs.get(a.demonstration, [])
                )
            )
        ]
        verdicts = {
            result.verdict
            for key in relevant
            if (result := self.knowledge.latest(key, current)) is not None
        }
        if Verdict.FAILED in verdicts:
            verification = "failed"
        elif Verdict.BLOCKED in verdicts:
            verification = "blocked"
        elif Verdict.PASSED in verdicts:
            verification = "verified"
        else:
            verification = "unverified"
        releases = {e.release for e in items}
        freshness = "fresh" if current in releases else "stale" if releases else "unknown"
        return Maturity(
            discovery, understanding, reproducibility, automation, verification, freshness
        )

    def export(self) -> dict[str, object]:
        """A plain, JSON-compatible record for independent evaluation."""
        return {
            "scope": {"tenant": self.scope.tenant, "product": self.scope.product},
            "releases": list(self._releases),
            "concepts": [
                {
                    "key": c.key,
                    "kind": str(c.kind),
                    "label": c.label,
                    "revision": c.revision,
                    "attributes": dict(c.attributes),
                    "evidence": len(self.model.support(c.key)),
                }
                for c in self.model.concepts()
            ],
            "relationships": [
                {
                    "kind": str(r.kind),
                    "source": r.source.key,
                    "target": r.target.key,
                    "revision": r.revision,
                }
                for r in self.model.relationships()
            ],
            "hypotheses": [
                {
                    "key": h.key,
                    "subject": h.subject,
                    "claim": h.claim,
                    "origin": h.origin,
                    "status": str(h.status),
                    "conditions": list(h.conditions),
                }
                for h in self.knowledge.hypotheses()
            ],
            "questions": [
                {
                    "key": q.key,
                    "subject": q.subject,
                    "status": str(q.status),
                    "explanations": [self.knowledge.hypothesis(k).claim for k in q.explanations],
                    "sources": list(q.sources),
                    "impact": list(q.impact),
                    "confidence": str(q.confidence),
                }
                for q in self.knowledge.questions()
            ],
            "label_changes": [
                {"action": c.action, "before": c.before, "after": c.after, "release": c.release}
                for c in self.label_changes
            ],
            "failures": [
                {"demonstration": f.demonstration, "step": f.step, "locator": str(f.locator)}
                for f in self.failures
            ],
            "coverage": [
                {
                    "release": c.release,
                    "used": c.used,
                    "limit": c.limit,
                    "complete": c.complete,
                    "unexplored": c.unexplored,
                }
                for c in self.coverage
            ],
            "open_questions": len(self.knowledge.questions(QuestionStatus.OPEN)),
        }
