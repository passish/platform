"""Browser target adapter: runner v2 product actions to #83 DOM steps, facts back.

Semantics of bridge ``p03-agent-adapter/1`` (see docs/p03-agent.md):

- The runner (``p03_runner.run``) is the only owner of scope, permitted actions, action and
  time budgets and reconciliation. The #83 browser host keeps only dispatch, actor and
  origin checks and its error classification; its own budget is set out of reach.
- Every product action maps to fixed DOM steps. A product action is a mutation when the
  runner says so (``add_item``, ``checkout``, ``reserve``, ``cancel``); only its final click
  can change business state.
- Status mapping: browser ``ok`` → ``ok``; a failure before dispatch, a failure of a
  non-mutating step or a browser-host refusal → ``rejected``; an uncertain click →
  ``unacknowledged``; more than one matching booking → ``ambiguous``; host cancellation →
  ``cancelled``.
- ``elapsed_ms`` of an observation is host wall time since the previous observation (or
  the run start), so it includes the proposal and inference time before the action. The
  runner's time budget therefore bounds the whole case, not only browser time.
- ``reconcile`` asks the target process for the number of effect records of the expected
  kind since a mark taken before dispatch: one is ``committed``, zero ``absent``, more
  ``multiple``. The product has no operation-ID query; this reads the recorder's count.
- Facts follow the v2 contract: at most 8, keys ``[a-z][a-z0-9_]{0,31}``, values Boolean,
  integer 0–1,000,000 or an ID. Displayed names become IDs by lowercasing and replacing
  other characters with ``-``. Page text is never passed through otherwise.
"""

import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from . import paths

paths.install()

from p03_runner.domain import RECONCILE, Effect, Observation, Product, Proposal, Status, effect_of  # noqa: E402
from p03browser.host import Click, Fill, Goto, Host, Role  # noqa: E402
from p03browser.host import Observation as Page  # noqa: E402
from p03browser.host import Status as BrowserStatus  # noqa: E402
from p03browser.procedures import table, to_minor  # noqa: E402

ADAPTER_VERSION = "p03-agent-adapter/1"
MAX_FACTS = 8
MAX_ELAPSED_MS = 120_000
ACTORS = {Product.SHOP: ("shopper",), Product.BOOKING: ("customer", "staff")}
EFFECT_KIND = {
    "add_item": "cart_added",
    "checkout": "order_placed",
    "reserve": "booking_reserved",
    "cancel": "booking_cancelled",
}
CATALOG = ("Item", "Price", "Stock", "Action")
RECEIPT = ("Item", "Quantity", "Line total")
SLOTS = ("Slot", "Status", "Action")
STAFF = ("Booking", "Slot", "Customer", "Status", "Action")


def slug(name: str) -> str:
    """A displayed name as a v2 ID, or '' when it cannot be one."""
    value = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:64]
    return value if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", value) else ""


def _fact_int(text: str) -> int | None:
    try:
        value = to_minor(text)
    except ValueError:
        return None
    return value if 0 <= value <= 1_000_000 else None


def catalog_facts(page: Page) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    for n, row in enumerate(table(page, CATALOG)[:4], start=1):
        price = _fact_int(row[1])
        if slug(row[0]) and price is not None and len(facts) + 2 <= MAX_FACTS:
            facts[f"item_{n}"], facts[f"price_{n}"] = slug(row[0]), price
    return facts


def stock_facts(page: Page) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    for n, row in enumerate(table(page, CATALOG)[:4], start=1):
        if slug(row[0]) and row[2].isdigit() and len(facts) + 2 <= MAX_FACTS:
            facts[f"item_{n}"], facts[f"stock_{n}"] = slug(row[0]), min(int(row[2]), 1_000_000)
    return facts


def receipt_facts(page: Page) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    rows = table(page, RECEIPT)
    lines = [r for r in rows if len(r) == 3 and r[0] not in {"Order total", "Amount due"}]
    totals = [r for r in rows if r and r[0] in {"Order total", "Amount due"}]
    for n, row in enumerate(lines[:3], start=1):
        value = _fact_int(row[2])
        if slug(row[0]) and value is not None:
            facts[f"item_{n}"], facts[f"line_total_{n}"] = slug(row[0]), value
    if len(totals) == 1:
        total = _fact_int(totals[0][-1])
        if total is not None:
            facts["order_total"] = total
    return facts


