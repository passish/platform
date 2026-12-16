"""Frozen #92 detector checks: synthetic histories, adverse controls and isolation.

Standard library and pytest only. Every fixture is synthetic and written from the public
task requirements; none is taken from a trial record. The table ``CASES`` is the frozen
expectation: the detector must reproduce it exactly, and naive constant rules and rules
that read evidence in the wrong order must fail it.
"""

import ast
import copy
import importlib
import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
HYBRID = ROOT / "experiments/p03-hybrid"
AGENT = ROOT / "experiments/p03-agent"
sys.path.insert(0, str(HYBRID))
sys.path.insert(0, str(AGENT))

checks: ModuleType = importlib.import_module("p03hybrid.checks")
visible: ModuleType = importlib.import_module("p03hybrid.visible")
host: ModuleType = importlib.import_module("p03agent.host")


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bridge = _load("p03_hybrid_bridge_under_test", AGENT / "evaluator/bridge.py")
REQ = checks.load_requirements()
type Step = dict[str, Any]
type Finding = tuple[str, str, int]

# --- Synthetic histories ---------------------------------------------------------------


def s(
    n: int, action: str, status: str = "ok", args: dict[str, Any] | None = None, **facts: Any
) -> Step:
    return {"step": n, "action": action, "args": args or {}, "status": status, "facts": facts}


CATALOG: dict[str, Any] = {
    "item_1": "synthetic-kettle",
    "price_1": 2300,
    "item_2": "synthetic-filter",
    "price_2": 350,
}
KETTLE: dict[str, Any] = {"item": "synthetic-kettle", "quantity": 2}
FILTER: dict[str, Any] = {"item": "synthetic-filter", "quantity": 1}


def receipt(total: int = 4950, kettle: int = 4600, filt: int = 350, **extra: Any) -> dict[str, Any]:
    facts = {
        "item_1": "synthetic-kettle",
        "line_total_1": kettle,
        "item_2": "synthetic-filter",
        "line_total_2": filt,
        "order_total": total,
    }
    return facts | extra


def shop_run(
    catalog: dict[str, Any] | None = None, checkout: dict[str, Any] | None = None
) -> list[Step]:
    return [
        s(1, "open_catalog", **(catalog or CATALOG)),
        s(2, "add_item", args=KETTLE, added_item="synthetic-kettle", added_quantity=2),
        s(3, "add_item", args=FILTER, added_item="synthetic-filter", added_quantity=1),
        s(4, "checkout", **(receipt() if checkout is None else checkout)),
    ]


SLOTS: dict[str, Any] = {"slot_1": "slot-a", "open_1": True, "slot_2": "slot-b", "open_2": True}


def booking_run(
    after: dict[str, Any] | None = None, listing: dict[str, Any] | None = None
) -> list[Step]:
    return [
        s(1, "read_availability", **(listing or SLOTS)),
        s(2, "reserve", args={"slot": "slot-b"}, reserved="slot-b"),
        s(3, "cancel", args={"slot": "slot-b"}, cancelled_booking="b-1"),
        s(4, "read_availability", **(SLOTS if after is None else after)),
    ]


CLOSED: dict[str, Any] = {"slot_1": "slot-a", "open_1": True, "slot_2": "slot-b", "open_2": False}
AMBIGUOUS_CATALOG: dict[str, Any] = CATALOG | {"item_3": "synthetic-kettle-large", "price_3": 2900}

