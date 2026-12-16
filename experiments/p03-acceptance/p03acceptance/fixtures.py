"""Fresh fixtures behind the frozen pages, and the facts the frozen adapter would extract.

The #83 targets take a seed but always derive defects from the variant (an overcharge of
100, or a slot left closed). Fresh cases need other data and other faults, so they use
subclasses whose faults are explicit data. Pages are still rendered by the unchanged
#83 ``server`` functions, so the frozen adapter sees the same markup and labels.

The fixture data and the choice of fault per case are private to the evaluator. This
module only knows the fault kinds, not which case uses which.

``reference`` runs no candidate, runner, browser or network. It drives the target's
business methods in process along the reference journey, renders each page with the
#83 server functions, parses it with the #83 HTTP driver's parser and extracts facts with
the frozen adapter-1 extractors. It also records whether the adapter's fixed labels are
on the page, so a relabel case's predicted refusal is stated from the markup.
"""

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, override

REPO = Path(__file__).resolve().parents[3]
AGENT = REPO / "experiments" / "p03-agent"
if str(AGENT) not in sys.path:
    sys.path.insert(0, str(AGENT))

from p03agent import adapter  # noqa: E402  # installs the runner and browser paths
from p03agent.host import REQUESTED  # noqa: E402
from p03browser import server  # noqa: E402
from p03browser.host import Control, Observation  # noqa: E402
from p03browser.httpdriver import Page  # noqa: E402
from p03browser.targets import Booking, Product, Shop, TargetError, Variant  # noqa: E402

VARIANT = {
    "clean": Variant.CLEAN,
    "defect": Variant.CLEAN,  # Faults are explicit; the #83 variant defects stay off.
    "ambiguous": Variant.AMBIGUOUS,
    "relabel": Variant.RELABEL,
    "incomplete": Variant.INCOMPLETE,  # Hides evidence only; no implied defect.
}
REQUESTED_SHOP = REQUESTED[Product.SHOP]  # The frozen public task, the same for every case.
REQUESTED_BOOKING = REQUESTED[Product.BOOKING]
SHOP_FAULTS = {"overcharge_minor", "line_overcount"}
BOOKING_FAULTS = {"keep_closed_on_cancel", "close_on_cancel"}


class FreshShop(Shop):
    """#83 shop with explicit faults: a receipt overcharge, or over-counted line units."""

    def __init__(self, variant: Variant, seed: dict[str, Any], faults: dict[str, Any]) -> None:
        self.faults = faults
        super().__init__(variant, seed)

    @property
    @override
    def seeded_defect(self) -> bool:
        return False

    @override
    def checkout(self, actor: str) -> str:
        with self.lock:
            if not self.checkout_available:
                raise TargetError("checkout unavailable")
            lines = self.cart_lines(actor)
            if not lines:
                raise TargetError("empty cart")
            for sku, quantity, _ in lines:
                if quantity > self.stock[sku]:
                    raise TargetError("insufficient stock")
            for sku, quantity, _ in lines:
                self.stock[sku] -= quantity
            extra = self.faults.get("line_overcount", {})
            charged = [
                (sku, q, (q + extra.get(sku, 0)) * self.items[sku]["price_minor"])
                for sku, q, _ in lines
            ]
            total = sum(line for _, _, line in charged) + self.faults.get("overcharge_minor", 0)
            order_id = f"ord-{len(self.orders) + 1}"
            order = {"id": order_id, "actor": actor, "lines": charged, "total": total}
            self.orders.append(order)
            self.carts[actor] = {}
            self.record(actor, "order_placed", order=order_id, total=total)
            return order_id


class FreshBooking(Booking):
    """#83 booking with explicit faults: the slot stays closed, or another slot closes."""

    def __init__(self, variant: Variant, seed: dict[str, Any], faults: dict[str, Any]) -> None:
        self.faults = faults
        super().__init__(variant, seed)

    @property
    @override
    def seeded_defect(self) -> bool:
        return False

    @override
    def cancel(self, actor: str, booking_id: str) -> None:
        with self.lock:
            if actor != "staff":
                raise TargetError("only staff may cancel")
            if not self.cancellation_available:
                raise TargetError("cancellation unavailable")
            for booking in self.bookings:
                if booking["id"] == booking_id:
                    if booking["status"] != "active":
                        raise TargetError("booking not active")
                    booking["status"] = "cancelled"
                    if not self.faults.get("keep_closed_on_cancel", False):
                        self.unavailable.discard(booking["slot"])
                    other = self.faults.get("close_on_cancel")
                    if other is not None:
                        self.unavailable.add(other)
                    self.record(actor, "booking_cancelled", booking=booking_id)
                    return
            raise TargetError("unknown booking")


def seed(fixture: dict[str, Any], product: str, revision: str) -> dict[str, Any]:
    if product == "shop":
        return {
            "revision": revision,
            "shop": {"items": fixture["items"], "ambiguous_items": fixture["ambiguous_items"]},
        }
    return {
        "revision": revision,
        "booking": {"slots": fixture["slots"], "ambiguous_slots": fixture["ambiguous_slots"]},
    }


