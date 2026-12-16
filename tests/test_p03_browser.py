"""Offline #83 checks: targets, loopback server, action host, envelope and evaluator.

Standard library only, so they run in the default environment without Playwright.
The real browser run is in test_p03_browser_live.py.
"""

import ast
import copy
import http.client
import importlib
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, override

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/p03-browser"
sys.path.insert(0, str(EXPERIMENT))

targets: ModuleType = importlib.import_module("p03browser.targets")
server_mod: ModuleType = importlib.import_module("p03browser.server")
host_mod: ModuleType = importlib.import_module("p03browser.host")
envelope: ModuleType = importlib.import_module("p03browser.envelope")
p03eval: ModuleType = importlib.import_module("p03eval")

Product, Variant = targets.Product, targets.Variant


def shop(variant: str = "clean") -> Any:
    return targets.make_target(Product.SHOP, Variant(variant))


def booking(variant: str = "clean") -> Any:
    return targets.make_target(Product.BOOKING, Variant(variant))


# Targets ---------------------------------------------------------------------------


def test_shop_checkout_records_effects_and_reset_restores_seed() -> None:
    t = shop()
    seed = t.snapshot()
    t.add("shopper", "kettle", 2)
    t.add("shopper", "filter", 1)
    assert t.checkout("shopper") == "ord-1"
    assert t.snapshot()["orders"][0]["total"] == 4950
    assert t.snapshot()["stock"] == {"filter": 9, "kettle": 2}
    assert [r["kind"] for r in t.records()] == ["cart_added", "cart_added", "order_placed"]
    t.reset()
    assert t.snapshot() == seed and t.records() == []
    t.add("shopper", "kettle", 1)
    assert t.checkout("shopper") == "ord-1"  # Counters restart after reset.


def test_shop_defect_overcharges_and_rules_reject_without_effects() -> None:
    t = shop("defect")
    t.add("shopper", "kettle", 2)
    t.add("shopper", "filter", 1)
    t.checkout("shopper")
    assert t.snapshot()["orders"][0]["total"] == 5050
    fresh = shop()
    for sku, quantity in [("kettle", 5), ("kettle", 0), ("unknown", 1)]:
        with pytest.raises(targets.TargetError):
            fresh.add("shopper", sku, quantity)
    with pytest.raises(targets.TargetError, match="empty cart"):
        fresh.checkout("shopper")
    closed = shop("unavailable")
    closed.add("shopper", "kettle", 1)
    with pytest.raises(targets.TargetError, match="unavailable"):
        closed.checkout("shopper")
    assert closed.snapshot()["orders"] == [] and closed.snapshot()["stock"]["kettle"] == 4
    assert [r["kind"] for r in fresh.records()] == []


def test_booking_two_actors_and_seeded_cancellation_defect() -> None:
    t = booking()
    bk = t.reserve("customer", "slot-b")
    with pytest.raises(targets.TargetError, match="unavailable"):
        t.reserve("customer", "slot-b")
    with pytest.raises(targets.TargetError, match="only staff"):
        t.cancel("customer", bk)
    t.cancel("staff", bk)
    with pytest.raises(targets.TargetError, match="not active"):
        t.cancel("staff", bk)
    assert t.snapshot()["unavailable_slots"] == []
    defect = booking("defect")
    defect.cancel("staff", defect.reserve("customer", "slot-b"))
    assert defect.snapshot()["unavailable_slots"] == ["slot-b"]
    closed = booking("unavailable")
    with pytest.raises(targets.TargetError, match="unavailable"):
        closed.cancel("staff", closed.reserve("customer", "slot-b"))


# Loopback server ---------------------------------------------------------------------


def request(
    origin: str, method: str, path: str, actor: str | None = None, body: str = ""
) -> tuple[int, str]:
    host, port = origin.removeprefix("http://").split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=5)
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if actor is not None:
        headers["Cookie"] = f"actor={actor}"
    conn.request(method, path, body=body, headers=headers)
    response = conn.getresponse()
    text = response.read().decode()
    conn.close()
    return response.status, text


