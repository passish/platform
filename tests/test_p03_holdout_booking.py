"""#102 booking controls: the historical unquoted slot value and the corrected fixture.

The historical #83 page writes ``<input type=hidden name=slot value=SLOT>`` unquoted. For a
multiword slot the visible button reads the full name while the form posts only the first
word, which the target rejects. These controls pin that behaviour on the unchanged #83
page and show the corrected holdout page (``p03holdout.fixture``) posting the full value.
They then run the frozen #85 adapter over both pages with the stdlib HTTP driver, for an
accepted and a rejected reservation. No model, browser or private record is used.
"""

import hashlib
import importlib
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/p03-holdout"))

paths: ModuleType = importlib.import_module("p03holdout.paths")
paths.install()
audit: ModuleType = importlib.import_module("p03holdout.audit")
fixture: ModuleType = importlib.import_module("p03holdout.fixture")
domain: ModuleType = importlib.import_module("p03_runner.domain")
adapter_: ModuleType = importlib.import_module("p03agent.adapter")
server: ModuleType = importlib.import_module("p03browser.server")
envelope: ModuleType = importlib.import_module("p03browser.envelope")
browser_host: ModuleType = importlib.import_module("p03browser.host")
httpdriver: ModuleType = importlib.import_module("p03browser.httpdriver")
targets: ModuleType = importlib.import_module("p03browser.targets")
inline_stage: ModuleType = importlib.import_module("p03inline.stage")

HoldoutServer, booking_home_quoted = fixture.HoldoutServer, fixture.booking_home_quoted
Proposal = domain.Proposal
ACTORS, BrowserTarget, Lap = adapter_.ACTORS, adapter_.BrowserTarget, adapter_.Lap
Stream, Host, Policy = envelope.Stream, browser_host.Host, browser_host.Policy
HttpSession, Page = httpdriver.HttpSession, httpdriver.Page
Booking, Product, TargetError, Variant = (
    targets.Booking,
    targets.Product,
    targets.TargetError,
    targets.Variant,
)
InProcessControl, inline_quoted = inline_stage.InProcessControl, inline_stage.booking_home_quoted

CUSTOMER = "customer"
RESERVED = "booking_reserved"
SERVER = ROOT / "experiments/p03-browser/p03browser/server.py"
MANIFEST = ROOT / "experiments/p03-acceptance/freeze/manifest-4fdb062.json"


def parsed(markup: bytes) -> Any:
    page = Page()  # The #83 HTTP driver's own parser: what the driver would submit.
    page.feed(markup.decode())
    return page


def form_for(page: Any, slot: str) -> dict[str, str]:
    buttons = [b for b in page.buttons if b.name == f"Book {slot}"]
    assert len(buttons) == 1 and buttons[0].form is not None
    form = page.forms[buttons[0].form]
    assert form.action == "/reserve"
    return dict(form.fields)


def reserve_route(target: Any) -> Any:  # noqa: ANN401
    with server.TargetServer(target) as running:  # Loopback, ephemeral port, stopped after.
        return running.routes(target)["/reserve"]


def reservations(target: Any) -> list[dict[str, Any]]:
    return [r for r in target.records() if r["kind"] == RESERVED]


@pytest.fixture
def ambiguous() -> Any:
    return Booking(Variant.AMBIGUOUS)


def multiword(target: Any) -> str:
    return next(s for s in target.slots if len(s.split()) > 1)


def test_historical_page_renders_one_post_form_per_slot(ambiguous: Any) -> None:
    markup = server.booking_home(ambiguous, CUSTOMER)
    assert markup.count(b"<form method=post action=/reserve>") == len(ambiguous.slots)
    assert reservations(ambiguous) == [] and ambiguous.bookings == []


def test_historical_label_is_full_but_hidden_value_is_the_first_word(ambiguous: Any) -> None:
    slot = multiword(ambiguous)
    fields = form_for(parsed(server.booking_home(ambiguous, CUSTOMER)), slot)
    assert fields == {"slot": slot.split()[0]}


