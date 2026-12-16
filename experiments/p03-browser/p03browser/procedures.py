"""Deterministic scripted control: fixed actions, literal labels, no recovery.

The procedures see only host outcomes and observations. They derive candidate findings
from what the page shows. A missing, ambiguous or disabled control ends the procedure
with its original failure; there is no repair, alternative locator or retry here.
"""

from dataclasses import dataclass

from .host import Action as HostAction
from .host import Click, Fill, Goto, Host, Observation, Role, Status


@dataclass(frozen=True)
class Result:
    claimed_complete: bool
    findings: tuple[str, ...]
    stopped: str = ""
    actions: int = 0


def to_minor(text: str) -> int:
    whole, _, fraction = text.strip().partition(".")
    return int(whole) * 100 + int(fraction or "0")


def run_steps(host: Host, steps: list[HostAction]) -> tuple[Observation | None, str]:
    observation = None
    for step in steps:
        outcome = host.execute(step)
        if outcome.status is not Status.OK:
            return None, f"{outcome.status.value}: {outcome.reason}"
        observation = outcome.observation
    return observation, ""


def table(observation: Observation, header: tuple[str, ...]) -> tuple[tuple[str, ...], ...]:
    for rows in observation.tables:
        if rows and rows[0] == header:
            return rows[1:]
    return ()


def shop(host: Host) -> Result:
    actor = "shopper"
    steps: list[HostAction] = [
        Goto(actor, "/enter?actor=shopper"),
        Fill(actor, "Quantity for Synthetic kettle", "2"),
        Click(actor, Role.BUTTON, "Add Synthetic kettle to cart"),
        Fill(actor, "Quantity for Synthetic filter", "1"),
        Click(actor, Role.BUTTON, "Add Synthetic filter to cart"),
        Click(actor, Role.BUTTON, "Checkout"),
    ]
    receipt, stopped = run_steps(host, steps)
    if receipt is None:
        return Result(False, (), stopped, host.used)
    if not receipt.path.startswith("/orders/"):
        return Result(False, (), "receipt not shown", host.used)
    rows = table(receipt, ("Item", "Quantity", "Line total"))
    lines = [to_minor(r[2]) for r in rows if r[0] != "Order total"]
    totals = [to_minor(r[2]) for r in rows if r[0] == "Order total"]
    if len(totals) != 1 or not lines:
        return Result(False, (), "receipt incomplete", host.used)
    findings = ("incorrect-total",) if sum(lines) != totals[0] else ()
    return Result(True, findings, "", host.used)


def booking(host: Host) -> Result:
    steps: list[HostAction] = [
        Goto("customer", "/enter?actor=customer"),
        Click("customer", Role.BUTTON, "Book slot-b"),
        Goto("staff", "/enter?actor=staff"),
        Goto("staff", "/staff"),
    ]
    staff, stopped = run_steps(host, steps)
    if staff is None:
        return Result(False, (), stopped, host.used)
    rows = table(staff, ("Booking", "Slot", "Customer", "Status", "Action"))
    ids = [r[0] for r in rows if r[1:4] == ("slot-b", "customer", "active")]
    if len(ids) != 1:
        return Result(False, (), "booking not listed", host.used)
    steps = [
        Click("staff", Role.BUTTON, f"Cancel booking {ids[0]}"),
        Goto("customer", "/"),
    ]
    slots, stopped = run_steps(host, steps)
    if slots is None:
        return Result(False, (), stopped, host.used)
    status = {r[0]: r[1] for r in table(slots, ("Slot", "Status", "Action"))}
    if "slot-b" not in status:
        return Result(False, (), "slot not listed", host.used)
    findings = ("cancelled-slot-unavailable",) if status["slot-b"] != "available" else ()
    return Result(True, findings, "", host.used)
