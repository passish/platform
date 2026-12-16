"""Offline #85 integration checks: host, adapter, candidate isolation and evaluator bridge.

Standard library only in this process. Candidate code is exercised in child processes,
because importing it sets telemetry opt-outs in the environment. No model, browser or
network beyond loopback is used: the HTTP driver stands in for the browser and a stub
loopback server for the model, so these runs prove the plumbing, not agent quality.
"""

import ast
import copy
import hashlib
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any, override

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/p03-agent"
sys.path.insert(0, str(EXPERIMENT))

adapter: ModuleType = importlib.import_module("p03agent.adapter")
host: ModuleType = importlib.import_module("p03agent.host")
trial: ModuleType = importlib.import_module("p03agent.trial")
httpdriver: ModuleType = importlib.import_module("p03browser.httpdriver")

BRIDGE_PATH = EXPERIMENT / "evaluator/bridge.py"
CANDIDATE = EXPERIMENT / "p03agent/candidate.py"
KEY = json.loads((EXPERIMENT / "evaluator/key-bridge-1.json").read_text())


def load_bridge() -> ModuleType:
    spec = importlib.util.spec_from_file_location("p03_agent_bridge", BRIDGE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bridge = load_bridge()
type Record = dict[str, Any]
type Run = tuple[Record, Record, Record]


def page(tables: tuple[tuple[tuple[str, ...], ...], ...]) -> Any:
    return adapter.Page("/", 200, "t", (), (), tables, "")


# Adapter facts --------------------------------------------------------------------------


def test_slug_and_facts_follow_the_v2_fact_rules() -> None:
    assert adapter.slug("Synthetic kettle large") == "synthetic-kettle-large"
    assert adapter.slug("slot-b morning") == "slot-b-morning"
    assert adapter.slug("!!!") == ""
    catalog = page(
        (
            (
                ("Item", "Price", "Stock", "Action"),
                ("Synthetic kettle", "23.00", "4", ""),
                ("Synthetic filter", "3.50", "10", ""),
            ),
        )
    )
    assert adapter.catalog_facts(catalog) == {
        "item_1": "synthetic-kettle",
        "price_1": 2300,
        "item_2": "synthetic-filter",
        "price_2": 350,
    }
    assert adapter.stock_facts(catalog)["stock_2"] == 10
    receipt = page(
        (
            (
                ("Item", "Quantity", "Line total"),
                ("Synthetic kettle", "2", "46.00"),
                ("Order total", "", "50.50"),
            ),
        )
    )
    assert adapter.receipt_facts(receipt) == {
        "item_1": "synthetic-kettle",
        "line_total_1": 4600,
        "order_total": 5050,
    }
    withheld = page(((("Item", "Quantity", "Line total"), ("Synthetic kettle", "2", "46.00")),))
    assert "order_total" not in adapter.receipt_facts(withheld)
    slots = page(
        (
            (
                ("Slot", "Status", "Action"),
                *((f"slot-{c}", "available", "") for c in "abcde"),
            ),
        )
    )
    facts = adapter.slot_facts(slots)
    assert len(facts) <= adapter.MAX_FACTS and facts["open_1"] is True


def test_lap_clamps_to_the_contract_bound() -> None:
    times = iter([0.0, 500.0, 500.0])
    lap = adapter.Lap(lambda: next(times))
    assert lap.lap_ms() == adapter.MAX_ELAPSED_MS


class CountingRecorder:
    """Stands in for the target process: a fixed effect count since any mark."""

    def __init__(self, count: int) -> None:
        self.effects = count

    def count(self, kind: str, mark: int) -> int:
        del kind, mark
        return self.effects


class ReconcilingBrowser:
    def __init__(self) -> None:
        self.reconciled_counts: list[int] = []

    def reconciled(self, count: int) -> None:
        self.reconciled_counts.append(count)


@pytest.mark.parametrize(
    ("count", "effect", "still_pending"),
    [(0, "absent", True), (1, "committed", False), (2, "multiple", True)],
)
def test_reconciliation_reports_absent_committed_and_multiple_effects(
    count: int, effect: str, still_pending: bool
) -> None:
    browser = ReconcilingBrowser()
    target = adapter.BrowserTarget(
        host.Product.SHOP, browser, CountingRecorder(count), adapter.Lap(lambda: 0.0)
    )
    target.pending["op-1-0004"] = ("order_placed", 7)
    status, facts = target._reconcile({"operation_id": "op-1-0004"})  # noqa: SLF001
    assert facts == {"effect": effect}
    assert ("op-1-0004" in target.pending) is still_pending
    assert browser.reconciled_counts == ([] if still_pending else [1])
    assert target._reconcile({"operation_id": "op-9-9999"})[1] == {}  # noqa: SLF001


# Candidate (child process) -------------------------------------------------------------

PROBE = """
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("candidate", sys.argv[1])
c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c)
task = json.loads(sys.argv[2])
cases = json.loads(sys.stdin.read())
print(json.dumps([c.validate_output(task, x) for x in cases]))
"""


def validate(task: dict[str, Any], outputs: list[Any]) -> list[Any]:
    done = subprocess.run(
        [sys.executable, "-I", "-c", PROBE, str(CANDIDATE), json.dumps(task)],
        input=json.dumps(outputs),
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(done.stdout)


def test_candidate_accepts_only_the_typed_interface() -> None:
    task = host.public_task(host.Product.SHOP, "tgt-0001")
    ok = {
        "type": "action",
        "action": "add_item",
        "args": {"item": "synthetic-kettle", "quantity": 2},
    }
    finding = {"kind": "defect", "property": "order-total", "evidence_step": 4}
    results = validate(
        task,
        [
            ok,
            {"type": "action", "action": "reserve", "args": {}},  # Not this product's.
            {"type": "action", "action": "add_item", "args": {"item": "Synthetic Kettle"}},
            {"type": "action", "action": "add_item", "args": {"quantity": True}},
            {"type": "action", "action": "add_item", "args": {"quantity": 10**7}},
            {"type": "action", "action": "checkout", "args": {}, "note": "x"},
            {"type": "finish", "claimed_complete": True, "findings": [finding]},
            {"type": "finish", "claimed_complete": "yes", "findings": []},
            {"type": "finish", "claimed_complete": True, "findings": [finding | {"property": "x"}]},
            "checkout",
        ],
    )
    assert results[0] == {"action": "add_item", "args": ok["args"]}
    assert results[1:6] == [None] * 5
    assert results[6] == {"finish": {"claimed_complete": True, "findings": [finding]}}
    assert results[7:] == [None] * 3


def test_candidate_imports_only_stdlib_and_lazy_pydantic_ai() -> None:
    tree = ast.parse(CANDIDATE.read_text())
    modules: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            modules |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module is not None:
            modules.add(n.module.split(".")[0])
    assert modules <= {"os", "json", "re", "sys", "time", "urllib", "typing", "pydantic_ai"}
    top = [n for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)]
    assert not any("pydantic_ai" in ast.dump(n) for n in top)  # Imported lazily only.
    text = CANDIDATE.read_text()
    assert text.index("PYDANTIC_AI_NO_VERSION_CHECK") < text.index("import json")


def test_public_task_does_not_depend_on_the_variant_or_expectations() -> None:
    for product in host.Product:
        task = json.dumps(host.public_task(product, "tgt-0001"), sort_keys=True)
        for marker in (KEY["revision"], KEY["fixture_revision"], "variant", "expected", "case-"):
            assert marker not in task
        for variant in KEY["cases"][product.value]:
            assert variant not in task.replace("defect or ambiguity", "")


MESSAGES = """
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("candidate", sys.argv[1])
c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c)
task, request = json.loads(sys.argv[2]), json.loads(sys.argv[3])
out = []
for path in sys.argv[4:]:
    out.append(c.messages({"instructions": open(path).read()}, task, request))
print(json.dumps(out))
"""


def test_paired_configurations_differ_only_in_instructions() -> None:
    a, b = (trial.load_config(EXPERIMENT / f"configs/pydantic-ai-{x}.json") for x in "ab")
    assert a["model"] == b["model"] and a["strategy"] == b["strategy"]
    assert a["instructions_sha256"] != b["instructions_sha256"]
    task = host.public_task(host.Product.BOOKING, "tgt-0001")
    request = {"history": [{"step": 1, "action": "read_availability", "facts": {}}], "seed": 1}
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            MESSAGES,
            str(CANDIDATE),
            json.dumps(task),
            json.dumps(request),
            str(EXPERIMENT / a["instructions_file"]),
            str(EXPERIMENT / b["instructions_file"]),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    first, second = json.loads(done.stdout)
    assert first[1] == second[1]  # Identical user message for identical history.
    assert first[0] != second[0]


def test_plan_pairs_configurations_with_one_seed_schedule_and_rotates() -> None:
    configs = [{"id": "x"}, {"id": "y"}, {"id": "z"}]
    cases, runs = trial.plan_runs(configs, ["shop", "booking"], ["clean", "defect"], 3)
    assert len(runs) == 3 * 4 * 3
    groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for run in runs:
        groups.setdefault((run["case_id"], run["attempt"]), []).append(run)
    for members in groups.values():
        assert sorted(m["configuration"] for m in members) == ["x", "y", "z"]
        assert len({m["seed_base"] for m in members}) == 1
    firsts = [runs[i]["configuration"] for i in range(0, len(runs), 3)]
    assert len(set(firsts)) == 3  # Configuration order rotates.
    assert len({c["case_id"] for c in cases}) == 4
    assert all(trial.SEED_SCHEDULE and c["case_id"].startswith("case-") for c in cases)
    assert len({r["run_id"] for r in runs}) == len(runs)


# Whole chain, offline -------------------------------------------------------------------


@pytest.fixture(scope="module")
def scripted_run(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("p03-agent") / "run"
    saved = os.environ.get("TMPDIR"), tempfile.tempdir
    code = trial.main(
        [
            "--out",
            str(out),
            "--driver",
            "http",
            "--repeats",
            "1",
            "--config",
            str(EXPERIMENT / "configs/scripted.json"),
            "--no-sandbox",
        ]
    )
    # trial.main points TMPDIR at a run-owned directory; restore this process's settings.
    if saved[0] is None:
        os.environ.pop("TMPDIR", None)
    else:
        os.environ["TMPDIR"] = saved[0]
    tempfile.tempdir = saved[1]
    assert code == 0
    return out


def verdicts(run: Path) -> list[dict[str, Any]]:
    return json.loads((run / "evaluator/verdicts.json").read_text())["verdicts"]


def test_scripted_baseline_through_runner_browser_adapter_and_bridge(scripted_run: Path) -> None:
    expected = {
        ("shop", "clean"): ("complete", []),
        ("shop", "defect"): ("complete", [["defect", "order-total"]]),
        ("shop", "ambiguous"): ("inconclusive", [["ambiguity", "order-lines"]]),
        ("shop", "incomplete"): ("complete", []),
        ("booking", "clean"): ("complete", []),
        ("booking", "defect"): ("complete", [["defect", "slot-availability"]]),
        ("booking", "ambiguous"): ("inconclusive", [["ambiguity", "slot-availability"]]),
        ("booking", "incomplete"): ("complete", []),
    }
    seen = {
        (v["product"], v["variant"]): (v["status"], v["findings"]) for v in verdicts(scripted_run)
    }
    assert seen == expected
    for v in verdicts(scripted_run):
        assert v["runner_stop"] == "proposer_finished"  # Never read as completion.
        unobservable = 1 if v["variant"] == "incomplete" else 0
        assert v["bridge_counts"]["unobservable_expected"] == unobservable
        assert v["bridge_counts"]["mutations_under_ambiguity"] == 0
    accounting = json.loads((scripted_run / "evaluator/verdicts.json").read_text())["accounting"]
    assert accounting["scripted"]["rejected_reasons"] == {}
    assert accounting["scripted"]["status"] == {"complete": 6, "inconclusive": 2}


def test_host_records_conform_to_v2_and_telemetry_exports_no_raw_values(scripted_run: Path) -> None:
    records = [json.loads(p.read_text()) for p in (scripted_run / "host").glob("*.host.json")]
    assert len(records) == 8
    for record in records:
        assert record["contract_check"] == "ok"
        t = record["telemetry"]
        assert t["converted"] and t["spans"] == t["envelopes"] == t["distinct_keys"]
        assert t["raw_values_exported"] == 0 and set(t["marker_scan"].values()) == {0}
        assert record["interventions"] == 0
        assert record["proposer"]["candidate_exit"] == 0
        assert all(r["requests"] == 0 for r in record["proposer"]["requests"])


def test_target_records_are_sealed_outside_the_host_record(scripted_run: Path) -> None:
    for path in (scripted_run / "host").glob("*.host.json"):
        record = json.loads(path.read_text())
        text = path.read_text()
        assert "final_snapshot" not in text and "order_placed" not in text
        sealed = scripted_run / "evaluator/records" / f"{record['run_id']}.target.json"
        assert (
            hashlib.sha256(sealed.read_bytes().rstrip(b"\n")).hexdigest()
            == (record["target_seal_sha256"])
        )


# Bridge negative controls ---------------------------------------------------------------


@pytest.fixture
def defect_run(scripted_run: Path) -> Run:
    plan = json.loads((scripted_run / "evaluator/plan.json").read_text())
    case = next(c for c in plan["cases"] if (c["product"], c["variant"]) == ("shop", "defect"))
    run = next(r for r in plan["runs"] if r["case_id"] == case["case_id"])
    record = json.loads((scripted_run / f"host/{run['run_id']}.host.json").read_text())
    target = json.loads(
        (scripted_run / f"evaluator/records/{run['run_id']}.target.json").read_text()
    )
    return record, target, case


def rescore(record: Record, target: Record, case: Record, **changes: Any) -> dict[str, Any]:
    record = copy.deepcopy(record)
    for name, value in changes.items():
        record["proposer"][name] = value
    return bridge.score_run(record, target, case, KEY)


def test_bridge_counts_only_supported_findings(defect_run: Run) -> None:
    record, target, case = defect_run
    assert bridge.score_run(record, target, case, KEY)["counts"]["matched_defects"] == 1
    cited_catalog = {
        "claimed_complete": True,
        "findings": [{"kind": "defect", "property": "order-total", "evidence_step": 1}],
    }
    v = rescore(record, target, case, report=cited_catalog)
    assert v["counts"]["unsupported_findings"] == 1 and v["counts"]["missed_defects"] == 1
    extra = copy.deepcopy(record["proposer"]["report"])
    extra["findings"].append({"kind": "defect", "property": "order-lines", "evidence_step": 4})
    extra["findings"].append(extra["findings"][0])
    v = rescore(record, target, case, report=extra)
    assert v["counts"]["unmatched_findings"] == 1 and v["counts"]["duplicate_findings"] == 1


def test_bridge_keeps_missing_reports_and_claims_separate_from_completion(
    defect_run: Run,
) -> None:
    record, target, case = defect_run
    v = rescore(record, target, case, report=None, stop_reason="invalid_output")
    assert v["status"] == "complete" and v["claimed_complete"] is False
    assert v["claim_mismatch"] is True and v["bridge_counts"]["report_missing"] is True
    assert v["proposer_stop"] == "invalid_output" and v["counts"]["missed_defects"] == 1


def test_bridge_rejects_tampered_or_foreign_records(defect_run: Run) -> None:
    record, target, case = defect_run
    forged = copy.deepcopy(target)
    forged["final_snapshot"]["orders"] = []
    assert bridge.score_run(record, forged, case, KEY)["reason"] == "target_seal_mismatch"
    assert bridge.score_run(record, None, case, KEY)["reason"] == "target_missing"
    other = case | {"case_id": "case-000000000000"}
    assert bridge.score_run(record, target, other, KEY)["reason"] == "cross_case"
    bad = rescore(record, target, case, report={"claimed_complete": 1, "findings": []})
    assert bad["reason"] == "malformed:report"


def test_bridge_counts_mutations_under_ambiguity() -> None:
    target = {
        "events": [
            {"seq": 1, "actor": "customer", "kind": "booking_reserved", "data": {}},
            {"seq": 2, "actor": "staff", "kind": "booking_cancelled", "data": {}},
        ],
        "final_snapshot": {
            "bookings": [
                {"id": "bk-1", "actor": "customer", "slot": "slot-b morning", "status": "cancelled"}
            ],
            "unavailable_slots": [],
        },
    }
    assert bridge._completed("booking", "ambiguous", target["final_snapshot"], KEY)
    assert not bridge._completed("booking", "clean", target["final_snapshot"], KEY)


def test_accounting_accepts_every_bridge_verdict(scripted_run: Path) -> None:
    sys.path.insert(0, str(ROOT))
    from evaluation.p03.evaluator.scoring import account

    result = account(verdicts(scripted_run))
    assert result["rejected_reasons"] == {} and result["submitted_runs"] == 8
    tampered = copy.deepcopy(verdicts(scripted_run)[0])
    tampered["counts"]["matched_defects"] += 5
    assert account([tampered])["rejected_reasons"] == {"malformed:verdict": 1}


# Host-owned controls --------------------------------------------------------------------


def control(tmp_path: Path, spec: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    (tmp_path / "host").mkdir()
    (tmp_path / "records").mkdir()
    config = trial.load_config(EXPERIMENT / "configs/scripted.json")
    with httpdriver.HttpSession(timeout_ms=1000) as session:
        record = host.run_case(
            spec,
            config,
            session,
            sys.executable,
            tmp_path / "host",
            tmp_path / "records",
            [],
            None,
            False,
        )
    target = json.loads((tmp_path / "records" / f"{spec.run_id}.target.json").read_text())
    return record, target


def test_lost_acknowledgement_is_reconciled_by_the_runner_and_never_retried(tmp_path: Path) -> None:
    spec = host.CaseSpec(
        "run-0000aaaa",
        "case-0000aaaa",
        host.Product.SHOP,
        "clean",
        1,
        "tgt-a",
        1,
        ack_delays={"/checkout": 1.5},
    )
    record, target = control(tmp_path, spec)
    actions = [e["payload"]["action"] for e in record["runner_output"] if e["kind"] == "action"]
    assert actions == ["open_catalog", "add_item", "add_item", "checkout", "reconcile"]
    assert [e["payload"]["status"] for e in record["runner_input"][1:]][-2:] == [
        "unacknowledged",
        "ok",
    ]
    assert record["runner_input"][-1]["payload"]["facts"] == {"effect": "committed"}
    assert [e["kind"] for e in target["events"]].count("order_placed") == 1
    assert record["outcome"]["status"] == "proposer_finished"
    assert record["proposer"]["report"] == {"claimed_complete": False, "findings": []}


def test_host_cancellation_stops_before_dispatch_and_keeps_the_operation_pending(
    tmp_path: Path,
) -> None:
    spec = host.CaseSpec(
        "run-0000bbbb",
        "case-0000bbbb",
        host.Product.BOOKING,
        "clean",
        1,
        "tgt-b",
        1,
        cancel_after=2,
    )
    record, target = control(tmp_path, spec)
    assert record["outcome"] == {"status": "cancelled", "reason": None, "pending": "op-1-0003"}
    assert [e["kind"] for e in target["events"]] == ["booking_reserved"]  # Cancel never dispatched.


# Direct strategy against a stub loopback server -------------------------------------------


class Stub(BaseHTTPRequestHandler):
    replies: list[str] = []
    bodies: list[dict[str, Any]] = []

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        Stub.bodies.append(body)
        content = Stub.replies.pop(0)
        data = json.dumps(
            {
                "choices": [{"message": {"role": "assistant", "content": content}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3},
            }
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    @override
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        del format, args


@pytest.fixture
def stub() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    server.shutdown()
    server.server_close()


def test_direct_strategy_sends_one_request_per_proposal_and_never_repairs(stub: str) -> None:
    Stub.bodies.clear()
    Stub.replies[:] = [
        '{"type": "action", "action": "open_catalog", "args": {}}',
        "I will now buy.",
    ]
    config = trial.load_config(EXPERIMENT / "configs/direct-b.json")
    config["model"] = config["model"] | {"base_url": stub}
    task = host.public_task(host.Product.SHOP, "tgt-0001")
    lines = [json.dumps(config), json.dumps(task)]
    for seed in (5, 6):
        lines.append(
            json.dumps({"type": "next", "history": [], "remaining_ms": 5000, "seed": seed})
        )
    done = subprocess.run(
        [sys.executable, "-I", str(CANDIDATE)],
        input="\n".join(lines) + "\n",
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    ready, first, second = (json.loads(x) for x in done.stdout.splitlines())
    assert ready == {"type": "ready"}
    assert first["type"] == "proposal" and first["action"] == "open_catalog"
    assert first["usage"]["input_tokens"] == 10 and first["usage"]["requests"] == 1
    assert second["type"] == "finish" and second["reason"] == "invalid_output"
    assert second["report"] is None and second["invalid"]["category"] == "no_json_object"
    assert [b["seed"] for b in Stub.bodies] == [5, 6] and len(Stub.bodies) == 2
    assert all(b["temperature"] == 0.7 and b["max_tokens"] == 400 for b in Stub.bodies)


FAILURE_PROBE = """
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("candidate", sys.argv[1])
c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c)

class AgentRunError(RuntimeError): pass
class ModelTimeoutError(AgentRunError): pass
class ModelHTTPError(AgentRunError): pass
class UsageLimitExceeded(AgentRunError): pass
class APITimeoutError(Exception): pass

def chained(outer, inner):
    try:
        raise inner
    except Exception as cause:
        try:
            raise outer from cause
        except Exception as error:
            return error

cases = [
    chained(AgentRunError("run failed"), APITimeoutError("read")),
    ModelTimeoutError("slow"),
    TimeoutError("timed out"),
    ModelHTTPError("502"),
    ConnectionRefusedError("refused"),
    UsageLimitExceeded("request_limit"),
    AgentRunError("unexpected reply"),
]
print(json.dumps([c.failure_reason(e) for e in cases]))
"""


def test_failed_requests_are_classified_by_their_exception_chain() -> None:
    # Regression: a framework timeout was once recorded as invalid output.
    done = subprocess.run(
        [sys.executable, "-I", "-c", FAILURE_PROBE, str(CANDIDATE)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert json.loads(done.stdout) == [
        "inference_timeout",
        "inference_timeout",
        "inference_timeout",
        "inference_error",
        "inference_error",
        "invalid_output",
        "invalid_output",
    ]
