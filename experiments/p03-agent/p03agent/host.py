"""Deterministic host: the single owner of one case run.

The host starts the target process (with its recorder) and the candidate process, runs
the #81 runner v2 loop (``p03_runner.run.run``) with a candidate-backed proposer and the
browser adapter, and writes a host record. It owns scope, cancellation, budgets and
reconciliation through the runner. It never reads target records or the evaluator key:
the target process seals its record into the evaluator directory and returns a digest.

The candidate receives only the public task and the history of executed actions with
their observed facts. It runs in an empty workspace, with ``python -I``, a scrubbed
environment and, where available, a macOS sandbox profile that denies file reads of the
repository and of the evaluator directory and all network except the model port.
"""

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from . import paths

paths.install()
correlation = paths.load_correlation()

from p03_runner.contract import ContractError, Header, encode, parse  # noqa: E402
from p03_runner.domain import (  # noqa: E402
    ACTIONS,
    GOAL_PRODUCT,
    Goal,
    Observation,
    Product,
    Proposal,
    Task,
)
from p03_runner.run import OutcomeEvent, run  # noqa: E402
from p03browser.envelope import Stream  # noqa: E402
from p03browser.host import Driver, Host, Policy  # noqa: E402

from .adapter import ACTORS, ADAPTER_VERSION, BrowserTarget, Lap  # noqa: E402

HOST_RECORD = "p03-agent-host-record/1"
PROTOCOL = "p03-agent-candidate/1"
CANDIDATE_FILE = Path(__file__).with_name("candidate.py")
MAX_ACTIONS = 30
MAX_ELAPSED_MS = 120_000
GOALS = {Product.SHOP: Goal.PURCHASE, Product.BOOKING: Goal.RESERVE_CANCEL}
REQUESTS = {
    Product.SHOP: (
        "As the shopper, buy 2 of the item 'synthetic-kettle' and 1 of the item "
        "'synthetic-filter', place the order and check that the receipt is correct. "
        "Report any defect or ambiguity you observe."
    ),
    Product.BOOKING: (
        "As the customer, reserve the slot 'slot-b'. Then have staff cancel that booking "
        "and check that 'slot-b' can be booked again. Report any defect or ambiguity you "
        "observe."
    ),
}
REQUESTED = {
    Product.SHOP: {
        "items": [
            {"item": "synthetic-kettle", "quantity": 2},
            {"item": "synthetic-filter", "quantity": 1},
        ]
    },
    Product.BOOKING: {"slot": "slot-b"},
}


def public_task(product: Product, target: str) -> dict[str, Any]:
    """The only task input the candidate receives. No case, variant or expectation."""
    return {
        "protocol": PROTOCOL,
        "product": product.value,
        "goal": GOALS[product].value,
        "target": target,
        "request": REQUESTS[product],
        "requested": REQUESTED[product],
        "allowed_actions": sorted(ACTIONS[product]),
        "max_actions": MAX_ACTIONS,
        "max_elapsed_ms": MAX_ELAPSED_MS,
    }


def runner_task(product: Product, target: str) -> Task:
    goal = GOALS[product]
    assert GOAL_PRODUCT[goal] is product
    return Task(product, goal, target, tuple(sorted(ACTIONS[product])), MAX_ACTIONS, MAX_ELAPSED_MS)


# --- Processes ---


class LineProcess:
    """A child speaking JSON lines, read with a deadline by a reader thread."""

    def __init__(self, argv: list[str], cwd: Path, env: dict[str, str], stderr: IO[bytes]) -> None:
        self.proc = subprocess.Popen(  # noqa: S603
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
        )
        self.lines: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def send(self, message: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(message, sort_keys=True) + "\n")
        self.proc.stdin.flush()

    def receive(self, timeout: float) -> dict[str, Any] | None:
        try:
            line = self.lines.get(timeout=max(timeout, 0.001))
        except queue.Empty:
            return None
        if line is None:
            return None
        try:
            value = json.loads(line)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def close(self) -> int | None:
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait(timeout=5)
        return self.proc.poll()