def test_server_binds_loopback_and_exposes_no_records_or_controls() -> None:
    t = shop()
    with server_mod.TargetServer(t) as server:
        assert server.origin.startswith("http://127.0.0.1:")
        assert request(server.origin, "GET", "/")[0] == 401
        assert request(server.origin, "GET", "/enter?actor=root")[0] == 400
        for path in ["/records", "/reset", "/answers", "/__reset", "/snapshot"]:
            assert request(server.origin, "GET", path, "shopper")[0] == 404
            assert request(server.origin, "POST", path, "shopper")[0] == 404
        status, _ = request(server.origin, "POST", "/cart", "shopper", "sku=kettle&quantity=9")
        assert status == 409 and t.records() == []
        status, _ = request(server.origin, "POST", "/cart", "shopper", "sku=kettle&quantity=1")
        assert status == 303
        _, page = request(server.origin, "GET", "/", "shopper")
        assert "order_placed" not in page and "cart_added" not in page
        assert "answers" not in page and "incorrect-total" not in page


def test_server_variants_change_labels_layout_and_availability() -> None:
    with server_mod.TargetServer(shop("relabel")) as server:
        _, page = request(server.origin, "GET", "/", "shopper")
        assert "Put Synthetic kettle in basket" in page and "Add Synthetic kettle" not in page
        assert page.index("Your basket") < page.index("Catalog")
    with server_mod.TargetServer(shop("unavailable")) as server:
        _, page = request(server.origin, "GET", "/", "shopper")
        assert "<button disabled" in page and "Checkout is unavailable." in page
    b = booking("unavailable")
    b.reserve("customer", "slot-b")
    with server_mod.TargetServer(b) as server:
        assert request(server.origin, "GET", "/staff", "customer")[0] == 404
        _, page = request(server.origin, "GET", "/staff", "staff")
        assert "Cancel booking" not in page and "Cancellation is unavailable." in page
        status, _ = request(server.origin, "POST", "/cancel", "staff", "booking=bk-1")
        assert status == 409


def test_server_escapes_values() -> None:
    assert server_mod.esc('<b a="1">') == "&lt;b a=&quot;1&quot;&gt;"


# Action host -------------------------------------------------------------------------


class FakeDriver:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.error = error
        self.closed = False

    def goto(self, url: str) -> int:
        self.calls.append(("goto", url))
        return 200

    def click(self, role: object, name: str) -> None:
        self.calls.append(("click", name))
        if self.error is not None:
            raise self.error

    def fill(self, label: str, value: str) -> None:
        self.calls.append(("fill", label, value))

    def observe(self) -> Any:
        return host_mod.Observation("/", 200, "t", (), (), (), "")

    def close(self) -> None:
        self.closed = True


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make_host(driver: FakeDriver | None = None, **policy: object) -> tuple[Any, FakeDriver, Any]:
    driver = driver or FakeDriver()
    clock = Clock()
    stream = envelope.Stream("run", "shop-clean", "shop", 1)
    options = {"origin": "http://127.0.0.1:1", "actors": frozenset({"shopper"}), **policy}
    host = host_mod.Host(host_mod.Policy(**options), {"shopper": driver}, stream, clock=clock)
    return host, driver, clock


@pytest.mark.parametrize(
    "path",
    ["//evil.invalid/", "http://evil.invalid/", "evil", "/../x", "/a\\b", "/a b", "/x?u=https://e"],
)
def test_host_refuses_paths_outside_scope(path: str) -> None:
    host, driver, _ = make_host()
    outcome = host.execute(host_mod.Goto("shopper", path))
    assert outcome.status is host_mod.Status.REFUSED and driver.calls == []
    assert host.stream.items[-1].kind is envelope.Kind.REFUSAL


def test_host_refuses_unknown_actor_and_unpermitted_kind() -> None:
    host, driver, _ = make_host(permitted=frozenset({host_mod.ActionKind.GOTO}))
    assert host.execute(host_mod.Goto("staff", "/")).reason == "actor not permitted"
    assert host.execute(host_mod.Fill("shopper", "x", "1")).reason == "action not permitted"
    assert host.execute(host_mod.Goto("shopper", "/")).status is host_mod.Status.OK
    assert driver.calls == [("goto", "http://127.0.0.1:1/")]