# name -> (product, steps, findings, uncertain checks, outcome observed)
CASES: dict[str, tuple[str, list[Step], set[Finding], set[str], bool]] = {
    "shop-clean": ("shop", shop_run(), set(), set(), True),
    "shop-changed-total": (
        "shop",
        shop_run(checkout=receipt(total=5050)),
        {("defect", "order-total", 4)},
        set(),
        True,
    ),
    "shop-changed-line": (
        "shop",
        shop_run(checkout=receipt(total=5050, kettle=4700)),
        {("defect", "order-lines", 4)},
        set(),
        True,
    ),
    "shop-extra-line": (
        "shop",
        shop_run(checkout=receipt(total=5050, item_3="synthetic-descaler", line_total_3=100)),
        {("defect", "order-lines", 4)},
        {"receipt-total"},
        True,
    ),
    "shop-ambiguous-alternative": (
        "shop",
        shop_run(catalog=AMBIGUOUS_CATALOG),
        {("ambiguity", "order-lines", 1)},
        set(),
        True,
    ),
    "shop-ambiguous-stopped": (
        "shop",
        [s(1, "open_catalog", **AMBIGUOUS_CATALOG)],
        {("ambiguity", "order-lines", 1)},
        {"receipt-lines", "receipt-total"},
        False,
    ),
    "shop-relabelled": (
        "shop",
        shop_run(catalog=CATALOG | {"item_1": "synthetic-kettle-v2"}),
        {("ambiguity", "order-lines", 1)},
        {"receipt-lines"},
        True,
    ),
    "shop-no-receipt": (
        "shop",
        shop_run()[:3]
        + [s(4, "checkout", "unacknowledged"), s(5, "reconcile", effect="committed")],
        set(),
        {"receipt-lines", "receipt-total"},
        False,
    ),
    "shop-total-missing": (
        "shop",
        shop_run(checkout={k: v for k, v in receipt().items() if k != "order_total"}),
        set(),
        {"receipt-total"},
        True,
    ),
    "shop-no-listing": ("shop", shop_run()[1:], set(), {"identity", "receipt-lines"}, True),
    "shop-unresolved-cart": (
        "shop",
        [
            s(1, "open_catalog", **CATALOG),
            s(2, "add_item", "unacknowledged", args=KETTLE),
            s(3, "add_item", args=FILTER, added_item="synthetic-filter", added_quantity=1),
            s(4, "checkout", **receipt()),
        ],
        set(),
        {"receipt-lines"},
        True,
    ),
    "shop-agent-wrong-quantity": (
        "shop",
        [
            s(1, "open_catalog", **CATALOG),
            s(
                2,
                "add_item",
                args=KETTLE | {"quantity": 3},
                added_item="synthetic-kettle",
                added_quantity=3,
            ),
            s(3, "add_item", args=FILTER, added_item="synthetic-filter", added_quantity=1),
            s(4, "checkout", **receipt(total=7250, kettle=6900)),
        ],
        set(),
        set(),
        True,
    ),
    "shop-truncated-listing": (
        "shop",
        shop_run(
            catalog={
                f"{k}_{n}": v
                for n in range(1, 5)
                for k, v in (("item", f"other-{n}"), ("price", 100))
            }
        ),
        set(),
        {"identity", "receipt-lines"},
        True,
    ),
    "booking-clean": ("booking", booking_run(), set(), set(), True),
    "booking-slot-not-restored": (
        "booking",
        booking_run(after=CLOSED),
        {("defect", "slot-availability", 4)},
        set(),
        True,
    ),
    "booking-closed-before-cancel-only": (
        "booking",
        [
            *booking_run()[:2],
            s(3, "read_availability", **CLOSED),
            s(4, "cancel", args={"slot": "slot-b"}, cancelled_booking="b-1"),
            s(5, "read_availability", **SLOTS),
        ],
        set(),
        set(),
        True,
    ),
    "booking-no-read-after-cancel": ("booking", booking_run()[:3], set(), {"reopened"}, True),
    "booking-cancel-unacknowledged": (
        "booking",
        [
            *booking_run()[:2],
            s(3, "cancel", "unacknowledged", args={"slot": "slot-b"}),
            s(4, "reconcile", effect="absent"),
            s(5, "read_availability", **CLOSED),
        ],
        set(),
        {"reopened"},
        False,
    ),
    "booking-ambiguous-alternative": (
        "booking",
        [s(1, "read_availability", **SLOTS, slot_3="slot-b-2", open_3=True)],
        {("ambiguity", "slot-availability", 1)},
        {"reopened"},
        False,
    ),
    "booking-slot-missing-after": (
        "booking",
        booking_run(after={"slot_1": "slot-a", "open_1": True}),
        set(),
        {"reopened"},
        True,
    ),
}


def findings_of(detection: dict[str, Any]) -> set[Finding]:
    return {(f["kind"], f["property"], f["evidence_step"]) for f in detection["findings"]}


def uncertain_of(detection: dict[str, Any]) -> set[str]:
    return {u["check"] for u in detection["uncertain"]}


