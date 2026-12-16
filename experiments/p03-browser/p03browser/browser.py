"""Playwright adapter for the action host. The only module that imports Playwright.

One headless Chromium per run; one fresh browser context per actor and case. Playwright
creates the launch profile in a temporary directory, which the harness points at a
run-owned directory and checks afterwards. Every request outside the target origin is
aborted, service workers are blocked and host resolution maps every name except the
loopback address to not-found.
"""

from types import TracebackType
from urllib.parse import urlsplit

from playwright.sync_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    Response,
    Route,
    sync_playwright,
)
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .host import AckLost, Control, DriverError, Observation, Role

LAUNCH_ARGS = ["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"]

READ_PAGE = """() => {
  const name = (e) => {
    if (e.tagName === 'INPUT' || e.tagName === 'SELECT' || e.tagName === 'TEXTAREA') {
      return e.labels && e.labels.length ? e.labels[0].innerText.trim() : '';
    }
    return (e.getAttribute('aria-label') || e.innerText || '').trim();
  };
  const role = (e) => e.tagName === 'A' ? 'link' : e.tagName === 'BUTTON' ? 'button' : 'textbox';
  const selector = 'a[href],button,input:not([type=hidden]),select,textarea';
  const controls = Array.from(document.querySelectorAll(selector))
    .map((e) => [role(e), name(e), !e.disabled]);
  const tables = Array.from(document.querySelectorAll('table')).map((t) =>
    Array.from(t.rows).map((r) => Array.from(r.cells).map((c) => c.innerText.trim())));
  const headings = Array.from(document.querySelectorAll('h1,h2,h3')).map((h) => h.innerText.trim());
  const main = document.querySelector('main');
  return {controls, tables, headings, text: main ? main.innerText.slice(0, 2000) : ''};
}"""


class PlaywrightDriver:
    def __init__(self, context: BrowserContext, page: Page, timeout_ms: int) -> None:
        self.context, self.page, self.timeout_ms = context, page, timeout_ms
        self.status: int | None = None

    def goto(self, url: str) -> int | None:
        # GET navigation is non-mutating on these targets, so its failures are known ones.
        try:
            response = self.page.goto(url, wait_until="load", timeout=self.timeout_ms)
        except PlaywrightTimeout as error:
            raise DriverError("navigation timed out", type(error).__name__) from error
        except PlaywrightError as error:
            raise DriverError("navigation failed", type(error).__name__) from error
        self.status = response.status if response is not None else None
        return self.status

    def click(self, role: Role, name: str) -> None:
        try:  # Pre-dispatch: nothing has been sent to the page yet.
            locator = self.page.get_by_role(role.value, name=name, exact=True)
            count = locator.count()
            enabled = count == 1 and locator.is_enabled()
        except PlaywrightError as error:
            raise DriverError("locator check failed", type(error).__name__) from error
        if count == 0:
            raise DriverError("control not found", name)
        if count > 1:
            raise DriverError("control ambiguous", name)
        if not enabled:
            raise DriverError("control disabled", name)  # Never forced.
        # From here the click may have been dispatched; every failure leaves the effect
        # unknown. This includes actionability timeouts inside click(), which cannot be
        # told apart from a lost acknowledgement.
        try:
            with self.page.expect_navigation(wait_until="load", timeout=self.timeout_ms) as nav:
                locator.click(timeout=self.timeout_ms)
            # Typed as Response, but a navigation can complete without one.
            response: Response | None = nav.value
        except PlaywrightTimeout as error:
            raise AckLost("acknowledgement timed out", type(error).__name__) from error
        except PlaywrightError as error:
            raise AckLost("browser error after dispatch", type(error).__name__) from error
        if response is None:
            raise AckLost("missing response")
        self.status = response.status

    def fill(self, label: str, value: str) -> None:
        locator = self.page.get_by_label(label, exact=True)
        count = locator.count()
        if count != 1:
            raise DriverError("field not found" if count == 0 else "field ambiguous", label)
        if not locator.is_enabled():
            raise DriverError("field disabled", label)
        try:  # Filling changes only the page, not business state.
            locator.fill(value, timeout=self.timeout_ms)
        except PlaywrightError as error:
            raise DriverError("fill failed", type(error).__name__) from error

    def close(self) -> None:
        self.context.close()

    def observe(self) -> Observation:
        data = self.page.evaluate(READ_PAGE)
        return Observation(
            path=urlsplit(self.page.url).path,
            status=self.status,
            title=self.page.title(),
            headings=tuple(data["headings"]),
            controls=tuple(Control(r, n, bool(e)) for r, n, e in data["controls"]),
            tables=tuple(tuple(tuple(cell for cell in row) for row in t) for t in data["tables"]),
            text=data["text"],
        )


class Session:
    """A headless Chromium process shared across cases of one run."""

    def __init__(self, timeout_ms: int = 5000) -> None:
        self.timeout_ms = timeout_ms
        self.blocked: list[str] = []
        self._pw: Playwright | None = None
        self._browser: Browser | None = None

    def __enter__(self) -> "Session":
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True, args=LAUNCH_ARGS)
        return self

    @property
    def version(self) -> str:
        assert self._browser is not None
        return self._browser.version

    def driver(self, origin: str) -> PlaywrightDriver:
        assert self._browser is not None
        context = self._browser.new_context(service_workers="block")

        def guard(route: Route) -> None:
            url = route.request.url
            if url == origin or url.startswith(origin + "/"):
                route.continue_()
            else:
                self.blocked.append(urlsplit(url).scheme)
                route.abort("blockedbyclient")

        context.route("**/*", guard)
        page = context.new_page()
        page.set_default_timeout(self.timeout_ms)
        return PlaywrightDriver(context, page, self.timeout_ms)

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if self._browser is not None:
            self._browser.close()
        if self._pw is not None:
            self._pw.stop()
