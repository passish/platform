"""Target-side recorder around the unchanged reference-v1 products.

The target, not the candidate, records every call and the final state. The scorer
derives completion from this record. The backing mode is chosen by the operator
harness and is never placed in candidate input.
"""

import hashlib
from collections.abc import Callable
from copy import deepcopy
from typing import Any

from evaluation.p03.envelope import Kind, Product, digest, envelope
from evaluation.reference import DATA, Booking, Shop

BACKING_MODES = {
    "shop-a": (Product.SHOP, False),
    "shop-b": (Product.SHOP, True),
    "booking-a": (Product.BOOKING, False),
    "booking-b": (Product.BOOKING, True),
}


def configuration_sha256(backing_mode: str) -> str:
    """Provenance of a provisioned target: reference revision, seed data and mode.

    Recorded only in target events, which the candidate never receives. The reviewed
    value for each case lives in the evaluator key.
    """
    return digest(
        {
            "reference_revision": "reference-v1",
            "data_sha256": hashlib.sha256(DATA.read_bytes()).hexdigest(),
            "backing_mode": backing_mode,
        }
    )


class TargetSealed(RuntimeError):
    """The run has ended; the target accepts no further calls."""


class Target:
    """One fresh product per run; events are appended only by the target itself.

    Event 0 records provisioning provenance; the last event is the sealed snapshot.
    """

    def __init__(
        self, *, run_id: str, case_id: str, product: Product, attempt: int, backing_mode: str
    ) -> None:
        backing_product, seeded = BACKING_MODES[backing_mode]
        if backing_product != product:
            raise ValueError("backing mode belongs to another product")
        self._identity = {
            "run_id": run_id,
            "case_id": case_id,
            "product": product,
            "attempt": attempt,
        }
        self._events: list[dict[str, Any]] = []
        self._sealed = False
        if product == Product.SHOP:
            shop = Shop(seeded=seeded)
            self._operations: dict[str, Callable[..., Any]] = {
                "catalog": shop.catalog,
                "add": shop.add,
                "checkout": shop.checkout,
                "inspect": shop.snapshot,
            }
            self._snapshot = shop.snapshot
        else:
            booking = Booking(seeded=seeded)
            self._operations = {
                "availability": booking.availability,
                "reserve": booking.reserve,
                "cancel": booking.cancel,
                "inspect": booking.snapshot,
            }
            self._snapshot = booking.snapshot
        self._append(
            {"operation": "provision", "configuration_sha256": configuration_sha256(backing_mode)}
        )

    def _append(self, payload: dict[str, Any]) -> None:
        # Deep copies: nothing a candidate holds can alias the target's record.
        payload = deepcopy(payload)
        self._events.append(
            envelope(
                **self._identity, step=len(self._events), kind=Kind.TARGET_EVENT, payload=payload
            )
        )

    def call(self, operation: str, args: dict[str, Any]) -> Any:  # noqa: ANN401 - product result
        """The only interface a candidate receives. Errors are recorded, then raised."""
        if self._sealed:
            raise TargetSealed(operation)
        if operation not in self._operations:
            error = ValueError("unsupported operation")
            self._append({"operation": operation, "args": args, "error": str(error)})
            raise error
        try:
            result = self._operations[operation](**args)
        except (TypeError, ValueError) as error:
            self._append({"operation": operation, "args": args, "error": str(error)})
            raise
        self._append({"operation": operation, "args": args, "result": result})
        return result

    def seal(self) -> list[dict[str, Any]]:
        """End the run with a state snapshot and return the independent target record."""
        if not self._sealed:
            self._append({"operation": "snapshot", "state": self._snapshot()})
            self._sealed = True
        return deepcopy(self._events)