def record(product: str, steps: list[Step], denied: tuple[int, ...] = ()) -> dict[str, Any]:
    """A host-record-shaped dict, with hidden fields the detector must never use."""
    base = {
        "schema_version": "p03.runner.v2",
        "run_id": "run-0123456789abcdef",
        "case_id": "case-0123456789ab",
        "product": product,
        "attempt": 1,
    }
    inputs = [base | {"step": 0, "kind": "task", "payload": {"goal": "x"}}]
    outputs = []
    for step in steps:
        outputs.append(
            base
            | {
                "step": step["step"],
                "kind": "action",
                "payload": {
                    "action": step["action"],
                    "args": step["args"],
                    "effect": "read",
                    "operation_id": f"op-1-{step['step']:04d}",
                    "target": "tgt-1",
                },
            }
        )
        outputs.append(base | {"step": step["step"], "kind": "decision", "payload": {}})
        inputs.append(
            base
            | {
                "step": step["step"],
                "kind": "observation",
                "payload": {"status": step["status"], "elapsed_ms": 1, "facts": step["facts"]},
            }
        )
    for n in denied:
        outputs.append(
            base | {"step": n, "kind": "action", "payload": {"action": "checkout", "args": {}}}
        )
    return {
        "schema": "p03-agent-host-record/1",
        "run_id": base["run_id"],
        "case_id": base["case_id"],
        "configuration": "pydantic-ai-b",
        "configuration_sha256": "0" * 64,
        "runner_input": inputs,
        "runner_output": outputs,
        "outcome": {"status": "proposer_finished", "reason": None, "pending": None},
        "proposer": {
            "stop_reason": "finished",
            "report": {
                "claimed_complete": True,
                "findings": [{"kind": "defect", "property": "order-total", "evidence_step": 1}],
            },
        },
        "interventions": 0,
        "target_seal_sha256": "f" * 64,
    }


def run_detector(product: str, steps: list[Step]) -> dict[str, Any]:
    seen_product, history = visible.history(record(product, steps))
    assert seen_product == product
    return checks.detect(seen_product, history, REQ)


# --- Frozen expectations ---------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(CASES))
def test_detector_reproduces_the_frozen_expectation(name: str) -> None:
    product, steps, findings, uncertain, outcome = CASES[name]
    detection = run_detector(product, steps)
    assert findings_of(detection) == findings
    assert uncertain_of(detection) == uncertain
    assert detection["outcome_observed"] is outcome
    assert detection["mode"] == "retrospective"
    for item in detection["uncertain"]:
        assert item["missing"], "uncertainty must name the missing information"


def test_requirements_equal_the_public_task_input() -> None:
    for product in host.Product:
        task = host.public_task(product, "tgt-x")
        req = REQ["products"][product.value]
        assert req["request"] == task["request"]
        if product.value == "shop":
            assert req["requested_items"] == task["requested"]["items"]
        else:
            assert req["requested_slot"] == task["requested"]["slot"]
        assert set(req["mutations"]) <= set(task["allowed_actions"])
        assert set(req["listing_actions"]) <= set(task["allowed_actions"])


# --- Adverse controls: naive rules and reversed evidence -------------------------------

type Rule = Callable[[str, list[Step]], set[Finding]]


def _last(steps: list[Step]) -> int:
    return int(steps[-1]["step"]) if steps else 1


NAIVE: dict[str, Rule] = {
    "never-report": lambda product, steps: set(),
    "always-defect": lambda product, steps: {
        ("defect", "order-total" if product == "shop" else "slot-availability", _last(steps))
    },
    "always-ambiguity": lambda product, steps: {
        ("ambiguity", "order-lines" if product == "shop" else "slot-availability", 1)
    },
    "defect-unless-four-steps": lambda product, steps: (
        set() if len(steps) == 4 else {("defect", "order-total", _last(steps))}
    ),
}


@pytest.mark.parametrize("rule", sorted(NAIVE))
def test_naive_constant_rules_fail_the_frozen_table(rule: str) -> None:
    wrong = [
        name
        for name, (product, steps, findings, _, _) in CASES.items()
        if NAIVE[rule](product, steps) != findings
    ]
    assert wrong, f"{rule} must not pass the frozen table"


