"""#81 runner experiment: contract, scope, budget, stop and reconciliation behavior offline.

The Python implementation runs in-process and as a subprocess. Set P03_RUST_RUNNER to a built
Rust binary to also require byte-identical output from it; otherwise that comparison skips.
"""

import ast
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/p03-runner"
PYTHON_DIR = EXPERIMENT / "python"
CASES = EXPERIMENT / "cases"
EXPECTATIONS = json.loads((CASES / "expectations.json").read_text())

sys.path.insert(0, str(PYTHON_DIR))
cli = importlib.import_module("p03_runner.cli")
contract = importlib.import_module("p03_runner.contract")
domain = importlib.import_module("p03_runner.domain")
runner = importlib.import_module("p03_runner.run")
replay = importlib.import_module("p03_runner.replay")


def case_files() -> list[Path]:
    return sorted([*CASES.glob("valid/*.json"), *CASES.glob("invalid/*.json")])


def lines(output: str) -> list[dict[str, Any]]:
    assert output.endswith("\n")
    return [json.loads(line) for line in output.splitlines()]


def test_every_case_file_has_one_independent_expectation() -> None:
    names = {(path.parent.name, path.stem) for path in case_files()}
    expected = {(group, name) for group in ("valid", "invalid") for name in EXPECTATIONS[group]}
    assert names == expected


@pytest.mark.parametrize("path", case_files(), ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_case_matches_expectation(path: Path) -> None:
    code, output = cli.process(path.read_bytes())
    records = lines(output)
    if path.parent.name == "invalid":
        assert code == 2
        assert records == [{"error": EXPECTATIONS["invalid"][path.stem]}]
        return
    assert code == 0
    outcome = records[-1]
    assert outcome["kind"] == "outcome"
    assert outcome["payload"] == EXPECTATIONS["valid"][path.stem]
    task = json.loads(path.read_text())[0]
    steps = []
    for record in records:
        assert set(record) == {*contract.ENVELOPE_FIELDS, "payload"}
        for field in ("schema_version", "run_id", "case_id", "product", "attempt"):
            assert record[field] == task[field]
        steps.append(record["step"])
    # Each action is followed by its decision at the same step; the outcome closes the run.
    body = records[:-1]
    assert [r["kind"] for r in body] == ["action", "decision"] * (len(body) // 2)
    assert steps == sorted(steps) and outcome["step"] == steps[-2] + 1
    assert output == "".join(
        json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n" for r in records
    )


def test_lost_acknowledgement_is_reconciled_not_retried() -> None:
    _, output = cli.process((CASES / "valid/shop-lost-ack-committed.json").read_bytes())
    actions = [r["payload"] for r in lines(output) if r["kind"] == "action"]
    assert [a["action"] for a in actions] == [
        "open_catalog",
        "add_item",
        "checkout",
        "reconcile",
        "read_inventory",
    ]
    assert actions[3]["args"] == {"operation_id": "op-1-0003"}
    assert actions[3]["effect"] == "read"
    assert sum(a["action"] == "checkout" for a in actions) == 1


def test_denied_action_is_recorded_and_never_executed() -> None:
    _, output = cli.process((CASES / "valid/shop-not-permitted.json").read_bytes())
    records = lines(output)
    assert records[-3]["payload"]["action"] == "checkout"
    assert records[-2]["payload"] == {
        "actions_remaining": 28,
        "reason": "not_permitted",
        "verdict": "denied",
    }
    assert records[-1]["payload"]["unused_observations"] == 2


def test_oversized_input_is_rejected_before_parsing() -> None:
    data = b" " * (contract.MAX_INPUT_BYTES + 1)
    assert cli.process(data) == (2, '{"error":{"code":"too_large","field":null,"index":null}}\n')
    base = (CASES / "valid/shop-complete.json").read_bytes()
    padded = base + b" " * (contract.MAX_INPUT_BYTES - len(base))
    assert cli.process(padded)[0] == 0


class Recording:
    """A target that counts executions, used to show denied actions never reach it."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def execute(self, step: int, proposal: object, operation_id: str) -> object:
        self.calls.append(operation_id)
        return domain.Observation(domain.Status.OK, 1, {})

    def unused(self) -> int:
        return 0


class Fixed:
    def __init__(self, *proposals: object) -> None:
        self.proposals = list(proposals)

    def propose(self, task: object, completed: int, last: object) -> object:
        return self.proposals[completed] if completed < len(self.proposals) else None


TASK = domain.Task(
    domain.Product.SHOP,
    domain.Goal.PURCHASE,
    "shop-a",
    ("open_catalog", "add_item"),
    3,
    1000,
)


@pytest.mark.parametrize(
    ("proposal", "reason"),
    [
        (domain.Proposal("open_catalog", "shop-b", {}), "out_of_scope"),
        (domain.Proposal("refund", "shop-a", {}), "unknown_action"),
        (domain.Proposal("checkout", "shop-a", {}), "not_permitted"),
        (domain.Proposal("reconcile", "shop-a", {"operation_id": "op-1-0001"}), "not_permitted"),
    ],
)
def test_tool_host_rejects_out_of_bounds_proposals(proposal: object, reason: str) -> None:
    target = Recording()
    events = runner.run(TASK, Fixed(proposal), target, 1)
    assert target.calls == []
    assert events[1].denial == reason
    assert events[-1].stop == "denied"


def test_action_budget_stops_an_unbounded_proposer() -> None:
    target = Recording()
    endless = domain.Proposal("open_catalog", "shop-a", {})
    events = runner.run(TASK, Fixed(*[endless] * 50), target, 1)
    assert len(target.calls) == TASK.max_actions
    assert events[-1].stop == "budget_exhausted"
    assert events[-1].reason == "action_budget"


def test_replay_target_has_no_state_beyond_recorded_steps() -> None:
    observation = domain.Observation(domain.Status.OK, 1, {})
    target = replay.ReplayTarget({1: observation, 3: observation})
    proposal = domain.Proposal("open_catalog", "shop-a", {})
    assert target.execute(2, proposal, "op-1-0002") is None
    assert target.execute(1, proposal, "op-1-0001") is observation
    assert target.unused() == 1


def test_experiment_imports_only_the_standard_library() -> None:
    allowed = set(sys.stdlib_module_names) | {"p03_runner"}
    for path in PYTHON_DIR.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module is not None:
                names = [node.module]
            else:
                continue
            for name in names:
                assert name.split(".")[0] in allowed, f"{path.name} imports {name}"


def run_cli(binary: list[str], *args: str) -> tuple[int, str]:
    result = subprocess.run([*binary, *args], capture_output=True, timeout=30, check=False)
    return result.returncode, result.stdout.decode()


PYTHON_CLI = [sys.executable, "-E", "-s", str(PYTHON_DIR / "run_replay.py")]


def test_cli_usage_and_repeat() -> None:
    assert run_cli(PYTHON_CLI)[0] == 64
    assert run_cli(PYTHON_CLI, "--repeat", "0", "x.json")[0] == 64
    case = str(CASES / "valid/booking-complete.json")
    once = run_cli(PYTHON_CLI, case)
    assert once[0] == 0 and run_cli(PYTHON_CLI, "--repeat", "3", case) == once


RUST = os.environ.get("P03_RUST_RUNNER", "")


@pytest.mark.skipif(RUST == "", reason="P03_RUST_RUNNER is not set to a built Rust runner")
@pytest.mark.parametrize("path", case_files(), ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_rust_output_is_byte_identical(path: Path) -> None:
    assert run_cli([RUST], str(path)) == run_cli(PYTHON_CLI, str(path))