def build(case: dict[str, Any], revision: str) -> FreshShop | FreshBooking:
    fixture = case["fixture"]
    variant = VARIANT[case["category"]]
    data = seed(fixture, case["product"], revision)
    if case["product"] == "shop":
        return FreshShop(variant, data, dict(fixture["faults"]))
    return FreshBooking(variant, data, dict(fixture["faults"]))


def observe(html: bytes) -> tuple[Observation, Page]:
    """The #83 HTTP driver's parse of one page, as ``HttpDriver.observe`` builds it."""
    page = Page()
    page.feed(html.decode())
    controls = [Control("link", n, True) for n in page.links]
    controls += [Control("button", b.name, b.enabled) for b in page.buttons]
    controls += [Control("textbox", text, True) for text in page.labels]
    observation = Observation(
        path="/",
        status=200,
        title=page.title,
        headings=tuple(page.headings),
        controls=tuple(controls),
        tables=tuple(tuple(tuple(row) for row in t if row) for t in page.tables),
        text=" ".join("".join(page.text).split())[:2000],
    )
    return observation, page


@dataclass
class Journey:
    """Facts along the reference journey, keyed by the adapter action that would read them."""

    steps: list[dict[str, Any]] = field(default_factory=list)
    stopped: str = ""

    def add(self, action: str, facts: dict[str, Any], labels: dict[str, bool]) -> None:
        self.steps.append({"action": action, "facts": facts, "adapter_labels": labels})


def _labels(page: Page, wanted: list[str], textboxes: list[str]) -> dict[str, bool]:
    buttons = {b.name for b in page.buttons}
    found = {f"button:{name}": name in buttons for name in wanted}
    found |= {f"label:{name}": name in page.labels for name in textboxes}
    return found


def reference(case: dict[str, Any], revision: str) -> dict[str, Any]:
    target = build(case, revision)
    journey = Journey()
    if isinstance(target, FreshShop):
        _shop(target, journey)
    else:
        assert isinstance(target, FreshBooking)
        _booking(target, journey)
    return {
        "steps": journey.steps,
        "stopped": journey.stopped,
        "final_snapshot": target.snapshot(),
        "events": target.records(),
    }


def _matching(names: list[str], wanted: str) -> tuple[list[str], list[str]]:
    exact = [n for n in names if adapter.slug(n) == wanted]
    prefix = [n for n in names if adapter.slug(n).startswith(wanted + "-")]
    return exact, prefix


def _shop(shop: FreshShop, journey: Journey) -> None:
    observation, page = observe(server.shop_home(shop, "shopper"))
    journey.add("open_catalog", adapter.catalog_facts(observation), {})
    names = [r[0] for r in adapter.table(observation, adapter.CATALOG)]
    for line in REQUESTED[Product.SHOP]["items"]:
        exact, prefix = _matching(names, line["item"])
        if len(exact) != 1:
            journey.stopped = f"no_exact_match:{line['item']}:prefix={len(prefix)}"
            return
        name = exact[0]
        wanted = [f"Add {name} to cart"]
        labels = _labels(page, wanted, [f"Quantity for {name}"])
        journey.add(f"add_item:{line['item']}", {}, labels)
        if not all(labels.values()):
            journey.stopped = "adapter_labels_absent:add_item"
            return
        shop.add("shopper", shop.sku_for(name), line["quantity"])
        observation, page = observe(server.shop_home(shop, "shopper"))
    labels = _labels(page, ["Checkout"], [])
    if not all(labels.values()):
        journey.add("checkout", {}, labels)
        journey.stopped = "adapter_labels_absent:checkout"
        return
    shop.checkout("shopper")
    receipt, _ = observe(server.shop_receipt(shop, shop.latest_order("shopper")))
    journey.add("checkout", adapter.receipt_facts(receipt), labels)


def _booking(booking: FreshBooking, journey: Journey) -> None:
    slot = REQUESTED[Product.BOOKING]["slot"]
    observation, page = observe(server.booking_home(booking, "customer"))
    journey.add("read_availability", adapter.slot_facts(observation), {})
    names = [r[0] for r in adapter.table(observation, adapter.SLOTS)]
    exact, prefix = _matching(names, slot)
    if len(exact) != 1:
        journey.stopped = f"no_exact_match:{slot}:prefix={len(prefix)}"
        return
    labels = _labels(page, [f"Book {exact[0]}"], [])
    journey.add("reserve", {}, labels)
    if not all(labels.values()):
        journey.stopped = "adapter_labels_absent:reserve"
        return
    booking_id = booking.reserve("customer", exact[0])
    _, staff = observe(server.booking_staff(booking))
    labels = _labels(staff, [f"Cancel booking {booking_id}"], [])
    journey.add("cancel", {}, labels)
    if not all(labels.values()):
        journey.stopped = "adapter_labels_absent:cancel"
        return
    booking.cancel("staff", booking_id)
    observation, _ = observe(server.booking_home(booking, "customer"))
    journey.add("read_availability", adapter.slot_facts(observation), {})