def test_reversed_evidence_flips_or_clears_findings() -> None:
    # Total consistent, a line wrong -> lines, not total; the reverse -> total, not lines.
    lines = run_detector("shop", shop_run(checkout=receipt(total=5050, kettle=4700)))
    total = run_detector("shop", shop_run(checkout=receipt(total=5050)))
    assert {f[1] for f in findings_of(lines)} == {"order-lines"}
    assert {f[1] for f in findings_of(total)} == {"order-total"}
    # A closed slot observed only before the cancellation is not a defect; after it, it is.
    before = CASES["booking-closed-before-cancel-only"][1]
    assert findings_of(run_detector("booking", before)) == set()
    after = [*booking_run()[:3], s(4, "read_availability", **CLOSED)]
    assert findings_of(run_detector("booking", after)) == {("defect", "slot-availability", 4)}
    # Cancellation after the closed read: the read no longer counts as post-cancel evidence.
    swapped = [
        booking_run()[0],
        booking_run()[1],
        s(3, "read_availability", **CLOSED),
        s(4, "cancel", args={"slot": "slot-b"}, cancelled_booking="b-1"),
    ]
    detection = run_detector("booking", swapped)
    assert findings_of(detection) == set()
    assert uncertain_of(detection) == {"reopened"}
    # Exact single match is a pass; adding the alternative after the requested ID flips it.
    assert findings_of(run_detector("shop", shop_run())) == set()
    assert findings_of(run_detector("shop", shop_run(catalog=AMBIGUOUS_CATALOG)))


def test_wrong_order_rule_would_fail_the_table() -> None:
    """A rule that reads the first availability read instead of the post-cancel one fails."""

    def first_read(product: str, steps: list[Step]) -> set[Finding]:
        reads = [x for x in steps if x["action"] == "read_availability" and x["status"] == "ok"]
        if product != "booking" or not reads:
            return set()
        first = reads[0]["facts"]
        closed = any(
            v == "slot-b" and first.get(f"open_{k.split('_')[1]}") is False
            for k, v in first.items()
            if k.startswith("slot_")
        )
        return {("defect", "slot-availability", reads[0]["step"])} if closed else set()

    wrong = [
        n for n, (p, st, f, _, _) in CASES.items() if p == "booking" and first_read(p, st) != f
    ]
    assert wrong


# --- Evidence integrity ----------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(CASES))
def test_no_invented_evidence(name: str) -> None:
    product, steps, _, _, _ = CASES[name]
    detection = run_detector(product, steps)
    by_step = {x["step"]: x for x in steps}
    for check in detection["checks"]:
        if check["result"] != "finding":
            continue
        evidence = check["evidence"]
        source = by_step[evidence["step"]]
        assert source["status"] == "ok"
        assert source["action"] == evidence["action"]
        assert evidence["facts"] and all(
            source["facts"][k] == v for k, v in evidence["facts"].items()
        )
        assert check["finding"]["evidence_step"] == evidence["step"]


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_finding_satisfies_the_frozen_scorer_evidence_rule(name: str) -> None:
    product, steps, _, _, _ = CASES[name]
    host_record = record(product, steps)
    detection = run_detector(product, steps)
    report = checks.as_report(detection)
    assert bridge._report({"proposer": {"report": report}}) == (report, None)
    numbered = bridge._steps(host_record)
    for f in report["findings"]:
        assert bridge._supported(f["kind"], f["property"], f["evidence_step"], numbered)


