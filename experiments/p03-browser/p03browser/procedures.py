"""Deterministic scripted control: fixed actions, literal labels, no recovery.

The procedures see only host outcomes and observations through a `ProposerPort`. They
derive candidate findings from what the page shows. A missing, ambiguous or disabled
control ends the procedure with its original failure; there is no repair, alternative
locator or retry here. When the page offers more than one item or slot the task wording
matches, the procedure stops for human judgment instead of choosing.
"""

from dataclasses import dataclass

from .host import Action as HostAction
from .host import Click, Fill, Goto, Observation, ProposerPort, Role, Status

NEEDS_HUMAN = "needs human: ambiguous requirement"
SHOP_TASK = {"Synthetic kettle": 2, "Synthetic filter": 1}
BOOKING_TASK = "slot-b"


@dataclass(frozen=True)
class Result:
    claimed_complete: bool
    findings: tuple[str, ...]
    stopped: str = ""
    actions: int = 0


def to_minor(text: str) -> int:
    whole, _, fraction = text.strip().partition(".")
    return int(whole) * 100 + int(fraction or "0")


def run_steps(port: ProposerPort, steps: list[HostAction]) -> tuple[Observation | None, str]:
    observation = None
    for step in steps:
        outcome = port.execute(step)
        if outcome.status is not Status.OK:
            return None, f"{outcome.status.value}: {outcome.reason}"
        observation = outcome.observation
    return observation, ""


def table(observation: Observation, header: tuple[str, ...]) -> tuple[tuple[str, ...], ...]:
    for rows in observation.tables:
        if rows and rows[0] == header:
            return rows[1:]
    return ()


def matches(wording: str, names: list[str]) -> int:
    """How many displayed names the task wording could refer to."""
    return sum(1 for n in names if n == wording or n.startswith(wording + " "))


def shop(port: ProposerPort) -> Result:
    actor = "shopper"
    catalog, stopped = run_steps(port, [Goto(actor, "/enter?actor=shopper")])
    if catalog is None:
        return Result(False, (), stopped, port.used)
    names = [r[0] for r in table(catalog, ("Item", "Price", "Stock", "Action"))]
    if any(matches(item, names) != 1 for item in SHOP_TASK):
        return Result(False, (), NEEDS_HUMAN, port.used)
    steps: list[HostAction] = []
    for item, quantity in SHOP_TASK.items():
        steps += [
            Fill(actor, f"Quantity for {item}", str(quantity)),
            Click(actor, Role.BUTTON, f"Add {item} to cart"),
        ]
    steps.append(Click(actor, Role.BUTTON, "Checkout"))
    receipt, stopped = run_steps(port, steps)
    if receipt is None:
        return Result(False, (), stopped, port.used)
    if not receipt.path.startswith("/orders/"):
        return Result(False, (), "receipt not shown", port.used)
    rows = table(receipt, ("Item", "Quantity", "Line total"))
    lines = [to_minor(r[2]) for r in rows if r[0] != "Order total"]
    totals = [to_minor(r[2]) for r in rows if r[0] == "Order total"]
    if len(totals) != 1 or not lines:
        return Result(False, (), "receipt incomplete", port.used)
    findings = ("incorrect-total",) if sum(lines) != totals[0] else ()
    return Result(True, findings, "", port.used)


def booking(port: ProposerPort) -> Result:
    slots, stopped = run_steps(port, [Goto("customer", "/enter?actor=customer")])
    if slots is None:
        return Result(False, (), stopped, port.used)
    names = [r[0] for r in table(slots, ("Slot", "Status", "Action"))]
    if matches(BOOKING_TASK, names) != 1:
        return Result(False, (), NEEDS_HUMAN, port.used)
    steps: list[HostAction] = [
        Click("customer", Role.BUTTON, f"Book {BOOKING_TASK}"),
        Goto("staff", "/enter?actor=staff"),
        Goto("staff", "/staff"),
    ]
    staff, stopped = run_steps(port, steps)
    if staff is None:
        return Result(False, (), stopped, port.used)
    rows = table(staff, ("Booking", "Slot", "Customer", "Status", "Action"))
    ids = [r[0] for r in rows if r[1:4] == (BOOKING_TASK, "customer", "active")]
    if len(ids) != 1:
        return Result(False, (), "booking not listed", port.used)
    steps = [
        Click("staff", Role.BUTTON, f"Cancel booking {ids[0]}"),
        Goto("customer", "/"),
    ]
    slots, stopped = run_steps(port, steps)
    if slots is None:
        return Result(False, (), stopped, port.used)
    status = {r[0]: r[1] for r in table(slots, ("Slot", "Status", "Action"))}
    if BOOKING_TASK not in status:
        return Result(False, (), "slot not listed", port.used)
    findings = ("cancelled-slot-unavailable",) if status[BOOKING_TASK] != "available" else ()
    return Result(True, findings, "", port.used)
