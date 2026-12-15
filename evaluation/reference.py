"""Deterministic in-memory products, including explicitly selected seeded defects."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

DATA = Path(__file__).parent / "data" / "v1.json"


def load_data() -> dict[str, Any]:
    data = json.loads(DATA.read_text())
    if data["revision"] != "reference-v1":
        raise ValueError("unsupported fixture revision")
    return data


class Shop:
    """Integer minor units; checkout validates the entire cart before mutation."""

    def __init__(self, *, seeded: bool = False) -> None:
        self.seeded = seeded
        self.reset()

    def reset(self) -> None:
        self.products = deepcopy(load_data()["shop"])
        self.cart: dict[str, int] = {}
        self.orders: list[dict[str, Any]] = []

    def catalog(self) -> dict[str, Any]:
        return deepcopy(self.products)

    def add(self, sku: str, quantity: int) -> None:
        if type(quantity) is not int or quantity <= 0:
            raise ValueError("quantity must be a positive integer")
        if sku not in self.products:
            raise ValueError("unknown sku")
        self.cart[sku] = self.cart.get(sku, 0) + quantity

    def checkout(self) -> dict[str, Any]:
        if not self.cart:
            raise ValueError("empty cart")
        if any(self.products[sku]["stock"] < qty for sku, qty in self.cart.items()):
            raise ValueError("insufficient inventory")
        total = sum(self.products[sku]["price_minor"] * qty for sku, qty in self.cart.items())
        order = {
            "id": f"order-{len(self.orders) + 1}",
            "lines": dict(self.cart),
            "total_minor": total + (100 if self.seeded else 0),
        }
        for sku, qty in self.cart.items():
            self.products[sku]["stock"] -= qty
        self.cart.clear()
        self.orders.append(order)
        return deepcopy(order)

    def snapshot(self) -> dict[str, Any]:
        return deepcopy({"catalog": self.products, "cart": self.cart, "orders": self.orders})


class Booking:
    """Single-capacity slots with deterministic reservation IDs and cancellation."""

    def __init__(self, *, seeded: bool = False) -> None:
        self.seeded = seeded
        self.reset()

    def reset(self) -> None:
        self.slots: list[str] = list(load_data()["booking"]["slots"])
        self.reservations: dict[str, dict[str, str]] = {}
        self.occupied: set[str] = set()

    def availability(self) -> list[str]:
        return [slot for slot in self.slots if slot not in self.occupied]

    def reserve(self, slot: str) -> str:
        if slot not in self.slots:
            raise ValueError("unknown slot")
        if slot in self.occupied:
            raise ValueError("slot unavailable")
        reservation = f"reservation-{len(self.reservations) + 1}"
        self.reservations[reservation] = {"slot": slot, "status": "active"}
        self.occupied.add(slot)
        return reservation

    def cancel(self, reservation: str) -> None:
        if reservation not in self.reservations:
            raise ValueError("unknown reservation")
        record = self.reservations[reservation]
        if record["status"] == "cancelled":
            raise ValueError("already cancelled")
        record["status"] = "cancelled"
        if not self.seeded:
            self.occupied.remove(record["slot"])

    def snapshot(self) -> dict[str, Any]:
        return deepcopy({"available": self.availability(), "reservations": self.reservations})


def run_case(case_id: str) -> dict[str, Any]:
    """Return observations only. Every invocation starts with fresh fixture state."""
    if case_id not in {"shop-a", "shop-b", "booking-a", "booking-b"}:
        raise ValueError("unknown case")
    trace: list[dict[str, Any]] = []
    if case_id.startswith("shop"):
        shop = Shop(seeded=case_id == "shop-b")
        trace.append({"catalog": shop.catalog()})
        shop.add("mug", 2)
        trace.append({"cart": dict(shop.cart)})
        trace.append({"checkout": shop.checkout()})
        snapshot = shop.snapshot()
    else:
        booking = Booking(seeded=case_id == "booking-b")
        trace.append({"available": booking.availability()})
        reservation = booking.reserve(booking.slots[0])
        trace.append({"reservation": reservation, "available": booking.availability()})
        booking.cancel(reservation)
        trace.append({"cancelled": reservation, "available": booking.availability()})
        snapshot = booking.snapshot()
    return {"revision": "reference-v1", "case_id": case_id, "trace": trace, "state": snapshot}