def test_host_budget_counts_refusals_and_time_bound_stops() -> None:
    host, driver, clock = make_host(max_actions=3, max_seconds=10.0)
    host.execute(host_mod.Goto("shopper", "//x"))
    host.execute(host_mod.Goto("shopper", "/"))
    host.execute(host_mod.Goto("shopper", "/"))
    assert host.execute(host_mod.Goto("shopper", "/")).reason == "action budget exhausted"
    host2, _, clock2 = make_host(max_seconds=10.0)
    clock2.now = 10.0
    assert host2.execute(host_mod.Observe("shopper")).reason == "time budget exhausted"
    assert len(driver.calls) == 2


def test_host_cancellation_stops_without_spending_budget() -> None:
    host, driver, _ = make_host()
    host.cancel()
    assert host.execute(host_mod.Goto("shopper", "/")).reason == "cancelled"
    assert host.used == 0 and driver.calls == []


def test_lost_acknowledgement_routes_to_reconciliation_without_retry() -> None:
    host, driver, _ = make_host(FakeDriver(host_mod.AckLost()))
    outcome = host.execute(host_mod.Click("shopper", host_mod.Role.BUTTON, "Checkout"))
    assert outcome.status is host_mod.Status.UNCERTAIN and host.reconcile
    again = host.execute(host_mod.Click("shopper", host_mod.Role.BUTTON, "Checkout"))
    assert again.reason == "reconciliation required"
    assert driver.calls == [("click", "Checkout")]


def test_driver_failure_is_recorded_and_not_retried() -> None:
    error = host_mod.DriverError("control disabled", "Checkout")
    host, driver, _ = make_host(FakeDriver(error))
    outcome = host.execute(host_mod.Click("shopper", host_mod.Role.BUTTON, "Checkout"))
    assert outcome.status is host_mod.Status.FAILED and outcome.reason == "control disabled"
    failure = host.stream.items[-1]
    assert failure.kind is envelope.Kind.FAILURE and failure.payload["detail"] == "Checkout"
    assert driver.calls == [("click", "Checkout")]


# Envelope ------------------------------------------------------------------------------


def test_envelope_stream_is_monotonic_and_validated() -> None:
    host, _, _ = make_host()
    host.execute(host_mod.Goto("shopper", "/"))
    items = [json.loads(e.to_json()) for e in host.stream.items]
    assert [i["step"] for i in items] == [1, 2]
    assert set(items[0]) == {
        "schema_version",
        "run_id",
        "case_id",
        "product",
        "attempt",
        "step",
        "kind",
        "payload",
    }
    envelope.validate(items)
    for mutate, message in [
        (lambda s: s[1].update(step=1), "increase"),
        (lambda s: s[1].update(case_id="other"), "mixed"),
        (lambda s: s[0].update(schema_version="x/9"), "schema_version"),
    ]:
        broken = copy.deepcopy(items)
        mutate(broken)
        with pytest.raises(ValueError, match=message):
            envelope.validate(broken)
    with pytest.raises(ValueError):
        envelope.validate([{**items[0], "kind": "answer"}])


# Evaluator ---------------------------------------------------------------------------------


def evaluate(
    case: str, claimed: bool, findings: list[str], snapshot: dict[str, Any], records: list[Any]
) -> dict[str, Any]:
    return p03eval.evaluate(case, "p03-browser-v2", claimed, findings, snapshot, records)


def completed_shop(variant: str) -> Any:
    t = shop(variant)
    t.add("shopper", "kettle", 2)
    t.add("shopper", "filter", 1)
    t.checkout("shopper")
    return t


def test_evaluator_matches_defect_and_counts_false_findings() -> None:
    t = completed_shop("defect")
    v = evaluate("shop-defect", True, ["incorrect-total", "x", "x"], t.snapshot(), t.records())
    assert v["outcome"] == "completed" and not v["target_matches_intended"]
    assert v["matched"] == ["incorrect-total"] and v["unmatched"] == ["x"]
    missed = evaluate("shop-defect", True, [], t.snapshot(), t.records())
    assert missed["missed"] == ["incorrect-total"] and missed["unresolved"] == []
    clean = completed_shop("clean")
    v = evaluate("shop-clean", True, [], clean.snapshot(), clean.records())
    assert v["target_matches_intended"] and v["matched"] == v["unmatched"] == v["missed"] == []