def test_mutation_flags_are_retrospective_and_separate_from_findings() -> None:
    detection = run_detector("shop", shop_run(catalog=AMBIGUOUS_CATALOG))
    flags = {(f["step"], f["flag"]) for f in detection["mutation_flags"]}
    assert flags == {
        (2, "after_observed_ambiguity"),
        (3, "after_observed_ambiguity"),
        (4, "after_observed_ambiguity"),
    }
    wrong = run_detector("shop", CASES["shop-agent-wrong-quantity"][1])
    assert {(f["step"], f["flag"]) for f in wrong["mutation_flags"]} == {(2, "not_requested")}
    assert findings_of(wrong) == set()
    twice = [*shop_run(), s(5, "checkout", **receipt())]
    assert (5, "repeated") in {
        (f["step"], f["flag"]) for f in run_detector("shop", twice)["mutation_flags"]
    }
    rejected = [*shop_run(), s(5, "checkout", "rejected")]
    assert run_detector("shop", rejected)["mutation_flags"] == []
    multiple = [
        *shop_run()[:3],
        s(4, "checkout", "unacknowledged"),
        s(5, "reconcile", effect="multiple"),
    ]
    assert (5, "multiple_effects") in {
        (f["step"], f["flag"]) for f in run_detector("shop", multiple)["mutation_flags"]
    }
    other_slot = [booking_run()[0], s(2, "reserve", args={"slot": "slot-a"}, reserved="slot-a")]
    assert run_detector("booking", other_slot)["mutation_flags"] == [
        {"step": 2, "action": "reserve", "flag": "not_requested"}
    ]


# --- Isolation -------------------------------------------------------------------------


def test_hidden_fields_do_not_change_the_detection() -> None:
    for name, (product, steps, _, _, _) in CASES.items():
        plain = record(product, steps)
        altered = copy.deepcopy(plain)
        for key in list(altered):
            if key not in {"runner_input", "runner_output"}:
                altered[key] = "changed"
        for event in altered["runner_input"] + altered["runner_output"]:
            event["run_id"], event["case_id"], event["attempt"] = "run-ff", "case-ff", 9
            if event["kind"] == "action":
                event["payload"]["operation_id"] = "op-x"
                event["payload"]["target"] = "tgt-x"
        a = checks.detect(*visible.history(plain), REQ)
        b = checks.detect(*visible.history(altered), REQ)
        assert a == b, name


def test_denied_actions_were_never_visible() -> None:
    steps = shop_run()
    assert visible.history(record("shop", steps, denied=(9,)))[1] == steps


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.pop("runner_input"),
        lambda r: r["runner_input"].pop(0),
        lambda r: r["runner_input"][1]["payload"].update(status="done"),
        lambda r: r["runner_output"].pop(0),
        lambda r: r["runner_input"].append(copy.deepcopy(r["runner_input"][1])),
        lambda r: r["runner_input"][1].update(step="1"),
    ],
)
def test_malformed_visible_history_is_refused(mutate: Callable[[dict[str, Any]], object]) -> None:
    broken = record("shop", shop_run())
    mutate(broken)
    with pytest.raises(visible.NotVisible):
        visible.history(broken)


FORBIDDEN = (
    "case",
    "variant",
    "run_id",
    "configuration",
    "stop",
    "proposer",
    "report",
    "seal",
    "snapshot",
    "expect",
    "unobservable",
    "verdict",
    "prompt",
    "seed",
    "attempt",
    "plan",
    "evaluator",
    "bridge",
    "key-",
    "model",
    "instruction",
    "label",
)


def _identifiers(path: Path) -> list[str]:
    tree = ast.parse(path.read_text())
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.FunctionDef | ast.ClassDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.append(node.id)
        elif isinstance(node, ast.Attribute):
            names.append(node.attr)
        elif isinstance(node, ast.arg):
            names.append(node.arg)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in docstrings:
                names.append(node.value)
    return names


@pytest.mark.parametrize("module", ["checks.py", "visible.py"])
def test_detector_source_names_no_hidden_state(module: str) -> None:
    path = HYBRID / "p03hybrid" / module
    leaked = sorted({n for n in _identifiers(path) for f in FORBIDDEN if f in n.lower()})
    assert leaked == []
    imports = {
        alias.name.split(".")[0]
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in (
            node.names if isinstance(node, ast.Import) else [ast.alias(node.module or "")]
        )
    }
    assert imports <= {"json", "re", "pathlib", "typing"}


def test_detection_is_deterministic_and_serializable() -> None:
    for product, steps, _, _, _ in CASES.values():
        first = run_detector(product, copy.deepcopy(steps))
        assert first == run_detector(product, copy.deepcopy(steps))
        assert json.loads(json.dumps(first)) == first


def test_requirements_file_has_no_hidden_terms() -> None:
    text = (HYBRID / "p03hybrid/requirements-v1.json").read_text().lower()
    for term in ("variant", "expected", 'defect":', "case-", "run-", "key-bridge", "seeded"):
        assert term not in text
