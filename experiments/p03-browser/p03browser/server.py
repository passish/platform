"""Loopback HTTP adapter for one synthetic target. Standard library only.

Each server binds 127.0.0.1 on an ephemeral port and serves exactly one product. It has
no reset, record or answer endpoint: the harness resets and reads the target in process,
so nothing a browser can reach exposes target records or expectations.
"""

import html
import threading
import time
from collections.abc import Callable
from enum import StrEnum
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Any, override
from urllib.parse import parse_qs, urlsplit

from .targets import Booking, Shop, Target, TargetError, Variant

ACTORS = frozenset({"shopper", "customer", "staff"})


class Destination(StrEnum):
    """Every redirect target. Response headers carry only these server-owned values."""

    HOME = "/"
    STAFF = "/staff"
    RECEIPT = "/receipt"  # The signed-in actor's latest order.


# Complete Set-Cookie values, one literal per actor; request data never enters a header.
SESSION_COOKIES = {
    "shopper": "actor=shopper; Path=/; HttpOnly; SameSite=Strict",
    "customer": "actor=customer; Path=/; HttpOnly; SameSite=Strict",
    "staff": "actor=staff; Path=/; HttpOnly; SameSite=Strict",
}


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def money(minor: int) -> str:
    return f"{minor // 100}.{minor % 100:02d}"


def page(title: str, body: str) -> bytes:
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        f"<title>{esc(title)}</title></head><body><main>{body}</main></body></html>"
    ).encode()


class Labels:
    """Visible wording. The relabel variant changes words and section order."""

    def __init__(self, variant: Variant) -> None:
        relabel = variant is Variant.RELABEL
        self.add = "Put {name} in basket" if relabel else "Add {name} to cart"
        self.quantity = "How many {name}" if relabel else "Quantity for {name}"
        self.cart = "Your basket" if relabel else "Cart"
        self.checkout = "Pay now" if relabel else "Checkout"
        self.total = "Amount due" if relabel else "Order total"
        self.book = "Reserve {slot}" if relabel else "Book {slot}"
        self.cancel = "Withdraw {booking}" if relabel else "Cancel booking {booking}"
        self.cart_first = relabel


def shop_home(shop: Shop, actor: str) -> bytes:
    labels = Labels(shop.variant)
    rows = []
    for sku, item in shop.items.items():
        field = f"qty-{sku}"
        rows.append(
            f"<tr><td>{esc(item['name'])}</td><td>{money(item['price_minor'])}</td>"
            f"<td>{shop.stock[sku]}</td><td><form method=post action=/cart>"
            f"<input type=hidden name=sku value={esc(sku)}>"
            f"<label for={field}>{esc(labels.quantity.format(name=item['name']))}</label>"
            f"<input id={field} name=quantity type=number min=1 value=1>"
            f"<button>{esc(labels.add.format(name=item['name']))}</button></form></td></tr>"
        )
    catalog = (
        "<section><h2>Catalog</h2><table><caption>Items</caption><tr><th>Item</th>"
        f"<th>Price</th><th>Stock</th><th>Action</th></tr>{''.join(rows)}</table></section>"
    )
    lines = "".join(
        f"<tr><td>{esc(shop.items[sku]['name'])}</td><td>{q}</td><td>{money(t)}</td></tr>"
        for sku, q, t in shop.cart_lines(actor)
    )
    disabled = "" if shop.checkout_available else " disabled aria-describedby=closed"
    note = "" if shop.checkout_available else "<p id=closed>Checkout is unavailable.</p>"
    cart = (
        f"<section><h2>{esc(labels.cart)}</h2><table><caption>{esc(labels.cart)}</caption>"
        f"<tr><th>Item</th><th>Quantity</th><th>Line total</th></tr>{lines}</table>{note}"
        f"<form method=post action=/checkout><button{disabled}>{esc(labels.checkout)}</button>"
        "</form></section>"
    )
    sections = cart + catalog if labels.cart_first else catalog + cart
    return page(
        "Synthetic shop", f"<h1>Synthetic shop</h1><p>Signed in as {esc(actor)}</p>{sections}"
    )


def shop_receipt(shop: Shop, order: dict[str, Any]) -> bytes:
    labels = Labels(shop.variant)
    rows = "".join(
        f"<tr><td>{esc(shop.items[sku]['name'])}</td><td>{q}</td><td>{money(t)}</td></tr>"
        for sku, q, t in order["lines"]
    )
    total = (
        "<p>The total is still being calculated.</p>"  # Incomplete: the evidence is withheld.
        if shop.variant is Variant.INCOMPLETE
        else f"<tr><th>{esc(labels.total)}</th><td></td><td>{money(order['total'])}</td></tr>"
    )
    table_end = "</table>" + total if total.startswith("<p>") else total + "</table>"
    body = (
        f"<h1>Receipt {esc(order['id'])}</h1><table><caption>Receipt</caption><tr><th>Item</th>"
        f"<th>Quantity</th><th>Line total</th></tr>{rows}{table_end}"
        "<p><a href=/>Back to shop</a></p>"
    )
    return page("Receipt", body)