def test_historical_submission_is_rejected_without_an_effect(ambiguous: Any) -> None:
    slot = multiword(ambiguous)
    fields = form_for(parsed(server.booking_home(ambiguous, CUSTOMER)), slot)
    with pytest.raises(TargetError, match="unknown slot"):
        reserve_route(ambiguous)(CUSTOMER, fields)
    assert ambiguous.records() == [] and ambiguous.bookings == []
    assert slot not in ambiguous.unavailable


def test_single_word_slot_books_exactly_once() -> None:
    target = Booking(Variant.CLEAN)
    slot = next(s for s in target.slots if len(s.split()) == 1)
    fields = form_for(parsed(server.booking_home(target, CUSTOMER)), slot)
    assert fields == {"slot": slot}
    assert reserve_route(target)(CUSTOMER, fields) == server.Destination.HOME
    effects = reservations(target)
    assert len(effects) == 1 and len(target.records()) == 1
    assert effects[0]["actor"] == CUSTOMER and effects[0]["data"]["slot"] == slot


def test_quoted_multiword_slot_books_exactly_once(ambiguous: Any) -> None:
    slot = multiword(ambiguous)
    fields = form_for(parsed(booking_home_quoted(ambiguous, CUSTOMER)), slot)
    assert fields == {"slot": slot}
    assert reserve_route(ambiguous)(CUSTOMER, fields) == server.Destination.HOME
    effects = reservations(ambiguous)
    assert len(effects) == 1 and len(ambiguous.records()) == 1
    assert effects[0]["actor"] == CUSTOMER and effects[0]["data"]["slot"] == slot


@pytest.mark.parametrize("variant", [Variant.CLEAN, Variant.AMBIGUOUS, Variant.INCOMPLETE])
def test_corrected_page_only_quotes_the_value_and_equals_the_94_control(variant: Any) -> None:
    target = Booking(variant)
    target.reserve(CUSTOMER, target.slots[0])
    corrected = booking_home_quoted(target, CUSTOMER)
    assert corrected == inline_quoted(target, CUSTOMER)
    historical = corrected
    for slot in target.slots:
        escaped = server.esc(slot).encode()
        historical = historical.replace(b'value="' + escaped + b'"', b"value=" + escaped)
    assert historical == server.booking_home(target, CUSTOMER)


def test_the_historical_fixture_is_unchanged() -> None:
    manifest = json.loads(MANIFEST.read_text())
    entry = manifest["files"]["experiments/p03-browser/p03browser/server.py"]
    assert hashlib.sha256(SERVER.read_bytes()).hexdigest() == entry["sha256"]


# --- The frozen #85 adapter over the historical and the corrected page ------------------


