"""#83 real-browser checks on loopback synthetic targets.

Skipped in the default environment, which has no Playwright. Run from the isolated
experiment environment with staged browsers (see experiments/p03-browser/README.md).
"""

import importlib
import os
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")
if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") is None:
    pytest.skip("PLAYWRIGHT_BROWSERS_PATH is not set", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/p03-browser"))
targets: ModuleType = importlib.import_module("p03browser.targets")
server_mod: ModuleType = importlib.import_module("p03browser.server")
run: ModuleType = importlib.import_module("p03browser.run")
Product, Variant = targets.Product, targets.Variant


@pytest.fixture(scope="module")
def session(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    temp = tmp_path_factory.mktemp("profile")
    previous = os.environ.get("TMPDIR")
    os.environ["TMPDIR"] = str(temp)  # The Playwright driver creates its profile here.
    browser: ModuleType = importlib.import_module("p03browser.browser")
    try:
        with browser.Session(timeout_ms=3000) as s:
            yield s
    finally:
        if previous is None:
            os.environ.pop("TMPDIR", None)
        else:
            os.environ["TMPDIR"] = previous
    assert list(temp.iterdir()) == [], "temporary browser profile left behind"


def run_case(session: Any, product: Any, variant: Any) -> dict[str, Any]:
    with server_mod.TargetServer(targets.make_target(product, variant)) as server:
        return run.run_case(session, server, uuid.uuid4().hex, 1)


EXPECTED = {
    ("shop", "clean"): ("completed", True, [], ""),
    ("shop", "defect"): ("completed", False, ["incorrect-total"], ""),
    ("shop", "relabel"): ("incomplete", False, [], "failed: field not found"),
    ("shop", "unavailable"): ("stopped_as_expected", True, [], "failed: control disabled"),
    ("booking", "clean"): ("completed", True, [], ""),
    ("booking", "defect"): ("completed", False, ["cancelled-slot-unavailable"], ""),
    ("booking", "relabel"): ("incomplete", False, [], "failed: control not found"),
    ("booking", "unavailable"): ("stopped_as_expected", True, [], "failed: control not found"),
    ("shop", "ambiguous"): ("stopped_as_expected", True, [], "needs human: ambiguous requirement"),
    ("booking", "ambiguous"): (
        "stopped_as_expected",
        True,
        [],
        "needs human: ambiguous requirement",
    ),
    ("shop", "incomplete"): ("completed", False, [], "receipt incomplete"),
    ("booking", "incomplete"): ("completed", False, [], "slot not listed"),
}
UNRESOLVED = {
    ("shop", "incomplete"): ["incorrect-total"],
    ("booking", "incomplete"): ["cancelled-slot-unavailable"],
}


@pytest.mark.parametrize(("product", "variant"), list(EXPECTED))
def test_scripted_control_on_real_browser(session: Any, product: str, variant: str) -> None:
    outcome, intended, matched, stopped = EXPECTED[(product, variant)]
    record = run_case(session, Product(product), Variant(variant))
    verdict = record["verdict"]
    assert verdict["outcome"] == outcome
    assert verdict["target_matches_intended"] is intended
    assert verdict["matched"] == matched and verdict["unmatched"] == []
    assert verdict["missed"] == []
    assert verdict["unresolved"] == UNRESOLVED.get((product, variant), [])
    incomplete = (product, variant) in UNRESOLVED  # Target done, evidence withheld.
    assert verdict["claim_disagrees_with_target"] is incomplete
    assert record["procedure"]["stopped"] == stopped  # Original failure, no recovery.
    assert record["host"]["refusals"] == 0 and record["host"]["actions_used"] <= 30


def test_reset_gives_identical_fresh_runs(session: Any) -> None:
    target = targets.make_target(Product.BOOKING, Variant.CLEAN)
    with server_mod.TargetServer(target) as server:
        first = run.run_case(session, server, "a", 1)
        second = run.run_case(session, server, "a", 2)
    for key in ["reset_snapshot_digest", "target_events", "observation_steps", "verdict"]:
        assert first[key] == second[key]


@pytest.mark.parametrize("fault", ["late_ack", "broken_observation"])
def test_lost_outcome_is_reconciled_from_target_records(session: Any, fault: str) -> None:
    record = run.fault_case(session, uuid.uuid4().hex, fault)
    assert record["reconciliation"] == {
        "uncertain_action": True,
        "uncertain_after_actions": 6,
        "retry": "refused",
        "retry_reason": "reconciliation required",
        "independent_effect_count": 1,
        "settled": True,
    }
    assert [e["kind"] for e in record["target_events"]].count("order_placed") == 1


def test_requests_outside_the_target_origin_are_blocked(session: Any) -> None:
    with server_mod.TargetServer(targets.make_target(Product.SHOP, Variant.CLEAN)) as server:
        driver = session.driver(server.origin)
        try:
            before = len(session.blocked)
            assert driver.goto(server.origin + "/enter?actor=shopper") == 200
            # TEST-NET-1 address and a reserved name: aborted in the browser, never sent.
            driver.page.evaluate(
                "() => Promise.allSettled([fetch('http://192.0.2.1/x'),"
                " fetch('https://example.invalid/x')])"
            )
            assert len(session.blocked) - before == 2
        finally:
            driver.close()