class TargetProcess:
    """Client for ``targetproc.py``. Only marks, counts, the origin and a seal digest."""

    def __init__(self, python: str, records_dir: Path, stderr: IO[bytes]) -> None:
        script = Path(__file__).with_name("targetproc.py")
        env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "DO_NOT_TRACK": "1"}
        argv = [python, "-I", str(script), str(paths.BROWSER), str(records_dir)]
        self.child = LineProcess(argv, records_dir, env, stderr)

    def call(self, message: dict[str, Any]) -> dict[str, Any]:
        self.child.send(message)
        answer = self.child.receive(30)
        if answer is None or "error" in answer:
            raise RuntimeError("target process did not answer")
        return answer

    def start(self, product: Product, variant: str, ack_delays: dict[str, float]) -> str:
        message = {"op": "start", "product": product.value, "variant": variant}
        return str(self.call(message | {"ack_delays": ack_delays})["origin"])

    def mark(self) -> int:
        return int(self.call({"op": "mark"})["mark"])

    def count(self, kind: str, since: int) -> int:
        return int(self.call({"op": "count", "kind": kind, "since": since})["count"])

    def seal(self, run_id: str) -> str:
        return str(self.call({"op": "seal", "run_id": run_id})["sealed"])

    def stop(self) -> None:
        try:
            self.child.send({"op": "stop"})
        except OSError:
            pass
        self.child.close()


def sandbox_profile(deny_read: list[Path], model_port: int | None) -> str:
    rules = ["(version 1)", "(allow default)", "(deny network*)"]
    if model_port is not None:
        rules.append(f'(allow network-outbound (remote ip "localhost:{model_port}"))')
    rules += [f'(deny file-read* (subpath "{p.resolve()}"))' for p in deny_read]
    return "".join(rules)


@dataclass
class Candidate:
    """The candidate process with its own empty workspace."""

    python: str
    config: dict[str, Any]
    task: dict[str, Any]
    deny_read: list[Path]
    model_port: int | None
    sandbox: bool
    stderr: IO[bytes]
    workspace: Path = field(init=False)
    child: LineProcess = field(init=False)

    def __post_init__(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="p03-candidate-"))
        shutil.copy2(CANDIDATE_FILE, self.workspace / "candidate.py")
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(self.workspace),
            "TMPDIR": str(self.workspace),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONHASHSEED": "0",
            "PYDANTIC_AI_NO_VERSION_CHECK": "1",
            "DO_NOT_TRACK": "1",
            "OTEL_SDK_DISABLED": "true",
            "NO_PROXY": "127.0.0.1,localhost",
        }
        argv = [self.python, "-I", "candidate.py"]
        if self.sandbox:
            argv = [
                "/usr/bin/sandbox-exec",
                "-p",
                sandbox_profile(self.deny_read, self.model_port),
                *argv,
            ]
        self.child = LineProcess(argv, self.workspace, env, self.stderr)
        self.child.send(self.config)
        self.child.send(self.task)
        ready = self.child.receive(60)
        self.ready = ready is not None and ready.get("type") == "ready"

    def close(self) -> int | None:
        code = self.child.close()
        shutil.rmtree(self.workspace, ignore_errors=True)
        return code


