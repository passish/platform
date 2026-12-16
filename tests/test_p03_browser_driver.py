"""#83 Playwright adapter error classification against a fake page; no browser needed.

Needs the Playwright package for its exception types, so it is skipped in the default
environment and runs in experiments/p03-browser's isolated environment.
"""

import importlib
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")
api: ModuleType = importlib.import_module("playwright.sync_api")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/p03-browser"))
browser: ModuleType = importlib.import_module("p03browser.browser")
host_mod: ModuleType = importlib.import_module("p03browser.host")


class Nav:
    def __init__(self, value: Any) -> None:
        self.value = value


class Response:
    status = 200


class Locator:
    def __init__(self, page: "Page") -> None:
        self.page = page

    def count(self) -> int:
        if self.page.count_error is not None:
            raise self.page.count_error
        return self.page.count

    def is_enabled(self) -> bool:
        return self.page.enabled

    def click(self, timeout: float) -> None:
        self.page.clicks += 1
        if self.page.click_error is not None:
            raise self.page.click_error


class Page:
    def __init__(self, **kw: Any) -> None:
        self.count, self.enabled, self.clicks = 1, True, 0
        self.count_error: Exception | None = None
        self.click_error: Exception | None = None
        self.nav_value: Any = Response()
        self.goto_error: Exception | None = None
        for key, value in kw.items():
            setattr(self, key, value)

    def get_by_role(self, role: str, name: str, exact: bool) -> Locator:
        return Locator(self)

    @contextmanager
    def expect_navigation(self, wait_until: str, timeout: float) -> Generator[Nav]:
        yield Nav(self.nav_value)

    def goto(self, url: str, wait_until: str, timeout: float) -> Any:
        if self.goto_error is not None:
            raise self.goto_error
        return Response()


def click(page: Page) -> None:
    driver = browser.PlaywrightDriver(None, page, 1000)
    driver.click(host_mod.Role.BUTTON, "Checkout")


def test_missing_response_after_dispatch_is_ambiguous() -> None:
    page = Page(nav_value=None)
    with pytest.raises(host_mod.AckLost) as caught:
        click(page)
    assert caught.value.reason == "missing response" and page.clicks == 1


def test_non_timeout_browser_error_after_dispatch_is_ambiguous() -> None:
    page = Page(click_error=api.Error("Target page, context or browser has been closed"))
    with pytest.raises(host_mod.AckLost) as caught:
        click(page)
    assert caught.value.reason == "browser error after dispatch"
    assert caught.value.error == "Error"


def test_timeout_after_dispatch_is_ambiguous() -> None:
    with pytest.raises(host_mod.AckLost) as caught:
        click(Page(click_error=api.TimeoutError("Timeout 1000ms exceeded")))
    assert caught.value.reason == "acknowledgement timed out"


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"count": 0}, "control not found"),
        ({"count": 2}, "control ambiguous"),
        ({"enabled": False}, "control disabled"),
        ({"count_error": api.Error("Execution context was destroyed")}, "locator check failed"),
    ],
)
def test_known_pre_dispatch_failures_never_click(kw: dict[str, Any], reason: str) -> None:
    page = Page(**kw)
    with pytest.raises(host_mod.DriverError) as caught:
        click(page)
    assert caught.value.reason == reason and page.clicks == 0


def test_navigation_failures_are_known_non_mutating_failures() -> None:
    for error, reason in [
        (api.TimeoutError("Timeout"), "navigation timed out"),
        (api.Error("net::ERR_NAME_NOT_RESOLVED"), "navigation failed"),
    ]:
        driver = browser.PlaywrightDriver(None, Page(goto_error=error), 1000)
        with pytest.raises(host_mod.DriverError) as caught:
            driver.goto("http://127.0.0.1:1/")
        assert caught.value.reason == reason
        assert "ERR_" not in caught.value.detail  # Only the class name is kept.


def test_host_turns_adapter_ambiguity_into_a_mutation_halt() -> None:
    envelope = importlib.import_module("p03browser.envelope")
    driver = browser.PlaywrightDriver(None, Page(nav_value=None), 1000)
    host = host_mod.Host(
        host_mod.Policy(origin="http://127.0.0.1:1", actors=frozenset({"shopper"})),
        {"shopper": driver},
        envelope.Stream("run", "case", "shop", 1),
    )
    outcome = host.execute(host_mod.Click("shopper", host_mod.Role.BUTTON, "Checkout"))
    assert outcome.status is host_mod.Status.UNCERTAIN and host.reconcile
    retry = host.execute(host_mod.Click("shopper", host_mod.Role.BUTTON, "Checkout"))
    assert retry.reason == "reconciliation required"
