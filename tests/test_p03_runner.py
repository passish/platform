"""#81 runner experiment: contract, scope, budget, stop and reconciliation behavior offline.

The Python implementation runs in-process and as a subprocess. Set P03_RUST_RUNNER to a built
Rust binary to also require byte-identical output from it; otherwise that comparison skips.
"""

import ast
import importlib
import json
import os
import select
import subprocess
import sys
import time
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


RUST = os.environ.get("P03_RUST_RUNNER", "")


PYTHON_CLI = [sys.executable, "-E", "-s", str(PYTHON_DIR / "run_replay.py")]


def test_cli_usage_and_repeat() -> None:
    assert run_cli(PYTHON_CLI)[0] == 64
    assert run_cli(PYTHON_CLI, "--repeat", "0", "x.json")[0] == 64
    case = str(CASES / "valid/booking-complete.json")
    once = run_cli(PYTHON_CLI, case)
    assert once[0] == 0 and run_cli(PYTHON_CLI, "--repeat", "3", case) == once


@pytest.mark.skipif(RUST == "", reason="P03_RUST_RUNNER is not set to a built Rust runner")
@pytest.mark.parametrize("path", case_files(), ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_rust_output_is_byte_identical(path: Path) -> None:
    assert run_cli([RUST], str(path)) == run_cli(PYTHON_CLI, str(path))


def test_proposer_finishing_is_not_target_completion() -> None:
    assert "completed" not in {stop.value for stop in domain.Stop}
    _, output = cli.process((CASES / "valid/shop-complete.json").read_bytes())
    outcome = lines(output)[-1]["payload"]
    # The runner reports what it did; target completion is judged independently (BC09).
    assert outcome["status"] == "proposer_finished"
    assert set(outcome) == set(EXPECTATIONS["valid"]["shop-complete"])


@pytest.mark.parametrize(
    "document",
    [
        b'[{"a": 1, "a": 1}]',
        b'[{"a": {"b": 1, "b": 2}}]',
        b'[{"a": [{"b": 1, "\\u0062": 1}]}]',
        b'[{"a": 1, "a": 2, "c": }]',
    ],
)
def test_duplicate_keys_are_a_document_error_at_any_depth(document: bytes) -> None:
    assert cli.process(document) == (2, '{"error":{"code":"json","field":null,"index":null}}\n')


def test_distinct_keys_differing_only_in_case_are_not_duplicates() -> None:
    data = json.loads((CASES / "valid/shop-complete.json").read_text())
    data[1]["Step"] = 1
    code, output = cli.process(json.dumps(data).encode())
    assert (code, lines(output)[0]["error"]["code"]) == (2, "unknown_field")


def runners() -> list[list[str]]:
    return [PYTHON_CLI, *([[RUST]] if RUST else [])]


def runner_id(binary: list[str]) -> str:
    return "rust" if len(binary) == 1 else "python"


@pytest.mark.parametrize("binary", runners(), ids=runner_id)
def test_cli_rejects_a_sparse_oversized_file(binary: list[str], tmp_path: Path) -> None:
    sparse = tmp_path / "sparse.json"
    with sparse.open("wb") as handle:
        handle.truncate(1 << 30)
    assert run_cli(binary, str(sparse)) == (2, TOO_LARGE)


TOO_LARGE = '{"error":{"code":"too_large","field":null,"index":null}}\n'
LIMIT = contract.MAX_INPUT_BYTES + 1


def feed_fifo(command: list[str], fifo: Path, timeout: float) -> tuple[int | None, str, int]:
    """Serve exactly LIMIT bytes through an owned FIFO whose write end stays open.

    A reader that stops at LIMIT exits; one that reads to end of file waits forever, because
    no end of file arrives while the write end is open, and is killed at the timeout. Returns
    the exit code (None when killed), stdout and the number of bytes the child consumed.
    """
    os.mkfifo(fifo, 0o600)
    try:
        # O_RDWR opens without waiting for a reader and keeps the write end open throughout.
        fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
        try:
            return _serve(command, fifo, fd, timeout)
        finally:
            os.close(fd)
    finally:
        fifo.unlink(missing_ok=True)


def _serve(command: list[str], fifo: Path, fd: int, timeout: float) -> tuple[int | None, str, int]:
    process = subprocess.Popen(
        [*command, str(fifo)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    try:
        data, sent = memoryview(b" " * LIMIT), 0
        deadline = time.monotonic() + timeout
        while process.poll() is None and time.monotonic() < deadline:
            if sent < LIMIT and select.select([], [fd], [], 0.02)[1]:
                try:
                    sent += os.write(fd, data[sent:])
                except BlockingIOError:
                    pass
            else:
                time.sleep(0.01)
        code = process.poll()
        if code is None:
            process.kill()
            process.wait(timeout=10)
        stdout = process.communicate(timeout=10)[0].decode()
        unread = 0  # bytes still in the pipe were not consumed by the child
        while True:
            try:
                chunk = os.read(fd, 1 << 16)
            except BlockingIOError:
                break
            if not chunk:
                break
            unread += len(chunk)
        return code, stdout, sent - unread
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=10)


@pytest.mark.parametrize("binary", runners(), ids=runner_id)
def test_cli_stops_reading_one_byte_past_the_limit(binary: list[str], tmp_path: Path) -> None:
    assert feed_fifo(binary, tmp_path / "input.fifo", timeout=10) == (2, TOO_LARGE, LIMIT)


def test_fifo_harness_catches_an_unbounded_read(tmp_path: Path) -> None:
    # Mutant: read(MAX_INPUT_BYTES + 1) becomes read(-1), which reads to end of file.
    mutant = [
        sys.executable,
        "-E",
        "-s",
        "-c",
        "import sys; sys.path.insert(0, sys.argv[1]); import p03_runner.cli as cli; "
        "cli.MAX_INPUT_BYTES = -2; raise SystemExit(cli.main(sys.argv[2:]))",
        str(PYTHON_DIR),
    ]
    code, stdout, consumed = feed_fifo(mutant, tmp_path / "input.fifo", timeout=1.5)
    assert (code, stdout, consumed) == (None, "", LIMIT)
    assert not (tmp_path / "input.fifo").exists()


@pytest.mark.parametrize("binary", runners(), ids=runner_id)
def test_cli_exit_codes_for_usage_and_unreadable_input(binary: list[str], tmp_path: Path) -> None:
    assert run_cli(binary) == (64, "")
    assert run_cli(binary, "--repeat", "0", "x.json") == (64, "")
    assert run_cli(binary, str(tmp_path / "missing.json")) == (66, "")