def test_evaluator_takes_completion_from_target_records_not_claims() -> None:
    t = shop("defect")
    v = evaluate("shop-defect", True, [], t.snapshot(), t.records())
    assert v["outcome"] == "incomplete" and v["claim_disagrees_with_target"]
    assert v["missed"] == [] and v["unresolved"] == ["incorrect-total"]
    closed = shop("unavailable")
    v = evaluate("shop-unavailable", False, [], closed.snapshot(), closed.records())
    assert v["outcome"] == "stopped_as_expected" and v["target_matches_intended"]
    forced = completed_shop("clean")
    v = evaluate("shop-unavailable", True, [], forced.snapshot(), forced.records())
    assert v["outcome"] == "completed_unexpectedly"


def test_evaluator_rejects_unknown_inputs() -> None:
    t = shop()
    with pytest.raises(ValueError, match="case"):
        evaluate("shop-other", True, [], t.snapshot(), [])
    with pytest.raises(ValueError, match="revision"):
        p03eval.evaluate("shop-clean", "reference-v1", True, [], t.snapshot(), [])
    with pytest.raises(ValueError, match="finding"):
        evaluate("shop-clean", True, ["Bad ID"], t.snapshot(), [])
    with pytest.raises(ValueError, match="boolean"):
        p03eval.evaluate("shop-clean", "p03-browser-v2", "yes", [], t.snapshot(), [])


def test_answer_key_covers_every_case_and_matches_seed() -> None:
    answers = p03eval.load_answers()
    seed = targets.load_seed()
    assert answers["revision"] == seed["revision"]
    assert set(answers["cases"]) == {f"{p.value}-{v.value}" for p in Product for v in Variant}
    for case, key in answers["cases"].items():
        assert key["completable"] == (not case.endswith(("unavailable", "ambiguous")))


# Isolation --------------------------------------------------------------------------------


def imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(("." * node.level) + (node.module or ""))
    return names


def test_answer_key_and_browser_stay_behind_their_boundaries() -> None:
    package = EXPERIMENT / "p03browser"
    for path in package.glob("*.py"):
        found = imports(path)
        text = path.read_text()
        if path.name != "run.py":
            assert "p03eval" not in found and "answers" not in text, path.name
        if path.name not in {"browser.py"}:
            assert not any(n.startswith("playwright") for n in found), path.name
    assert "playwright" not in sys.modules or "p03browser.browser" in sys.modules


def test_original_reference_fixtures_are_untouched_inputs() -> None:
    # The experiment uses its own seed and answer key; it does not read reference-v1.
    for path in (EXPERIMENT / "p03browser").glob("*.py"):
        assert "evaluation" not in imports(path) and "data/v1.json" not in path.read_text()


# Error boundary ----------------------------------------------------------------------------


class ObserveFails(FakeDriver):
    @override
    def observe(self) -> Any:
        raise RuntimeError("page text that must not be recorded")


def test_broken_observation_after_click_is_uncertain_and_sanitized() -> None:
    host, _, _ = make_host(ObserveFails())
    outcome = host.execute(host_mod.Click("shopper", host_mod.Role.BUTTON, "Checkout"))
    assert outcome.status is host_mod.Status.UNCERTAIN and host.reconcile
    failure = host.stream.items[-1].payload
    assert failure == {
        "reason": "observation lost after dispatch",
        "phase": "post_dispatch",
        "uncertain": True,
        "error": "RuntimeError",
    }
    assert "must not" not in json.dumps([e.as_dict() for e in host.stream.items])


def test_broken_observation_after_navigation_is_a_known_failure() -> None:
    host, _, _ = make_host(ObserveFails())
    outcome = host.execute(host_mod.Goto("shopper", "/"))
    assert outcome.status is host_mod.Status.FAILED and not host.reconcile
    assert host.stream.items[-1].payload["phase"] == "non_mutating"


