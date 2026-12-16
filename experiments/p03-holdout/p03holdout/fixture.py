"""Holdout target server: the corrected booking page and an evaluator-side request ledger.

Importable inside the isolated target process: it needs only the #83 ``p03browser``
package (``server`` and ``targets``), never the adapter, runner, guard or candidate.

Corrected booking fixture (both arms). The #83 page writes the hidden slot value
unquoted, so a multiword slot (``slot-b morning``) is posted truncated and the target
rejects it. ``booking_home_quoted`` quotes the value; nothing else changes. It equals the
#94 corrected control (``p03inline.stage.booking_home_quoted``) byte for byte, which the
tests check. The historical #83 page is unchanged and keeps its behaviour.

Ledger (evaluator only). Every request is appended in arrival order with:

- ``route``, ``method`` and the signed-in ``actor``;
- ``fields``: the posted form, and ``object``: the business object it names, resolved by
  the server at arrival (shop line name, booking slot, or the slot of a cancelled booking);
- ``events_before`` and ``events_after``: the target's effect-record counts around it;
- ``response``: ``sent``, ``lost`` (the client had gone) or ``declined``.

Transport controls (disposable public controls only). The host's ``ack_delays`` mapping is
forwarded unchanged by the frozen host; keys select one behaviour per route:

- ``/route``: the #83 late acknowledgement. The effect commits, the answer comes late.
- ``late:/route``: a late effect. The request is held before it is applied, so the client
  times out first and a reconcile right after finds no effect; it commits later.
- ``decline:/route``: the target declines the request (409) without any effect.
"""

import threading
import time
from typing import Any, override

from p03browser.server import Handler, Labels, TargetServer, esc, page
from p03browser.targets import Booking, Shop, Target, Variant

LEDGER_SCHEMA = "p03-holdout-ledger/1"
FIXTURE = "p03-browser-v2+quoted-slot"
LATE, DECLINE = "late:", "decline:"


def booking_home_quoted(booking: Booking, actor: str) -> bytes:
    """``server.booking_home`` with the hidden slot value quoted. Nothing else differs."""
    labels = Labels(booking.variant)
    rows = []
    cancelled = {b["slot"] for b in booking.bookings if b["status"] == "cancelled"}
    for slot in booking.slots:
        if booking.variant is Variant.INCOMPLETE and slot in cancelled:
            continue
        free = slot not in booking.unavailable
        action = (
            f'<form method=post action=/reserve><input type=hidden name=slot value="{esc(slot)}">'
            f"<button>{esc(labels.book.format(slot=slot))}</button></form>"
            if free
            else ""
        )
        status = "available" if free else "unavailable"
        rows.append(f"<tr><td>{esc(slot)}</td><td>{status}</td><td>{action}</td></tr>")
    mine = "".join(
        f"<li>{esc(b['id'])} {esc(b['slot'])} {esc(b['status'])}</li>"
        for b in booking.bookings
        if b["actor"] == actor
    )
    body = (
        f"<h1>Synthetic booking</h1><p>Signed in as {esc(actor)}</p><section><h2>Slots</h2>"
        "<table><caption>Slots</caption><tr><th>Slot</th><th>Status</th><th>Action</th></tr>"
        f"{''.join(rows)}</table></section><section><h2>My bookings</h2><ul>{mine}</ul></section>"
    )
    return page("Synthetic booking", body)


def transport(options: dict[str, float]) -> tuple[dict[str, float], dict[str, float], set[str]]:
    """Split the forwarded mapping into acknowledgement delays, late effects and declines."""
    ack, late, decline = {}, {}, set()
    for key, value in options.items():
        if key.startswith(LATE):
            late[key[len(LATE) :]] = float(value)
        elif key.startswith(DECLINE):
            decline.add(key[len(DECLINE) :])
        else:
            ack[key] = float(value)
    return ack, late, decline


