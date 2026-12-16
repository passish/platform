"""Visible interaction port for bounded discovery (frozen learner contract).

The learner sees only what a user agent could see on a rendered page: the route, the
visible release marker, the signed-in role and an ordered list of visible elements.
Applications implement this port; they never hand the learner domain keys, hidden
record fields or expected results. This module has no domain vocabulary.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

__all__ = [
    "Application",
    "Control",
    "Element",
    "InputKind",
    "Locator",
    "LocatorError",
    "Observation",
    "Profile",
]


def _text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonblank string")


class Control(StrEnum):
    """Visible element roles, comparable to accessible roles in a browser."""

    HEADING = "heading"
    TEXT = "text"
    LINK = "link"
    ROW = "row"
    BUTTON = "button"
    FIELD = "field"
    ALERT = "alert"


class InputKind(StrEnum):
    TEXT = "text"
    NUMBER = "number"
    CHOICE = "choice"


@dataclass(frozen=True, slots=True)
class Element:
    """One visible element. `name` is a form field's markup name; `target` an href."""

    control: Control
    label: str
    value: str = ""
    name: str = ""
    input: InputKind | None = None
    options: tuple[str, ...] = ()
    target: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.control, Control):
            raise ValueError("control must be a Control")
        _text("label", self.label)
        if not isinstance(self.value, str) or not isinstance(self.name, str):
            raise ValueError("value and name must be strings")
        if not isinstance(self.options, tuple) or not all(
            isinstance(option, str) for option in self.options
        ):
            raise ValueError("options must be a tuple of strings")
        if self.control is Control.FIELD:
            _text("field name", self.name)
            if not isinstance(self.input, InputKind):
                raise ValueError("a field needs an InputKind")
        elif self.input is not None or self.name or self.options:
            raise ValueError("only fields carry name, input and options")
        if self.control in (Control.LINK, Control.ROW):
            _text("target", self.target)
            if not self.target.startswith("/"):
                raise ValueError("target must be an absolute route")
        elif self.target:
            raise ValueError("only links and rows carry a target")


@dataclass(frozen=True, slots=True)
class Observation:
    """A visible snapshot after reset or after one interaction."""

    route: str
    release: str
    role: str
    elements: tuple[Element, ...]

    def __post_init__(self) -> None:
        _text("route", self.route)
        if not self.route.startswith("/"):
            raise ValueError("route must be absolute")
        _text("release", self.release)
        _text("role", self.role)
        if not isinstance(self.elements, tuple) or not all(
            isinstance(element, Element) for element in self.elements
        ):
            raise ValueError("elements must be a tuple of Element values")


@dataclass(frozen=True, slots=True)
class Locator:
    """A label-based locator, as a user would describe a control."""

    control: Control
    label: str

    def __post_init__(self) -> None:
        if self.control not in (Control.LINK, Control.ROW, Control.BUTTON):
            raise ValueError("only links, rows and buttons are actionable")
        _text("label", self.label)

    def __str__(self) -> str:
        return f"{self.control}:{self.label}"


@dataclass(frozen=True, slots=True)
class Profile:
    """Registered permitted identities and resettable synthetic datasets."""

    roles: tuple[str, ...]
    datasets: tuple[str, ...]

    def __post_init__(self) -> None:
        for name, values in (("roles", self.roles), ("datasets", self.datasets)):
            if not isinstance(values, tuple) or not values:
                raise ValueError(f"{name} must be a nonempty tuple")
            for value in values:
                _text(name, value)
            if len(set(values)) != len(values):
                raise ValueError(f"{name} must be distinct")


class LocatorError(LookupError):
    """Raised when a locator matches no visible element or more than one."""


class Application(Protocol):
    """A resettable synthetic application reachable only through visible interaction."""

    def profile(self) -> Profile: ...

    def reset(self, *, dataset: str, role: str) -> Observation: ...

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation: ...