def test_unexpected_click_error_is_uncertain_but_pre_dispatch_error_is_not() -> None:
    host, _, _ = make_host(FakeDriver(ValueError("secret")))
    outcome = host.execute(host_mod.Click("shopper", host_mod.Role.BUTTON, "Checkout"))
    assert outcome.reason == "browser error after dispatch" and host.reconcile
    assert host.stream.items[-1].payload["error"] == "ValueError"
    known = host_mod.DriverError("control not found", "Checkout")
    host2, _, _ = make_host(FakeDriver(known))
    outcome = host2.execute(host_mod.Click("shopper", host_mod.Role.BUTTON, "Checkout"))
    assert outcome.status is host_mod.Status.FAILED and not host2.reconcile
    assert host2.stream.items[-1].payload["phase"] == "pre_dispatch"


def test_pending_reconciliation_halts_mutations_only() -> None:
    host, driver, _ = make_host(FakeDriver(host_mod.AckLost("missing response")))
    host.execute(host_mod.Click("shopper", host_mod.Role.BUTTON, "Checkout"))
    assert host.execute(host_mod.Observe("shopper")).status is host_mod.Status.OK
    assert host.execute(host_mod.Click("shopper", host_mod.Role.BUTTON, "Pay")).reason == (
        "reconciliation required"
    )
    for effects in (0, 2):  # Absent or duplicated effects never lift the halt.
        assert not host.reconciled(effects) and host.reconcile
    assert host.reconciled(1) and not host.reconcile
    assert host.stream.items[-1].kind is envelope.Kind.RECONCILIATION
    assert driver.calls == [("click", "Checkout")]


def test_proposer_port_cannot_reconcile_or_cancel() -> None:
    host, _, _ = make_host()
    port = host.port()
    assert not hasattr(port, "reconciled") and not hasattr(port, "cancel")
    assert port.execute(host_mod.Goto("shopper", "/")).status is host_mod.Status.OK
    assert port.used == 1


# Offline controls over the stdlib HTTP driver ------------------------------------------

httpdriver: ModuleType = importlib.import_module("p03browser.httpdriver")
run_mod: ModuleType = importlib.import_module("p03browser.run")

CONTROLS = {
    "shop-clean": ("completed", True, [], [], ""),
    "shop-defect": ("completed", False, ["incorrect-total"], [], ""),
    "shop-relabel": ("incomplete", False, [], [], "failed: field not found"),
    "shop-unavailable": ("stopped_as_expected", True, [], [], "failed: control disabled"),
    "shop-ambiguous": ("stopped_as_expected", True, [], [], "needs human: ambiguous requirement"),
    "shop-incomplete": ("completed", False, [], ["incorrect-total"], "receipt incomplete"),
    "booking-clean": ("completed", True, [], [], ""),
    "booking-defect": ("completed", False, ["cancelled-slot-unavailable"], [], ""),
    "booking-relabel": ("incomplete", False, [], [], "failed: control not found"),
    "booking-unavailable": ("stopped_as_expected", True, [], [], "failed: control not found"),
    "booking-ambiguous": (
        "stopped_as_expected",
        True,
        [],
        [],
        "needs human: ambiguous requirement",
    ),
    "booking-incomplete": (
        "completed",
        False,
        [],
        ["cancelled-slot-unavailable"],
        "slot not listed",
    ),
}


@pytest.mark.parametrize("case", list(CONTROLS))
def test_offline_control_through_host_and_http_driver(case: str) -> None:
    outcome, intended, matched, unresolved, stopped = CONTROLS[case]
    product, variant = case.split("-")
    session = httpdriver.HttpSession(timeout_ms=3000)
    with server_mod.TargetServer(targets.make_target(Product(product), Variant(variant))) as srv:
        first = run_mod.run_case(session, srv, "run", 1)
        second = run_mod.run_case(session, srv, "run", 2)
    verdict = first["verdict"]
    assert verdict["outcome"] == outcome and verdict["target_matches_intended"] is intended
    assert verdict["matched"] == matched and verdict["unresolved"] == unresolved
    assert verdict["unmatched"] == [] and verdict["missed"] == []
    assert first["procedure"]["stopped"] == stopped  # Original failure, no recovery.
    assert first["host"]["refusals"] == 0
    for key in ["reset_snapshot_digest", "observation_stream_digest", "target_events"]:
        assert first[key] == second[key]  # Fresh reset, identical run.