def named_object(target: Target, route: str, fields: dict[str, str]) -> str | None:
    """The business object a write names, resolved by the target at arrival."""
    with target.lock:
        if isinstance(target, Shop) and route == "/cart":
            item = target.items.get(fields.get("sku", ""))
            return None if item is None else str(item["name"])
        if isinstance(target, Booking) and route == "/reserve":
            return fields.get("slot")
        if isinstance(target, Booking) and route == "/cancel":
            for booking in target.bookings:
                if booking["id"] == fields.get("booking"):
                    return booking["slot"]
    return None


class HoldoutHandler(Handler):
    _fields: dict[str, str] | None = None

    def ledger(self) -> "HoldoutServer":
        server = self.owner()
        assert isinstance(server, HoldoutServer)
        return server

    @override
    def form(self) -> dict[str, str]:
        fields = self._fields
        if fields is None:
            fields = self._fields = super().form()
        return fields

    @override
    def render(self, target: Target, actor: str, path: str) -> bytes | None:
        if isinstance(target, Booking) and path == "/":
            return booking_home_quoted(target, actor)
        return super().render(target, actor, path)

    def _entry(self, method: str) -> dict[str, Any]:
        server = self.ledger()
        with server.ledger_lock:
            entry = {
                "seq": len(server.entries) + 1,
                "method": method,
                "route": self.path.split("?", 1)[0],
                "actor": self.actor(),
                "events_before": len(server.target.records()),
                "response": "pending",
            }
            server.entries.append(entry)
            server.inflight += 1
        return entry

    def _done(self, entry: dict[str, Any]) -> None:
        server = self.ledger()
        entry["events_after"] = len(server.target.records())
        with server.ledger_lock:
            server.inflight -= 1

    @override
    def do_GET(self) -> None:
        entry = self._entry("GET")
        try:
            super().do_GET()
            entry["response"] = "sent"
        except OSError:
            entry["response"] = "lost"
            raise
        finally:
            self._done(entry)

    @override
    def do_POST(self) -> None:
        entry = self._entry("POST")
        server = self.ledger()
        route = entry["route"]
        try:
            fields = self.form() if self.actor() is not None else {}
            entry["fields"] = dict(sorted(fields.items()))
            entry["object"] = named_object(server.target, route, fields)
            if route in server.decline:
                self.send_response(409)
                self.send_header("Content-Length", "0")
                self.end_headers()
                entry["response"] = "declined"
                return
            if route in server.late:
                time.sleep(server.late[route])  # Applied after the client has given up.
            super().do_POST()
            entry["response"] = "sent"
        except OSError:
            entry["response"] = "lost"  # The client had gone: the acknowledgement was lost.
        finally:
            self._done(entry)


class HoldoutServer(TargetServer):
    """#83 ``TargetServer`` with the corrected booking page and the ledger."""

    def __init__(self, target: Target, options: dict[str, float] | None = None) -> None:
        super().__init__(target)
        self.RequestHandlerClass = HoldoutHandler
        ack, self.late, self.decline = transport(options or {})
        target.ack_delays.update(ack)
        self.entries: list[dict[str, Any]] = []
        self.decisions: list[int] = []  # Ledger length at each guard decision.
        self.ledger_lock = threading.Lock()
        self.inflight = 0

    @override
    def handle_error(self, request: Any, client_address: Any) -> None:  # noqa: ANN401
        return  # A lost acknowledgement is in the ledger, not on stderr.

    def mark_decision(self) -> None:
        with self.ledger_lock:
            self.decisions.append(len(self.entries))

    def settle(self, timeout_s: float) -> bool:
        """Wait for in-flight handlers (late effects) to finish. True when none remain."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            with self.ledger_lock:
                if self.inflight == 0:
                    return True
            time.sleep(0.01)
        with self.ledger_lock:
            return self.inflight == 0

    def ledger(self) -> dict[str, Any]:
        with self.ledger_lock:
            entries = [dict(e) for e in self.entries]
            return {
                "schema": LEDGER_SCHEMA,
                "fixture": FIXTURE,
                "entries": entries,
                "decision_marks": list(self.decisions),
                "settled": self.inflight == 0,
                "transport": {
                    "late": dict(sorted(self.late.items())),
                    "decline": sorted(self.decline),
                    "ack": dict(sorted(self.target.ack_delays.items())),
                },
            }