def booking_home(booking: Booking, actor: str) -> bytes:
    labels = Labels(booking.variant)
    rows = []
    cancelled = {b["slot"] for b in booking.bookings if b["status"] == "cancelled"}
    for slot in booking.slots:
        if booking.variant is Variant.INCOMPLETE and slot in cancelled:
            continue  # Incomplete: a slot with a cancellation is not displayed.
        free = slot not in booking.unavailable
        action = (
            f"<form method=post action=/reserve><input type=hidden name=slot value={esc(slot)}>"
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


def booking_staff(booking: Booking) -> bytes:
    labels = Labels(booking.variant)
    rows = []
    for b in booking.bookings:
        action = ""
        if b["status"] == "active" and booking.cancellation_available:
            action = (
                f"<form method=post action=/cancel><input type=hidden name=booking "
                f"value={esc(b['id'])}><button>{esc(labels.cancel.format(booking=b['id']))}"
                "</button></form>"
            )
        rows.append(
            f"<tr><td>{esc(b['id'])}</td><td>{esc(b['slot'])}</td><td>{esc(b['actor'])}</td>"
            f"<td>{esc(b['status'])}</td><td>{action}</td></tr>"
        )
    note = "" if booking.cancellation_available else "<p>Cancellation is unavailable.</p>"
    body = (
        "<h1>Staff bookings</h1><table><caption>Bookings</caption><tr><th>Booking</th>"
        "<th>Slot</th><th>Customer</th><th>Status</th><th>Action</th></tr>"
        f"{''.join(rows)}</table>{note}"
    )
    return page("Staff bookings", body)


class Handler(BaseHTTPRequestHandler):
    def owner(self) -> "TargetServer":
        assert isinstance(self.server, TargetServer)
        return self.server

    @override
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002, ANN401
        return  # Keep request lines out of evidence and output.

    def actor(self) -> str | None:
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        value = str(cookie["actor"].value) if "actor" in cookie else ""
        return value if value in ACTORS else None

    def send(
        self, status: HTTPStatus, body: bytes = b"", headers: dict[str, str] | None = None
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, destination: Destination, session: str | None = None) -> None:
        headers = {"Location": destination.value}
        if session is not None:
            headers["Set-Cookie"] = session
        self.send(HTTPStatus.SEE_OTHER, b"", headers)

    def form(self) -> dict[str, str]:
        length = min(int(self.headers.get("Content-Length", "0") or 0), 4096)
        data = parse_qs(self.rfile.read(length).decode(), keep_blank_values=True)
        return {key: values[0] for key, values in data.items()}

    def do_GET(self) -> None:  # noqa: N802
        url = urlsplit(self.path)
        if url.path == "/enter":
            session = SESSION_COOKIES.get(parse_qs(url.query).get("actor", [""])[0])
            if session is None:
                self.send(HTTPStatus.BAD_REQUEST, page("Error", "<h1>Unknown actor</h1>"))
                return
            self.redirect(Destination.HOME, session)
            return
        actor = self.actor()
        if actor is None:
            self.send(HTTPStatus.UNAUTHORIZED, page("Sign in", "<h1>Not signed in</h1>"))
            return
        target = self.owner().target
        with target.lock:
            body = self.render(target, actor, url.path)
        if body is None:
            self.send(HTTPStatus.NOT_FOUND, page("Not found", "<h1>Not found</h1>"))
        else:
            self.send(HTTPStatus.OK, body)

    def render(self, target: Target, actor: str, path: str) -> bytes | None:
        if isinstance(target, Shop):
            if path == "/":
                return shop_home(target, actor)
            if path == Destination.RECEIPT:
                try:
                    return shop_receipt(target, target.latest_order(actor))
                except TargetError:
                    return None
        if isinstance(target, Booking):
            if path == "/":
                return booking_home(target, actor)
            if path == "/staff" and actor == "staff":
                return booking_staff(target)
        return None

    def do_POST(self) -> None:  # noqa: N802
        actor = self.actor()
        if actor is None:
            self.send(HTTPStatus.UNAUTHORIZED, page("Sign in", "<h1>Not signed in</h1>"))
            return
        target = self.owner().target
        fields = self.form()
        path = urlsplit(self.path).path
        action = self.owner().routes(target).get(path)
        if action is None:
            self.send(HTTPStatus.NOT_FOUND, page("Not found", "<h1>Not found</h1>"))
            return
        try:
            destination = action(actor, fields)
        except (TargetError, ValueError, KeyError) as error:
            self.send(
                HTTPStatus.CONFLICT, page("Rejected", f"<h1>Rejected</h1><p>{esc(error)}</p>")
            )
            return
        delay = target.ack_delays.get(path, 0.0)
        if delay:
            time.sleep(delay)  # Committed, but the acknowledgement is late.
        self.redirect(destination)


Route = Callable[[str, dict[str, str]], Destination]


class TargetServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, target: Target) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.target = target
        self.thread = threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True)

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def routes(self, target: Target) -> dict[str, Route]:
        if isinstance(target, Shop):
            shop = target

            def add(actor: str, f: dict[str, str]) -> Destination:
                shop.add(actor, f["sku"], int(f["quantity"]))
                return Destination.HOME

            def checkout(actor: str, f: dict[str, str]) -> Destination:
                shop.checkout(actor)
                return Destination.RECEIPT

            return {"/cart": add, "/checkout": checkout}
        assert isinstance(target, Booking)
        booking = target

        def reserve(actor: str, f: dict[str, str]) -> Destination:
            booking.reserve(actor, f["slot"])
            return Destination.HOME

        def cancel(actor: str, f: dict[str, str]) -> Destination:
            booking.cancel(actor, f["booking"])
            return Destination.STAFF

        return {"/reserve": reserve, "/cancel": cancel}

    def start(self) -> "TargetServer":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.shutdown()
        self.server_close()
        self.thread.join(timeout=5)

    @override
    def __enter__(self) -> "TargetServer":
        return self.start()

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.stop()
