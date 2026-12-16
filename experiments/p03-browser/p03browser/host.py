"""Typed, bounded action host. Standard library only; the browser is behind `Driver`.

The proposer (a scripted procedure now, a model loop later) submits one typed action at a
time. Before anything executes, the host checks run state, actor, permitted action kinds,
the loopback path scope and the remaining action and time budget. It never forces a
disabled control, never retries, and routes a lost acknowledgement of a state-changing
action to reconciliation: the proposer cannot authorize a retry.
"""

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any, Literal, Protocol

from .envelope import Kind, Stream


class ActionKind(StrEnum):
    GOTO = "goto"
    CLICK = "click"
    FILL = "fill"
    OBSERVE = "observe"


class Role(StrEnum):
    BUTTON = "button"
    LINK = "link"


@dataclass(frozen=True)
class Goto:
    actor: str
    path: str
    kind: Literal[ActionKind.GOTO] = ActionKind.GOTO


@dataclass(frozen=True)
class Click:
    actor: str
    role: Role
    name: str
    kind: Literal[ActionKind.CLICK] = ActionKind.CLICK


@dataclass(frozen=True)
class Fill:
    actor: str
    label: str
    value: str
    kind: Literal[ActionKind.FILL] = ActionKind.FILL


@dataclass(frozen=True)
class Observe:
    actor: str
    kind: Literal[ActionKind.OBSERVE] = ActionKind.OBSERVE


Action = Goto | Click | Fill | Observe


@dataclass(frozen=True)
class Control:
    role: str
    name: str
    enabled: bool


@dataclass(frozen=True)
class Observation:
    """What the page shows. Never contains target records or expectations."""

    path: str
    status: int | None
    title: str
    headings: tuple[str, ...]
    controls: tuple[Control, ...]
    tables: tuple[tuple[tuple[str, ...], ...], ...]
    text: str


class Status(StrEnum):
    OK = "ok"
    REFUSED = "refused"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


class DriverError(Exception):
    """A browser action failed before or without a confirmed effect."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


class AckLost(Exception):
    """A state-changing action was sent but its completion was not observed."""


class Driver(Protocol):
    def goto(self, url: str) -> int | None: ...
    def click(self, role: Role, name: str) -> None: ...
    def fill(self, label: str, value: str) -> None: ...
    def observe(self) -> Observation: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class Policy:
    origin: str
    actors: frozenset[str]
    permitted: frozenset[ActionKind] = frozenset(ActionKind)
    max_actions: int = 30
    max_seconds: float = 120.0


HALTED = frozenset({"cancelled", "reconciliation required"})


@dataclass(frozen=True)
class Outcome:
    status: Status
    reason: str = ""
    observation: Observation | None = None


@dataclass
class Host:
    policy: Policy
    drivers: dict[str, Driver]
    stream: Stream
    clock: Callable[[], float] = time.monotonic
    used: int = 0
    cancelled: bool = False
    reconcile: bool = False
    started: float = field(default=0.0)

    def __post_init__(self) -> None:
        self.started = self.clock()

    def cancel(self) -> None:
        self.cancelled = True

    def check(self, action: Action) -> str | None:
        """Return a refusal reason, or None when the action may execute."""
        if self.cancelled:
            return "cancelled"
        if self.reconcile:
            return "reconciliation required"
        if self.used >= self.policy.max_actions:
            return "action budget exhausted"
        if self.clock() - self.started >= self.policy.max_seconds:
            return "time budget exhausted"
        if action.kind not in self.policy.permitted:
            return "action not permitted"
        if action.actor not in self.policy.actors or action.actor not in self.drivers:
            return "actor not permitted"
        if isinstance(action, Goto) and not in_scope(action.path):
            return "path outside product scope"
        return None

    def execute(self, action: Action) -> Outcome:
        reason = self.check(action)
        if reason not in HALTED:
            self.used += 1  # Refused proposals spend budget too, so loops stay bounded.
        payload = {k: str(v) for k, v in asdict(action).items()}
        if reason is not None:
            self.stream.append(Kind.REFUSAL, {"action": payload, "reason": reason})
            return Outcome(Status.REFUSED, reason)
        self.stream.append(Kind.ACTION, payload)
        driver = self.drivers[action.actor]
        try:
            match action:
                case Goto():
                    driver.goto(self.policy.origin + action.path)
                case Click():
                    driver.click(action.role, action.name)
                case Fill():
                    driver.fill(action.label, action.value)
                case Observe():
                    pass
        except AckLost:
            self.reconcile = True
            self.stream.append(Kind.FAILURE, {"reason": "acknowledgement lost", "uncertain": True})
            return Outcome(Status.UNCERTAIN, "acknowledgement lost")
        except DriverError as error:
            self.stream.append(Kind.FAILURE, {"reason": error.reason, "detail": error.detail})
            return Outcome(Status.FAILED, error.reason)
        observation = driver.observe()
        self.stream.append(Kind.OBSERVATION, observation_payload(observation))
        return Outcome(Status.OK, observation=observation)


def in_scope(path: str) -> bool:
    """Only same-origin absolute paths: no scheme, authority, backslash or traversal."""
    if not path.startswith("/") or path.startswith("//"):
        return False
    if any(c in path for c in "\\\r\n\t ") or "://" in path:
        return False
    return ".." not in path.split("?", 1)[0].split("/")


def observation_payload(observation: Observation) -> dict[str, Any]:
    return asdict(observation)
