"""Synthetic target A: a community seed library (resettable, in memory).

Members request seed packets from a catalogue of varieties; curators add varieties
and approve loans. Internal fields prefixed with ``_`` are never rendered and act as
a hidden-oracle negative control. Nothing here is visible to the learner except
through the port.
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

ROLES = ("member", "curator")
DATASETS = ("empty", "sample")
SAMPLE = (("Amber Tomato", 10), ("Blue Lake Bean", 8), ("Calypso Squash", 6))
WORDS = ("Ruby", "Golden", "Winter", "Early", "Purple", "Striped", "Dwarf", "Giant")
CROPS = ("Kale", "Pepper", "Radish", "Melon", "Pea", "Chard", "Onion", "Leek")


@dataclass(slots=True)
class _Variety:
    name: str
    stock: int
    _germination: str = "internal-92"


@dataclass(slots=True)
class _Loan:
    variety: int
    packets: int
    status: str = "requested"
    _priority: str = "internal-tier-b"


@dataclass(slots=True)
class _State:
    varieties: list[_Variety] = field(default_factory=list)
    loans: list[_Loan] = field(default_factory=list)


class SeedLibrary:
    """Port implementation. ``allowance`` is the enforced packet limit per request."""

    def __init__(
        self,
        *,
        release: str = "seed-library 1.0",
        labels: Mapping[str, str] | None = None,
        allowance: int = 3,
        approval_works: bool = True,
        reverse: bool = False,
    ) -> None:
        self._release = release
        self._labels = dict(labels or {})
        self._allowance = allowance
        self._approval_works = approval_works
        self._reverse = reverse
        self._state = _State()
        self._role = ROLES[0]
        self._route = "/varieties"
        self._alert = ""

    def profile(self) -> Profile:
        return Profile(roles=ROLES, datasets=DATASETS)

    def reset(self, *, dataset: str, role: str) -> Observation:
        if role not in ROLES:
            raise ValueError(f"unknown role {role!r}")
        state = _State()
        rng = fresh_rng(dataset)
        if rng is not None:
            names = sorted({f"{rng.choice(WORDS)} {rng.choice(CROPS)}" for _ in range(4)})
            state.varieties = [_Variety(name, rng.randint(6, 12)) for name in names]
            state.loans = [_Loan(1, 1)]
        elif dataset == "sample":
            state.varieties = [_Variety(name, stock) for name, stock in SAMPLE]
            state.loans = [_Loan(1, 2)]
        elif dataset != "empty":
            raise ValueError(f"unknown dataset {dataset!r}")
        self._state = state
        self._role = role
        self._route = "/varieties"
        self._alert = ""
        return self._render()

    # rendering ------------------------------------------------------------
    def _l(self, text: str) -> str:
        return label(self._labels, text)

    def _nav(self) -> tuple[Element, ...]:
        return (
            Element(Control.LINK, self._l("Varieties"), target="/varieties"),
            Element(Control.LINK, self._l("Loans"), target="/loans"),
        )

    def _index(self, position: int) -> int:
        return int(self._route.split("/")[position]) - 1

    def _render(self) -> Observation:
        parts = self._route.strip("/").split("/")
        curator = self._role == "curator"
        body: list[Element] = []
        if parts == ["varieties"]:
            body.append(Element(Control.HEADING, "Varieties"))
            body.extend(
                Element(Control.ROW, v.name, target=f"/varieties/{n + 1}")
                for n, v in enumerate(self._state.varieties)
            )
            if not self._state.varieties:
                body.append(Element(Control.TEXT, "Catalogue", value="No varieties yet"))
            if curator:
                body.append(Element(Control.BUTTON, self._l("Add variety")))
        elif parts == ["varieties", "new"]:
            body += [
                Element(Control.HEADING, "New variety"),
                Element(Control.FIELD, "Variety name", name="name", input=InputKind.TEXT),
                Element(Control.FIELD, "Packets in stock", name="stock", input=InputKind.NUMBER),
                Element(Control.BUTTON, self._l("Save variety")),
            ]
        elif parts[0] == "varieties" and len(parts) == 2:
            variety = self._state.varieties[self._index(2)]
            body += [
                Element(Control.HEADING, variety.name),
                Element(Control.TEXT, "Packets in stock", value=str(variety.stock)),
                Element(Control.BUTTON, self._l("Print label")),
            ]
            if not curator:
                body.append(Element(Control.BUTTON, self._l("Request packets")))
        elif parts[0] == "varieties" and parts[2:] == ["request"]:
            variety = self._state.varieties[self._index(2)]
            body += [
                Element(Control.HEADING, "Request packets"),
                Element(Control.TEXT, "Variety", value=variety.name),
                Element(Control.FIELD, "Number of packets", name="packets", input=InputKind.NUMBER),
                Element(Control.BUTTON, self._l("Submit request")),
            ]
        elif parts == ["loans"]:
            body.append(Element(Control.HEADING, "Loans"))
            body.extend(
                Element(Control.ROW, f"Loan {n + 1}", target=f"/loans/{n + 1}")
                for n in range(len(self._state.loans))
            )
            if not self._state.loans:
                body.append(Element(Control.TEXT, "Loans", value="None yet"))
        else:
            loan = self._state.loans[self._index(2)]
            body += [
                Element(Control.HEADING, "Loan"),
                Element(
                    Control.TEXT, "Variety", value=self._state.varieties[loan.variety - 1].name
                ),
                Element(Control.TEXT, "Packets", value=str(loan.packets)),
                Element(Control.TEXT, "Status", value=loan.status),
            ]
            if curator and loan.status == "requested":
                body.append(Element(Control.BUTTON, self._l("Approve loan")))
        if self._alert:
            body.append(Element(Control.ALERT, self._alert))
        elements = (*self._nav(), *body)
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
        action = {self._l(text): text for text in self._actions()}.get(element.label)
        if action == "Add variety":
            self._route = "/varieties/new"
        elif action == "Save variety":
            name = inputs.get("name", "").strip()
            stock = inputs.get("stock", "")
            if not name or not stock.isdigit():
                self._alert = "Check the highlighted fields"
            else:
                self._state.varieties.append(_Variety(name, int(stock)))
                self._route = f"/varieties/{len(self._state.varieties)}"
        elif action == "Request packets":
            self._route = f"{self._route}/request"
        elif action == "Submit request":
            position = self._index(2)
            variety = self._state.varieties[position]
            packets = inputs.get("packets", "")
            amount = int(packets) if packets.isdigit() else 0
            if not 1 <= amount <= min(self._allowance, variety.stock):
                self._alert = "Request exceeds the allowance"
            else:
                variety.stock -= amount
                self._state.loans.append(_Loan(position + 1, amount))
                self._route = f"/loans/{len(self._state.loans)}"
        elif action == "Approve loan" and self._approval_works:
            self._state.loans[self._index(2)].status = "approved"
        return self._render()

    @staticmethod
    def _actions() -> tuple[str, ...]:
        return (
            "Add variety",
            "Save variety",
            "Print label",
            "Request packets",
            "Submit request",
            "Approve loan",
        )
