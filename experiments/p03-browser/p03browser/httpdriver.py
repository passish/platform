"""Offline driver: plain HTTP and an HTML parser, standard library only.

It implements the same `Driver` port as the Playwright adapter so every control runs
without a browser. It is a reproducibility aid for the offline tests, not a browser: it
runs no JavaScript, computes no layout and only understands the elements the synthetic
targets render (forms, buttons, labels, inputs, links, headings and tables).
"""

import http.client
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import override
from urllib.parse import urlencode, urlsplit

from .host import AckLost, Control, DriverError, Observation, Role


@dataclass
class Form:
    action: str
    fields: dict[str, str] = field(default_factory=dict)


@dataclass
class Button:
    name: str
    form: int | None
    enabled: bool


class Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.headings: list[str] = []
        self.forms: list[Form] = []
        self.buttons: list[Button] = []
        self.links: list[str] = []
        self.inputs: dict[str, tuple[int | None, str]] = {}  # id -> (form, name)
        self.labels: dict[str, str] = {}  # label text -> input id
        self.tables: list[list[list[str]]] = []
        self.text: list[str] = []
        self._form: int | None = None
        self._capture: list[str] | None = None
        self._cell: list[str] | None = None
        self._kind = ""
        self._attrs: dict[str, str] = {}
        self._main = False

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "main":
            self._main = True
        elif tag == "form":
            self.forms.append(Form(a.get("action", "")))
            self._form = len(self.forms) - 1
        elif tag == "input":
            if self._form is not None and "name" in a:
                self.forms[self._form].fields[a["name"]] = a.get("value", "")
            if "id" in a:
                self.inputs[a["id"]] = (self._form, a.get("name", ""))
        elif tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.tables[-1].append([])
        if tag in {"td", "th"}:
            self._cell = []
        if tag in {"title", "h1", "h2", "h3", "button", "a", "label"}:
            self._capture, self._kind, self._attrs = [], tag, a

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._form = None
        elif tag == "main":
            self._main = False
        elif tag in {"td", "th"} and self._cell is not None:
            if self.tables and self.tables[-1]:
                self.tables[-1][-1].append(" ".join("".join(self._cell).split()))
            self._cell = None
        if self._capture is None or tag != self._kind:
            return
        text = " ".join("".join(self._capture).split())
        if tag == "title":
            self.title = text
        elif tag in {"h1", "h2", "h3"}:
            self.headings.append(text)
        elif tag == "button":
            self.buttons.append(Button(text, self._form, "disabled" not in self._attrs))
        elif tag == "a":
            self.links.append(text)
        elif tag == "label":
            self.labels[text] = self._attrs.get("for", "")
        self._capture = None

    @override
    def handle_data(self, data: str) -> None:
        if self._capture is not None:
            self._capture.append(data)
        if self._cell is not None:
            self._cell.append(data)
        if self._main:
            self.text.append(data)


class HttpDriver:
    def __init__(self, origin: str, timeout_s: float = 5.0) -> None:
        parts = urlsplit(origin)
        self.host, self.port = parts.hostname or "", parts.port or 80
        self.timeout_s = timeout_s
        self.cookie = ""
        self.path = "/"
        self.status: int | None = None
        self.page = Page()

    def request(self, method: str, path: str, body: str = "") -> tuple[int, str, str]:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout_s)
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            text = response.read().decode()
            cookie = response.getheader("Set-Cookie")
            if cookie is not None:
                self.cookie = cookie.split(";", 1)[0]
            return response.status, response.getheader("Location") or "", text
        finally:
            conn.close()

    def load(self, method: str, path: str, body: str = "") -> int:
        status, location, text = self.request(method, path, body)
        for _ in range(5):
            if status not in {301, 302, 303} or not location.startswith("/"):
                break
            path = location
            status, location, text = self.request("GET", path)
        self.path, self.status = urlsplit(path).path, status
        self.page = Page()
        self.page.feed(text)
        return status

    def goto(self, url: str) -> int | None:
        parts = urlsplit(url)
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        try:
            return self.load("GET", path)
        except TimeoutError as error:
            raise DriverError("navigation timed out", type(error).__name__) from error
        except OSError as error:
            raise DriverError("navigation failed", type(error).__name__) from error

    def click(self, role: Role, name: str) -> None:
        if role is Role.LINK:
            raise DriverError("control not found", name)  # Targets submit forms only.
        found = [b for b in self.page.buttons if b.name == name]
        if not found:
            raise DriverError("control not found", name)
        if len(found) > 1:
            raise DriverError("control ambiguous", name)
        button = found[0]
        if not button.enabled or button.form is None:
            raise DriverError("control disabled", name)
        form = self.page.forms[button.form]
        try:  # Dispatched: any failure from here leaves the effect unknown.
            self.load("POST", form.action, urlencode(form.fields))
        except TimeoutError as error:
            raise AckLost("acknowledgement timed out", type(error).__name__) from error
        except OSError as error:
            raise AckLost("browser error after dispatch", type(error).__name__) from error

    def fill(self, label: str, value: str) -> None:
        if label not in self.page.labels:
            raise DriverError("field not found", label)
        form, name = self.page.inputs.get(self.page.labels[label], (None, ""))
        if form is None or not name:
            raise DriverError("field not found", label)
        self.page.forms[form].fields[name] = value

    def observe(self) -> Observation:
        page = self.page
        controls = [Control("link", n, True) for n in page.links]
        controls += [Control("button", b.name, b.enabled) for b in page.buttons]
        controls += [Control("textbox", text, True) for text in page.labels]
        return Observation(
            path=self.path,
            status=self.status,
            title=page.title,
            headings=tuple(page.headings),
            controls=tuple(controls),
            tables=tuple(tuple(tuple(row) for row in t if row) for t in page.tables),
            text=" ".join("".join(page.text).split())[:2000],
        )

    def close(self) -> None:
        return None


class HttpSession:
    """Same shape as `browser.Session`, for offline runs."""

    version = "none (offline HTTP driver)"

    def __init__(self, timeout_ms: int = 5000) -> None:
        self.timeout_ms = timeout_ms
        self.blocked: list[str] = []  # Never populated: no browser, no subresources.

    def driver(self, origin: str) -> HttpDriver:
        return HttpDriver(origin, self.timeout_ms / 1000)

    def __enter__(self) -> "HttpSession":
        return self

    def __exit__(self, *exc: object) -> None:
        return None