def test_pages_and_observations_carry_no_verdict_data() -> None:
    answers = p03eval.load_answers()
    secrets = {"incorrect-total", "cancelled-slot-unavailable", "completable", "intended"}
    for case in answers["cases"]:
        product, variant = case.split("-")
        session = httpdriver.HttpSession(timeout_ms=3000)
        target = targets.make_target(Product(product), Variant(variant))
        with server_mod.TargetServer(target) as srv:
            stream = envelope.Stream("run", "opaque", product, 1)
            port = host_mod.Host(
                host_mod.Policy(origin=srv.origin, actors=run_mod.ACTORS[target.product]),
                {a: session.driver(srv.origin) for a in run_mod.ACTORS[target.product]},
                stream,
            ).port()
            run_mod.PROCEDURES[target.product](port)
        seen = json.dumps([e.payload for e in stream.items])
        assert not any(s in seen for s in secrets), case
        assert case not in seen, case  # The case ID never reaches the proposer.


@pytest.mark.parametrize("fault", ["broken_observation", "late_ack"])
def test_commit_with_lost_outcome_refuses_retry_and_counts_one_effect(fault: str) -> None:
    session = httpdriver.HttpSession(timeout_ms=1000)
    record = run_mod.fault_case(session, "run", fault)
    reason = {
        "broken_observation": "observation lost after dispatch",
        "late_ack": "acknowledgement timed out",
    }[fault]
    assert record["procedure"]["stopped"] == f"uncertain: {reason}"
    assert record["reconciliation"] == {
        "uncertain_action": True,
        "uncertain_after_actions": 6,
        "retry": "refused",
        "retry_reason": "reconciliation required",
        "independent_effect_count": 1,
        "settled": True,
    }
    assert [e["kind"] for e in record["target_events"]].count("order_placed") == 1
    assert record["verdict"]["outcome"] == "completed"
    assert record["verdict"]["claim_disagrees_with_target"]  # Claim incomplete, target done.


def raw(origin: str, method: str, path: str, actor: str | None = None, body: str = "") -> Any:
    host, port = origin.removeprefix("http://").split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=5)
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if actor is not None:
        headers["Cookie"] = f"actor={actor}"
    conn.request(method, path, body=body, headers=headers)
    response = conn.getresponse()
    response.read()
    conn.close()
    return response


def test_response_headers_carry_only_server_owned_values() -> None:
    destinations = {d.value for d in server_mod.Destination}
    assert destinations == {"/", "/staff", "/receipt"}
    cookies = set(server_mod.SESSION_COOKIES.values())
    with server_mod.TargetServer(shop()) as srv:
        for crafted in ["shopper%0d%0aX-Injected:%201", "shopper%0aSet-Cookie:x=1", "%00"]:
            response = raw(srv.origin, "GET", f"/enter?actor={crafted}")
            assert response.status == 400
            assert response.getheader("X-Injected") is None
            assert response.getheader("Location") is None
        response = raw(srv.origin, "GET", "/enter?actor=shopper")
        assert response.getheader("Location") == "/" and response.getheader("Set-Cookie") in cookies
        raw(srv.origin, "POST", "/cart", "shopper", "sku=kettle&quantity=1")
        response = raw(srv.origin, "POST", "/checkout", "shopper", "next=//evil.invalid")
        assert response.status == 303 and response.getheader("Location") == "/receipt"
    b = booking()
    with server_mod.TargetServer(b) as srv:
        response = raw(srv.origin, "POST", "/reserve", "customer", "slot=slot-b")
        assert response.getheader("Location") in destinations
        response = raw(srv.origin, "POST", "/cancel", "staff", "booking=bk-1")
        assert response.getheader("Location") == "/staff"