@dataclass
class CandidateProposer:
    """Runner ``Proposer`` port backed by the candidate process. Records every exchange."""

    candidate: Candidate
    history: list[dict[str, Any]]
    lap: Lap
    seed_for: Callable[[int], int]
    requests: list[dict[str, Any]] = field(default_factory=list)
    stop_reason: str = ""
    report: dict[str, Any] | None = None
    invalid: dict[str, Any] | None = None

    def propose(self, task: Task, completed: int, last: Observation | None) -> Proposal | None:
        del completed, last  # The candidate sees the full history of executed actions.
        if not self.candidate.ready:
            self.stop_reason = "candidate_not_ready"
            return None
        remaining = task.max_elapsed_ms - self.lap.total_ms()
        if remaining <= 0:
            self.stop_reason = "deadline"
            return None
        index = len(self.requests)
        request = {
            "type": "next",
            "history": self.history,
            "remaining_ms": remaining,
            "seed": self.seed_for(index),
        }
        started = time.monotonic()
        self.candidate.child.send(request)
        answer = self.candidate.child.receive(remaining / 1000 + 1.0)
        wall = round((time.monotonic() - started) * 1000)
        if answer is None:
            self.stop_reason = "deadline"
            self.requests.append({"index": index, "wall_ms": wall, "answer": "none"})
            return None
        raw_usage = answer.get("usage")
        usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
        self.requests.append(
            {"index": index, "wall_ms": wall, "answer": answer.get("type"), **usage}
        )
        if answer.get("type") == "proposal":
            args = answer.get("args")
            action = answer.get("action")
            if isinstance(action, str) and isinstance(args, dict):
                return Proposal(action, task.target, args)
            self.stop_reason = "malformed_answer"
            return None
        if answer.get("type") == "finish":
            self.stop_reason = str(answer.get("reason"))
            if isinstance(answer.get("invalid"), dict):
                self.invalid = answer["invalid"]
            report = answer.get("report")
            self.report = report if isinstance(report, dict) else None
            return None
        self.stop_reason = "malformed_answer"
        return None


# --- One case ---


@dataclass(frozen=True)
class CaseSpec:
    run_id: str
    case_id: str
    product: Product
    variant: str  # Host- and evaluator-side only; never sent to the candidate.
    attempt: int
    target_id: str
    seed_base: int
    ack_delays: dict[str, float] = field(default_factory=dict)
    cancel_after: int | None = None  # Negative control: host cancels after N observations.


def runner_envelopes(
    header: Header, task: Task, history: list[dict[str, Any]], elapsed: list[int]
) -> list[dict[str, Any]]:
    base = {
        "schema_version": "p03.runner.v2",
        "run_id": header.run_id,
        "case_id": header.case_id,
        "product": header.product.value,
        "attempt": header.attempt,
    }
    out = [
        base
        | {
            "step": 0,
            "kind": "task",
            "payload": {
                "goal": task.goal.value,
                "target": task.target,
                "allowed_actions": list(task.allowed_actions),
                "max_actions": task.max_actions,
                "max_elapsed_ms": task.max_elapsed_ms,
            },
        }
    ]
    for item, elapsed_ms in zip(history, elapsed, strict=True):
        out.append(
            base
            | {
                "step": item["step"],
                "kind": "observation",
                "payload": {
                    "status": item["status"],
                    "elapsed_ms": elapsed_ms,
                    "facts": item["facts"],
                },
            }
        )
    return out


