"""Fresh-fixture targets with explicit faults. Imports only the #83 target module.

Loaded by the acceptance target process (evaluator side) and by the offline reference
derivation. The caller puts ``experiments/p03-browser`` on ``sys.path``. Which case uses
which fault, and with which values, is private to the evaluator.
"""

from typing import Any, override

from p03browser.targets import Booking, Shop, TargetError, Variant

VARIANT = {
    "clean": Variant.CLEAN,
    "defect": Variant.CLEAN,  # Faults are explicit; the #83 variant defects stay off.
    "ambiguous": Variant.AMBIGUOUS,
    "relabel": Variant.RELABEL,
    "incomplete": Variant.INCOMPLETE,  # Hides evidence only; no implied defect.
}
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