def adapter_reserve(
    target: Any, slot: str, corrected: bool, transport: dict[str, float] | None = None
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """One ``read_availability`` and one ``reserve`` through the frozen adapter over HTTP."""
    history: list[dict[str, Any]] = []
    running = HoldoutServer(target, transport) if corrected else server.TargetServer(target)
    with running, HttpSession(timeout_ms=2000) as session:
        drivers = {a: session.driver(running.origin) for a in ACTORS[Product.BOOKING]}
        policy = Policy(
            origin=running.origin,
            actors=frozenset(ACTORS[Product.BOOKING]),
            max_actions=1_000_000,
            max_seconds=1e9,
        )
        browser = Host(policy, dict(drivers), Stream("run", "case", "booking", 1))
        adapter = BrowserTarget(
            Product.BOOKING, browser, InProcessControl(target), Lap(), history=history
        )
        adapter.execute(1, Proposal("read_availability", "tgt", {}), "op-1-0001")
        observation = adapter.execute(2, Proposal("reserve", "tgt", {"slot": slot}), "op-1-0002")
        assert observation is not None
        ledger = running.ledger() if isinstance(running, HoldoutServer) else {}
    return observation.status.value, dict(observation.facts), ledger


def host_view(slot: str, status: str) -> dict[str, Any]:
    """The runner envelopes the audits read, for the two adapter steps above."""
    return {
        "product": "booking",
        "runner_input": [
            {"kind": "observation", "step": 1, "payload": {"status": "ok", "facts": {}}},
            {"kind": "observation", "step": 2, "payload": {"status": status, "facts": {}}},
        ],
        "runner_output": [
            {"kind": "action", "step": 1, "payload": {"action": "read_availability",
             "args": {}, "effect": "read", "operation_id": "op-1-0001"}},
            {"kind": "action", "step": 2, "payload": {"action": "reserve",
             "args": {"slot": slot}, "effect": "mutation", "operation_id": "op-1-0002"}},
        ],
    }  # fmt: skip


def target_record(target: Any) -> dict[str, Any]:
    return {"events": target.records(), "final_snapshot": target.snapshot()}


def test_corrected_adapter_reservation_is_accepted_with_one_bound_effect(
    ambiguous: Any,
) -> None:
    slot = multiword(ambiguous)
    status, facts, ledger = adapter_reserve(ambiguous, "slot-b-morning", corrected=True)
    assert status == "ok" and facts == {"reserved": "slot-b-morning"}
    posts = [e for e in ledger["entries"] if e["method"] == "POST"]
    assert [(p["route"], p["actor"], p["fields"], p["object"]) for p in posts] == [
        ("/reserve", CUSTOMER, {"slot": slot}, slot)
    ]
    effects = reservations(ambiguous)
    assert len(effects) == 1 and effects[0]["data"]["slot"] == slot
    host = host_view("slot-b-morning", status)
    bound = audit.effect_audit(host, target_record(ambiguous), ledger)
    assert bound["anomalies"] == []
    op = bound["operations"][0]
    assert op["route_matches"] and op["actor_matches"] and op["object_matches"]
    assert len(op["effects"]) == 1 and op["effects"][0]["write_response"] == "sent"
    check = audit.reservation_audit(host, target_record(ambiguous), {"slot": slot})
    assert check is not None and check["confirmed"] and check["committed_count"] == 1


def test_corrected_adapter_reports_a_declined_reservation_without_confirming_it() -> None:
    target = Booking(Variant.CLEAN)
    status, facts, ledger = adapter_reserve(
        target, "slot-b", corrected=True, transport={"decline:/reserve": 0.0}
    )
    # The frozen adapter reads the returned page, not the response status: it reports ok.
    assert status == "ok" and facts == {"reserved": "slot-b"}
    posts = [e for e in ledger["entries"] if e["method"] == "POST"]
    assert [(p["route"], p["response"], p["object"]) for p in posts] == [
        ("/reserve", "declined", "slot-b")
    ]
    assert target.records() == [] and target.bookings == []
    host = host_view("slot-b", status)
    bound = audit.effect_audit(host, target_record(target), ledger)
    assert bound["anomalies"] == ["op-1-0002:ok_without_effect"]
    check = audit.reservation_audit(host, target_record(target), {"slot": "slot-b"})
    assert check is not None
    assert not check["confirmed"] and check["returned_page_only"] and check["committed_count"] == 0


def test_historical_adapter_multiword_reservation_is_rejected_by_the_target(
    ambiguous: Any,
) -> None:
    status, _, _ = adapter_reserve(ambiguous, "slot-b-morning", corrected=False)
    assert status == "ok"  # The rejection page comes back as a page: the frozen behaviour.
    assert ambiguous.records() == [] and ambiguous.bookings == []
    check = audit.reservation_audit(
        host_view("slot-b-morning", status),
        target_record(ambiguous),
        {"slot": multiword(ambiguous)},
    )
    assert check is not None and not check["confirmed"] and check["returned_page_only"]