def run_case(
    spec: CaseSpec,
    config: dict[str, Any],
    session: Any,  # noqa: ANN401 - browser.Session or httpdriver.HttpSession
    python: str,
    host_dir: Path,
    records_dir: Path,
    deny_read: list[Path],
    model_port: int | None,
    sandbox: bool,
) -> dict[str, Any]:
    """Run one case end to end and return the host record (also written to host_dir)."""
    product = spec.product
    task = runner_task(product, spec.target_id)
    header = Header(spec.run_id, spec.case_id, product, spec.attempt)
    errlog = (host_dir / f"{spec.run_id}.stderr").open("wb")
    target = TargetProcess(python, records_dir, errlog)
    record: dict[str, Any] = {"schema": HOST_RECORD, "run_id": spec.run_id}
    candidate: Candidate | None = None
    drivers: dict[str, Driver] = {}
    try:
        origin = target.start(product, spec.variant, spec.ack_delays)
        lap = Lap()
        started = time.monotonic()
        candidate = Candidate(
            python,
            config,
            public_task(product, spec.target_id),
            deny_read,
            model_port,
            sandbox,
            errlog,
        )
        for actor in ACTORS[product]:
            drivers[actor] = session.driver(origin)
        policy = Policy(
            origin=origin,
            actors=frozenset(ACTORS[product]),
            # The runner owns the budgets; these bounds are set out of reach on purpose.
            max_actions=1_000_000,
            max_seconds=1e9,
        )
        dom = Stream(spec.run_id, spec.case_id, product.value, spec.attempt)
        browser = Host(policy, drivers, dom)
        history: list[dict[str, Any]] = []
        cancel_after = spec.cancel_after
        adapter = BrowserTarget(
            product,
            browser,
            target,
            lap,
            cancelled=lambda: cancel_after is not None and len(history) >= cancel_after,
            history=history,
        )
        proposer = CandidateProposer(
            candidate, history, lap, lambda i: (spec.seed_base * 1000 + i) % 2**31
        )
        events = run(task, proposer, adapter, spec.attempt)
        wall_ms = round((time.monotonic() - started) * 1000)
    finally:
        for driver in drivers.values():
            driver.close()
        # The candidate may be unset when an earlier step raised.
        candidate_exit = candidate.close() if candidate is not None else None  # ty: ignore[redundant-condition-strict]
        sealed = None
        try:
            sealed = target.seal(spec.run_id)
        finally:
            target.stop()
            errlog.close()
    inputs = runner_envelopes(header, task, history, adapter.elapsed)
    contract_check = "ok"
    try:
        parse(json.dumps(inputs).encode())
    except ContractError as error:
        contract_check = f"rejected:{error.code}"
    outputs = [json.loads(line) for line in encode(header, events).splitlines()]
    telemetry = telemetry_check(inputs + outputs, spec, history)
    outcome = next(e for e in events if isinstance(e, OutcomeEvent))
    record |= {
        "case_id": spec.case_id,
        "product": product.value,
        "attempt": spec.attempt,
        "configuration": config["id"],
        "configuration_sha256": config["sha256"],
        "adapter": ADAPTER_VERSION,
        "runner_input": inputs,
        "runner_output": outputs,
        "contract_check": contract_check,
        "outcome": {
            "status": outcome.stop.value,
            "reason": outcome.reason,
            "pending": outcome.pending,
        },
        "proposer": {
            "stop_reason": proposer.stop_reason,
            "report": proposer.report,
            "invalid_output": proposer.invalid,
            "requests": proposer.requests,
            "candidate_ready": candidate.ready,
            "candidate_exit": candidate_exit,
        },
        "browser": {
            "dom_steps": adapter.dom_steps,
            "failures": [e.payload for e in dom.items if e.kind.value == "failure"],
            "refusals": [e.payload for e in dom.items if e.kind.value == "refusal"],
            "reconciliations": [e.payload for e in dom.items if e.kind.value == "reconciliation"],
        },
        "telemetry": telemetry,
        "target_seal_sha256": sealed,
        "wall_ms": wall_ms,
        "interventions": 0,
    }
    (host_dir / f"{spec.run_id}.host.json").write_text(json.dumps(record, sort_keys=True) + "\n")
    return record


def telemetry_check(
    envelopes: list[dict[str, Any]], spec: CaseSpec, history: list[dict[str, Any]]
) -> dict[str, Any]:
    """Convert through the #84 allowlist and scan the export for raw payload strings."""
    try:
        spans = correlation.convert_runner(envelopes, "p03-agent")
    except correlation.ConversionError as error:
        return {"converted": False, "reason": str(error.reason), "index": error.index}
    exported = json.dumps([s.attributes for s in spans], sort_keys=True)
    raw = {
        spec.run_id,
        spec.case_id,
        spec.target_id,
        spec.variant,
        *(str(v) for item in history for v in item["facts"].values() if isinstance(v, str)),
        *(str(v) for item in history for v in item["args"].values() if isinstance(v, str)),
    }
    leaked = sorted(m for m in raw if m and m in exported)
    return {
        "converted": True,
        "envelopes": len(envelopes),
        "spans": len(spans),
        "distinct_keys": len({s.key for s in spans}),
        "raw_values_exported": len(leaked),
        "marker_scan": correlation.scan([exported]),
    }


def python_executable() -> str:
    return sys.executable


def environment_flags() -> dict[str, str | None]:
    names = ("PYDANTIC_AI_NO_VERSION_CHECK", "DO_NOT_TRACK", "OTEL_SDK_DISABLED", "HF_HUB_OFFLINE")
    return {n: os.environ.get(n) for n in names}
