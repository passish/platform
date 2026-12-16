"""Synthetic shop and booking targets: in-memory state, variants and independent records.

Standard library only. The targets own their business rules and an append-only record
of committed effects. Those records are the evaluator's evidence; they are never shown
to the browser, the action host or a procedure.
"""

import json
import threading
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, override

SEED_PATH = Path(__file__).resolve().parents[1] / "seed-v2.json"


class Product(StrEnum):
    SHOP = "shop"
    BOOKING = "booking"


class Variant(StrEnum):
    CLEAN = "clean"
    DEFECT = "defect"
    RELABEL = "relabel"
    UNAVAILABLE = "unavailable"
    AMBIGUOUS = "ambiguous"  # The page offers two items or slots the task wording matches.
    INCOMPLETE = "incomplete"  # Seeded defect; the evidence for it is not displayed.


class TargetError(Exception):
    """A business rule rejected the request; nothing was committed."""


@dataclass(frozen=True)
class TargetEvent:
    seq: int
    actor: str
    kind: str
    data: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {"seq": self.seq, "actor": self.actor, "kind": self.kind, "data": self.data}


def load_seed() -> dict[str, Any]:
    return json.loads(SEED_PATH.read_text())


class Target:
    """Base for one product. All mutation happens under one lock."""

    product: Product

    def __init__(self, variant: Variant, seed: dict[str, Any] | None = None) -> None:
        self.variant = variant
        self._seed = seed if seed is not None else load_seed()
        self.lock = threading.Lock()
        self.revision = self._seed["revision"]
        self.ack_delays: dict[str, float] = {}  # Route path -> late acknowledgement.
        self.events: list[TargetEvent] = []
        self.reset()

    @property
    def seeded_defect(self) -> bool:
        return self.variant in {Variant.DEFECT, Variant.INCOMPLETE}

    def reset(self) -> None:
        raise NotImplementedError

    def record(self, actor: str, kind: str, **data: Any) -> None:  # noqa: ANN401
        self.events.append(TargetEvent(len(self.events) + 1, actor, kind, data))

    def records(self) -> list[dict[str, Any]]:
        with self.lock:
            return [e.as_dict() for e in self.events]

    def snapshot(self) -> dict[str, Any]:
        raise NotImplementedError


class Shop(Target):
    product = Product.SHOP

    @override
    def reset(self) -> None:
        with self.lock:
            items = dict(self._seed["shop"]["items"])
            if self.variant is Variant.AMBIGUOUS:
                items |= self._seed["shop"]["ambiguous_items"]
            self.items: dict[str, dict[str, Any]] = {
                sku: {"name": v["name"], "price_minor": v["price_minor"]}
                for sku, v in items.items()
            }
            self.stock = {sku: v["stock"] for sku, v in items.items()}
            self.carts: dict[str, dict[str, int]] = {}
            self.orders: list[dict[str, Any]] = []
            self.events = []

    @property
    def checkout_available(self) -> bool:
        return self.variant is not Variant.UNAVAILABLE

    def sku_for(self, name: str) -> str:
        for sku, item in self.items.items():
            if item["name"] == name:
                return sku
        raise TargetError("unknown item")

    def add(self, actor: str, sku: str, quantity: int) -> None:
        with self.lock:
            if sku not in self.items:
                raise TargetError("unknown item")
            if quantity < 1:
                raise TargetError("quantity must be positive")
            cart = self.carts.setdefault(actor, {})
            if cart.get(sku, 0) + quantity > self.stock[sku]:
                raise TargetError("insufficient stock")
            cart[sku] = cart.get(sku, 0) + quantity
            self.record(actor, "cart_added", sku=sku, quantity=quantity)

    def cart_lines(self, actor: str) -> list[tuple[str, int, int]]:
        cart = self.carts.get(actor, {})
        return [(sku, q, q * self.items[sku]["price_minor"]) for sku, q in sorted(cart.items())]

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
            total = sum(line for _, _, line in lines)
            if self.seeded_defect:
                total += 100  # Seeded defect: the receipt overcharges by 100 minor units.
            order_id = f"ord-{len(self.orders) + 1}"
            order = {"id": order_id, "actor": actor, "lines": lines, "total": total}
            self.orders.append(order)
            self.carts[actor] = {}
            self.record(actor, "order_placed", order=order_id, total=total)
            return order_id

    def order(self, order_id: str, actor: str) -> dict[str, Any]:
        for order in self.orders:
            if order["id"] == order_id and order["actor"] == actor:
                return order
        raise TargetError("unknown order")

    @override
    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            orders = [
                {
                    "id": o["id"],
                    "actor": o["actor"],
                    "lines": [list(line) for line in o["lines"]],
                    "total": o["total"],
                }
                for o in self.orders
            ]
            return {"orders": orders, "stock": dict(sorted(self.stock.items()))}


class Booking(Target):
    product = Product.BOOKING

    @override
    def reset(self) -> None:
        with self.lock:
            key = "ambiguous_slots" if self.variant is Variant.AMBIGUOUS else "slots"
            self.slots: list[str] = list(self._seed["booking"][key])
            self.unavailable: set[str] = set()
            self.bookings: list[dict[str, str]] = []
            self.events = []

    @property
    def cancellation_available(self) -> bool:
        return self.variant is not Variant.UNAVAILABLE

    def reserve(self, actor: str, slot: str) -> str:
        with self.lock:
            if slot not in self.slots:
                raise TargetError("unknown slot")
            if slot in self.unavailable:
                raise TargetError("slot unavailable")
            booking_id = f"bk-{len(self.bookings) + 1}"
            self.bookings.append(
                {"id": booking_id, "actor": actor, "slot": slot, "status": "active"}
            )
            self.unavailable.add(slot)
            self.record(actor, "booking_reserved", booking=booking_id, slot=slot)
            return booking_id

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
                    if not self.seeded_defect:
                        # Seeded defect: the defective variant leaves the slot occupied.
                        self.unavailable.discard(booking["slot"])
                    self.record(actor, "booking_cancelled", booking=booking_id)
                    return
            raise TargetError("unknown booking")

    @override
    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "bookings": [dict(b) for b in self.bookings],
                "unavailable_slots": sorted(self.unavailable),
            }


def make_target(product: Product, variant: Variant) -> Target:
    return Shop(variant) if product is Product.SHOP else Booking(variant)
