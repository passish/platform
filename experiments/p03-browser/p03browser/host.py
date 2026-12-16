"""Typed, bounded action host. Standard library only; the browser is behind `Driver`.

The proposer (a scripted procedure now, a model loop later) submits one typed action at a
time through a `ProposerPort`. Before anything executes, the host checks run state, actor,
permitted action kinds, the loopback path scope and the remaining action and time budget.

Error boundary. `click` is the only action that may change business state. A failure the
driver reports as `DriverError` happened before anything was dispatched (locator not
found, ambiguous or disabled) or belongs to a non-mutating action: it is recorded and
nothing is pending. Anything else after a click was dispatched, including a lost
acknowledgement, a missing response, any other browser error or a failure to observe the
page afterwards, leaves the effect unknown. The host then refuses every further mutation
until the harness, not the proposer, reconciles from independent target records.
Recorded reasons are fixed strings plus an exception class name, never exception text.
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
    """Known failure with no effect: before dispatch, or of a non-mutating action."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


class AckLost(Exception):
    """A state-changing action was dispatched but its outcome was not confirmed."""

    def __init__(self, reason: str = "acknowledgement lost", error: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.error = error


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


CANCELLED = "cancelled"
RECONCILE = "reconciliation required"
HALTED = frozenset({CANCELLED, RECONCILE})
MUTATING = frozenset({ActionKind.CLICK})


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

    def port(self) -> "ProposerPort":
        return ProposerPort(self)

    def check(self, action: Action) -> str | None:
        """Return a refusal reason, or None when the action may execute."""
        if self.cancelled:
            return CANCELLED
        if self.reconcile and action.kind in MUTATING:
            return RECONCILE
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
        mutating = action.kind in MUTATING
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
        except DriverError as error:
            phase = "pre_dispatch" if mutating else "non_mutating"
            return self.failed(error.reason, phase, detail=error.detail)
        except AckLost as error:
            return self.uncertain(error.reason, error.error)
        except Exception as error:  # noqa: BLE001 - the boundary must classify everything.
            if mutating:
                return self.uncertain("browser error after dispatch", type(error).__name__)
            return self.failed("driver error", "non_mutating", error=type(error).__name__)
        try:
            observation = driver.observe()
        except Exception as error:  # noqa: BLE001
            if mutating:
                return self.uncertain("observation lost after dispatch", type(error).__name__)
            return self.failed("observation failed", "non_mutating", error=type(error).__name__)
        self.stream.append(Kind.OBSERVATION, observation_payload(observation))
        return Outcome(Status.OK, observation=observation)

    def failed(self, reason: str, phase: str, detail: str = "", error: str = "") -> Outcome:
        payload = {"reason": reason, "phase": phase, "uncertain": False}
        payload |= {"detail": detail} if detail else {}
        payload |= {"error": error} if error else {}
        self.stream.append(Kind.FAILURE, payload)
        return Outcome(Status.FAILED, reason)

    def uncertain(self, reason: str, error: str = "") -> Outcome:
        self.reconcile = True
        payload: dict[str, Any] = {"reason": reason, "phase": "post_dispatch", "uncertain": True}
        payload |= {"error": error} if error else {}
        self.stream.append(Kind.FAILURE, payload)
        return Outcome(Status.UNCERTAIN, reason)

    def reconciled(self, effects: int, expected: int = 1) -> bool:
        """Harness-only: settle a pending mutation from an independent effect count.

        Exactly `expected` effects confirms the mutation committed once and lifts the
        halt. Zero leaves the decision to retry with the orchestrator, and more than
        expected is a duplicate: in both cases mutations stay halted.
        """
        committed = effects == expected
        self.stream.append(
            Kind.RECONCILIATION, {"effects": effects, "expected": expected, "settled": committed}
        )
        if committed:
            self.reconcile = False
        return committed


@dataclass(frozen=True)
class ProposerPort:
    """The proposer's only handle: execute one action, read the budget spent."""

    _host: Host

    def execute(self, action: Action) -> Outcome:
        return self._host.execute(action)

    @property
    def used(self) -> int:
        return self._host.used


def in_scope(path: str) -> bool:
    """Only same-origin absolute paths: no scheme, authority, backslash or traversal."""
    if not path.startswith("/") or path.startswith("//"):
        return False
    if any(c in path for c in "\\\r\n\t ") or "://" in path:
        return False
    return ".." not in path.split("?", 1)[0].split("/")


def observation_payload(observation: Observation) -> dict[str, Any]:
    return asdict(observation)