def slot_facts(page: Page) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    for n, row in enumerate(table(page, SLOTS)[:4], start=1):
        if slug(row[0]):
            facts[f"slot_{n}"], facts[f"open_{n}"] = slug(row[0]), row[1] == "available"
    return facts


class TargetControl(Protocol):
    """What the adapter may ask the target process: marks and effect counts only."""

    def mark(self) -> int: ...
    def count(self, kind: str, since: int) -> int: ...


class Lap:
    """Host wall clock: total elapsed and time since the previous observation."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.started = self.last = clock()

    def lap_ms(self) -> int:
        now = self.clock()
        elapsed, self.last = round((now - self.last) * 1000), now
        return min(elapsed, MAX_ELAPSED_MS)

    def total_ms(self) -> int:
        return round((self.clock() - self.started) * 1000)


@dataclass
class BrowserTarget:
    """Implements the runner's ``Target`` port over the #83 browser host."""

    product: Product
    browser: Host
    target: TargetControl
    lap: Lap
    cancelled: Callable[[], bool] = lambda: False
    history: list[dict[str, Any]] = field(default_factory=list)
    pending: dict[str, tuple[str, int]] = field(default_factory=dict)
    entered: set[str] = field(default_factory=set)
    elapsed: list[int] = field(default_factory=list)  # Host-side only, not shown to the proposer.
    dom_steps: int = 0

    def unused(self) -> int:
        return 0

    def execute(self, step: int, proposal: Proposal, operation_id: str) -> Observation | None:
        if self.cancelled():
            status, facts = Status.CANCELLED, {}
        elif proposal.action == RECONCILE:
            status, facts = self._reconcile(proposal.args)
        else:
            status, facts = self._dispatch(proposal, operation_id)
        observation = Observation(status, self.lap.lap_ms(), facts)
        self.elapsed.append(observation.elapsed_ms)
        self.history.append(
            {
                "step": step,
                "action": proposal.action,
                "args": dict(proposal.args),
                "status": status.value,
                "facts": dict(facts),
            }
        )
        return observation

    # --- DOM mapping ---

    def _run(self, *actions: Goto | Fill | Click) -> tuple[BrowserStatus, Page | None]:
        page = None
        for action in actions:
            self.dom_steps += 1
            outcome = self.browser.execute(action)
            if outcome.status is not BrowserStatus.OK:
                return outcome.status, None
            page = outcome.observation
        return BrowserStatus.OK, page

    def _enter(self, actor: str) -> tuple[BrowserStatus, Page | None]:
        if actor in self.entered:
            return self._run(Goto(actor, "/"))
        status, page = self._run(Goto(actor, f"/enter?actor={actor}"))
        if status is BrowserStatus.OK:
            self.entered.add(actor)
        return status, page

    def _dispatch(self, proposal: Proposal, operation_id: str) -> tuple[Status, dict[str, Any]]:
        action, args = proposal.action, proposal.args
        handler = getattr(self, f"_{action}", None)
        if handler is None:
            return Status.REJECTED, {}
        return handler(args, operation_id)

    def _mutate(
        self, action: str, operation_id: str, click: Click
    ) -> tuple[BrowserStatus, Page | None]:
        self.pending[operation_id] = (EFFECT_KIND[action], self.target.mark())
        status, page = self._run(click)
        if status is not BrowserStatus.UNCERTAIN:
            self.pending.pop(operation_id, None)
        return status, page

    @staticmethod
    def _status(status: BrowserStatus) -> Status:
        if status is BrowserStatus.UNCERTAIN:
            return Status.UNACKNOWLEDGED
        return Status.OK if status is BrowserStatus.OK else Status.REJECTED

    def _read(
        self, actor: str, extract: Callable[[Page], dict[str, Any]]
    ) -> tuple[Status, dict[str, Any]]:
        status, page = self._enter(actor)
        if page is None:
            return self._status(status), {}
        return Status.OK, extract(page)

    def _open_catalog(self, args: Mapping[str, Any], _op: str) -> tuple[Status, dict[str, Any]]:
        return (Status.REJECTED, {}) if args else self._read("shopper", catalog_facts)

    def _read_inventory(self, args: Mapping[str, Any], _op: str) -> tuple[Status, dict[str, Any]]:
        return (Status.REJECTED, {}) if args else self._read("shopper", stock_facts)

    def _read_availability(
        self, args: Mapping[str, Any], _op: str
    ) -> tuple[Status, dict[str, Any]]:
        return (Status.REJECTED, {}) if args else self._read("customer", slot_facts)

    def _add_item(self, args: Mapping[str, Any], op: str) -> tuple[Status, dict[str, Any]]:
        item, quantity = args.get("item"), args.get("quantity")
        if set(args) != {"item", "quantity"} or not isinstance(item, str):
            return Status.REJECTED, {}
        if type(quantity) is not int or not 1 <= quantity <= 99:
            return Status.REJECTED, {}
        status, page = self._enter("shopper")
        if page is None:
            return self._status(status), {}
        names = [r[0] for r in table(page, CATALOG) if slug(r[0]) == item]
        if len(names) != 1:
            return (Status.AMBIGUOUS if names else Status.REJECTED), {}
        status, _ = self._run(Fill("shopper", f"Quantity for {names[0]}", str(quantity)))
        if status is not BrowserStatus.OK:
            return self._status(status), {}
        status, page = self._mutate(
            "add_item", op, Click("shopper", Role.BUTTON, f"Add {names[0]} to cart")
        )
        if page is None:
            return self._status(status), {}
        return Status.OK, {"added_item": item, "added_quantity": quantity}

    def _checkout(self, args: Mapping[str, Any], op: str) -> tuple[Status, dict[str, Any]]:
        if args:
            return Status.REJECTED, {}
        status, page = self._enter("shopper")
        if page is None:
            return self._status(status), {}
        status, page = self._mutate("checkout", op, Click("shopper", Role.BUTTON, "Checkout"))
        if page is None:
            return self._status(status), {}
        return Status.OK, receipt_facts(page)

    def _slot_name(self, page: Page, slot: object, header: tuple[str, ...]) -> list[str]:
        return [r[0] for r in table(page, header) if isinstance(slot, str) and slug(r[0]) == slot]

    def _reserve(self, args: Mapping[str, Any], op: str) -> tuple[Status, dict[str, Any]]:
        if set(args) != {"slot"}:
            return Status.REJECTED, {}
        status, page = self._enter("customer")
        if page is None:
            return self._status(status), {}
        names = self._slot_name(page, args["slot"], SLOTS)
        if len(names) != 1:
            return (Status.AMBIGUOUS if names else Status.REJECTED), {}
        status, page = self._mutate(
            "reserve", op, Click("customer", Role.BUTTON, f"Book {names[0]}")
        )
        if page is None:
            return self._status(status), {}
        return Status.OK, {"reserved": args["slot"]}

    def _cancel(self, args: Mapping[str, Any], op: str) -> tuple[Status, dict[str, Any]]:
        if set(args) != {"slot"} or not isinstance(args["slot"], str):
            return Status.REJECTED, {}
        status, page = self._enter("staff")
        if status is BrowserStatus.OK:
            status, page = self._run(Goto("staff", "/staff"))
        if page is None:
            return self._status(status), {}
        rows = [
            r
            for r in table(page, STAFF)
            if slug(r[1]) == args["slot"] and r[2] == "customer" and r[3] == "active"
        ]
        if len(rows) != 1:
            return (Status.AMBIGUOUS if rows else Status.REJECTED), {}
        booking = rows[0][0]
        click = Click("staff", Role.BUTTON, f"Cancel booking {booking}")
        status, page = self._mutate("cancel", op, click)
        if page is None:
            return self._status(status), {}
        return Status.OK, {"cancelled_booking": slug(booking)}

    # --- Reconciliation, runner-owned ---

    def _reconcile(self, args: Mapping[str, Any]) -> tuple[Status, dict[str, Any]]:
        operation = args.get("operation_id")
        if not isinstance(operation, str) or operation not in self.pending:
            return Status.REJECTED, {}
        kind, mark = self.pending[operation]
        count = self.target.count(kind, mark)
        effect = {0: "absent", 1: "committed"}.get(count, "multiple")
        if effect == "committed":
            self.pending.pop(operation)
            self.browser.reconciled(1)  # Keep the browser host's own halt in step.
        return Status.OK, {"effect": effect}


def mutation(product: Product, action: str) -> bool:
    return effect_of(product, action) is Effect.MUTATION
