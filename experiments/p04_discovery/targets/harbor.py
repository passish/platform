"""Synthetic target B: a small-harbor berth booking desk (resettable, in memory).

Skippers register vessels and reserve berths for a number of nights; the
harbormaster cancels reservations. Terminology, roles, data and outcomes are
unrelated to target A. Internal fields prefixed with ``_`` are never rendered.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from experiments.p04_discovery.port import (
    Control,
    Element,
    InputKind,
    Locator,
    Observation,
    Profile,
)
from experiments.p04_discovery.targets.common import find, fresh_rng, label

ROLES = ("skipper", "harbormaster")
DATASETS = ("empty", "sample")
SAMPLE_BERTHS = (("B-07", 12), ("B-12", 9), ("C-03", 15))
SAMPLE_VESSELS = (("Northern Tern", 11), ("Quiet Otter", 8))
BIRDS = ("Petrel", "Gannet", "Kestrel", "Plover", "Curlew", "Heron")
ADJECTIVES = ("Swift", "Grey", "Bright", "Calm", "Bold", "Little")


@dataclass(slots=True)
class _Berth:
    code: str
    length: int


@dataclass(slots=True)
class _Vessel:
    name: str
    length: int
    _insurance_class: str = "internal-class-3"


@dataclass(slots=True)
class _Reservation:
    berth: str
    vessel: str
    nights: int
    status: str = "confirmed"


@dataclass(slots=True)
class _State:
    berths: list[_Berth] = field(default_factory=list)
    vessels: list[_Vessel] = field(default_factory=list)
    reservations: list[_Reservation] = field(default_factory=list)


class Harbor:
    """Port implementation. ``minimum_nights`` is the enforced stay rule."""

    def __init__(
        self,
        *,
        release: str = "harbor-desk 4.2",
        labels: Mapping[str, str] | None = None,
        minimum_nights: int = 2,
        cancellation_works: bool = True,
        reverse: bool = False,
    ) -> None:
        self._release = release
        self._labels = dict(labels or {})
        self._minimum = minimum_nights
        self._cancellation_works = cancellation_works
        self._reverse = reverse
        self._state = _State()
        self._role = ROLES[0]
        self._route = "/berths"
        self._alert = ""

    def profile(self) -> Profile:
        return Profile(roles=ROLES, datasets=DATASETS)

    def reset(self, *, dataset: str, role: str) -> Observation:
        if role not in ROLES:
            raise ValueError(f"unknown role {role!r}")
        state = _State()
        rng = fresh_rng(dataset)
        if rng is not None:
            codes = sorted({f"{rng.choice('ABCD')}-{rng.randint(1, 40):02d}" for _ in range(3)})
            state.berths = [_Berth(code, rng.randint(8, 16)) for code in codes]
            names = sorted({f"{rng.choice(ADJECTIVES)} {rng.choice(BIRDS)}" for _ in range(3)})
            state.vessels = [_Vessel(name, rng.randint(6, 14)) for name in names]
        elif dataset == "sample":
            state.berths = [_Berth(code, length) for code, length in SAMPLE_BERTHS]
            state.vessels = [_Vessel(name, length) for name, length in SAMPLE_VESSELS]
            state.reservations = [_Reservation("B-12", "Quiet Otter", 3)]
        elif dataset != "empty":
            raise ValueError(f"unknown dataset {dataset!r}")
        self._state = state
        self._role = role
        self._route = "/berths"
        self._alert = ""
        return self._render()

    # rendering ------------------------------------------------------------
    def _l(self, text: str) -> str:
        return label(self._labels, text)

    def _berth(self, code: str) -> _Berth:
        return next(b for b in self._state.berths if b.code == code)

    def _render(self) -> Observation:
        parts = self._route.strip("/").split("/")
        skipper = self._role == "skipper"
        nav = (
            Element(Control.LINK, self._l("Berths"), target="/berths"),
            Element(Control.LINK, self._l("Vessels"), target="/vessels"),
            Element(Control.LINK, self._l("Reservations"), target="/reservations"),
        )
        body: list[Element] = []
        if parts == ["berths"]:
            body.append(Element(Control.HEADING, "Berths"))
            body.extend(
                Element(Control.ROW, b.code, target=f"/berths/{b.code}") for b in self._state.berths
            )
            if not self._state.berths:
                body.append(Element(Control.TEXT, "Berths", value="No berths listed"))
            body.append(Element(Control.BUTTON, self._l("Refresh tide table")))
        elif parts[0] == "berths" and len(parts) == 2:
            berth = self._berth(parts[1])
            body += [
                Element(Control.HEADING, f"Berth {berth.code}"),
                Element(Control.TEXT, "Max length (m)", value=str(berth.length)),
            ]
            if skipper:
                body.append(Element(Control.BUTTON, self._l("Reserve berth")))
        elif parts[0] == "berths":
            body += [
                Element(Control.HEADING, "Reserve"),
                Element(
                    Control.FIELD,
                    "Vessel",
                    name="vessel",
                    input=InputKind.CHOICE,
                    options=tuple(v.name for v in self._state.vessels),
                ),
                Element(Control.FIELD, "Nights", name="nights", input=InputKind.NUMBER),
                Element(Control.BUTTON, self._l("Confirm reservation")),
            ]
        elif parts == ["vessels"]:
            body.append(Element(Control.HEADING, "Vessels"))
            body.extend(
                Element(Control.ROW, v.name, target=f"/vessels/{n + 1}")
                for n, v in enumerate(self._state.vessels)
            )
            if skipper:
                body.append(Element(Control.BUTTON, self._l("Register vessel")))
        elif parts == ["vessels", "new"]:
            body += [
                Element(Control.HEADING, "Register vessel"),
                Element(Control.FIELD, "Vessel name", name="name", input=InputKind.TEXT),
                Element(Control.FIELD, "Length (m)", name="length", input=InputKind.NUMBER),
                Element(Control.BUTTON, self._l("Register")),
            ]
        elif parts[0] == "vessels":
            vessel = self._state.vessels[int(parts[1]) - 1]
            body += [
                Element(Control.HEADING, vessel.name),
                Element(Control.TEXT, "Length (m)", value=str(vessel.length)),
            ]
        elif parts == ["reservations"]:
            body.append(Element(Control.HEADING, "Reservations"))
            body.extend(
                Element(Control.ROW, f"Reservation {n + 1}", target=f"/reservations/{n + 1}")
                for n in range(len(self._state.reservations))
            )
            if not self._state.reservations:
                body.append(Element(Control.TEXT, "Reservations", value="Nothing booked"))
        else:
            booking = self._state.reservations[int(parts[1]) - 1]
            body += [
                Element(Control.HEADING, "Reservation"),
                Element(Control.TEXT, "Berth", value=booking.berth),
                Element(Control.TEXT, "Vessel", value=booking.vessel),
                Element(Control.TEXT, "Nights", value=str(booking.nights)),
                Element(Control.TEXT, "Status", value=booking.status),
            ]
            if not skipper and booking.status == "confirmed":
                body.append(Element(Control.BUTTON, self._l("Cancel reservation")))
        if self._alert:
            body.append(Element(Control.ALERT, self._alert))
        elements = (*nav, *body)
        if self._reverse:
            elements = tuple(reversed(elements))
        return Observation(self._route, self._release, self._role, elements)

    # interaction ----------------------------------------------------------
    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        element = find(self._render(), locator)
        self._alert = ""
        if element.control in (Control.LINK, Control.ROW):
            self._route = element.target
            return self._render()
        names = (
            "Refresh tide table",
            "Reserve berth",
            "Confirm reservation",
            "Register vessel",
            "Register",
            "Cancel reservation",
        )
        action = {self._l(text): text for text in names}.get(element.label)
        if action == "Reserve berth":
            self._route = f"{self._route}/reserve"
        elif action == "Confirm reservation":
            code = self._route.split("/")[2]
            vessel = inputs.get("vessel", "")
            nights = inputs.get("nights", "")
            known = {v.name for v in self._state.vessels}
            if vessel not in known or not nights.isdigit():
                self._alert = "Reservation could not be confirmed"
            elif not self._minimum <= int(nights) <= 14:
                self._alert = "Reservation could not be confirmed"
            else:
                self._state.reservations.append(_Reservation(code, vessel, int(nights)))
                self._route = f"/reservations/{len(self._state.reservations)}"
        elif action == "Register vessel":
            self._route = "/vessels/new"
        elif action == "Register":
            name = inputs.get("name", "").strip()
            length = inputs.get("length", "")
            if not name or not length.isdigit():
                self._alert = "Registration incomplete"
            else:
                self._state.vessels.append(_Vessel(name, int(length)))
                self._route = f"/vessels/{len(self._state.vessels)}"
        elif action == "Cancel reservation" and self._cancellation_works:
            self._state.reservations[int(self._route.split("/")[2]) - 1].status = "cancelled"
        return self._render()
