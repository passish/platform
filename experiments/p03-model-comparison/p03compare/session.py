"""Guarded staged session: gate, temporary server, #85 preflight, #85 trial, summary.

    python -m p03compare.session --private DIR --model-dir DIR --serve-python PY \\
        --agent-python PY --thresholds FILE [--stop-after STAGE]

One owner for every process it starts. A watchdog samples host memory from before the
server starts until it is stopped, and on the first stop rule it terminates the current
stage's process group and the server. A stopped stage is recorded and nothing is rerun.
The #85 preflight, trial and summary run unchanged from `experiments/p03-agent` with the
paired-instruction arguments of the 9B trial. Everything is written under `--private`.
"""

import argparse
import contextlib
import hashlib
import json
import os
import signal
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

from . import memory

REPO = Path(__file__).resolve().parents[3]
AGENT = REPO / "experiments" / "p03-agent"
STAGES = ("gate", "load", "preflight", "trial", "summary")
SERVER_FLAGS = (
    "--max-tokens",
    "512",
    "--chat-template-args",
    '{"enable_thinking":false}',
    "--prompt-cache-size",
    "1",
    "--allowed-origins",
    "http://127.0.0.1",
)
# The 9B paired trial's arguments, unchanged; only the label and output differ.
TRIAL_ARGS = (
    "--driver",
    "playwright",
    "--repeats",
    "3",
    "--config",
    "configs/scripted.json",
    "--config",
    "configs/pydantic-ai-a.json",
    "--config",
    "configs/pydantic-ai-b.json",
)


def server_profile(port: int) -> str:
    """Same profile as the 9B server: all network denied except its own loopback port."""
    return (
        "(version 1)(allow default)(deny network*)"
        f'(allow network-bind (local ip "localhost:{port}"))'
        f'(allow network-inbound (local ip "localhost:{port}"))'
    )


def server_argv(serve_python: str, model_dir: Path, port: int) -> list[str]:
    return [
        "/usr/bin/sandbox-exec",
        "-p",
        server_profile(port),
        serve_python,
        "-I",
        "-m",
        "mlx_lm",
        "server",
        "--model",
        str(model_dir),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        *SERVER_FLAGS,
    ]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Watchdog(threading.Thread):
    """Samples on an interval; on a stop rule, terminates every registered process group.

    A failure to sample or to log is itself a stop (`monitor_failure`): the run is no
    longer guarded, so the workload ends. Process groups are signalled only while their
    leader is unreaped, under one lock with reaping, so a reused PID is never signalled.
    """

    def __init__(
        self,
        thresholds: dict[str, Any],
        log: IO[str],
        sampler: Callable[[set[int], float], memory.Sample] | None = None,
    ) -> None:
        super().__init__(daemon=True)
        self.thresholds = thresholds
        self.sampler = sampler or memory.sample
        self.log = log
        self.own: set[int] = set()
        self.processes: dict[int, subprocess.Popen[Any]] = {}
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.stopped = threading.Event()
        self.stage = "gate"
        self.reason: str | None = None
        self.stop_stage: str | None = None
        self.failure: str | None = None
        self.samples = 0
        self.max_own_mib = 0.0
        self.baseline = self.take()
        self.monitor = memory.Monitor(self.baseline, thresholds)
        self.min_reclaimable = self.baseline.reclaimable_gib

    def take(self) -> memory.Sample:
        with self.lock:
            own = set(self.own)
            stage = self.stage
        s = self.sampler(own, self.thresholds["monitor"]["foreign_inference_rss_mib"])
        self.log.write(json.dumps({"stage": stage, **s.public()}) + "\n")
        self.log.flush()
        return s

    def set_stage(self, name: str) -> None:
        with self.lock:
            self.stage = name

    def _signal(self, pid: int, sig: signal.Signals) -> None:
        """Caller holds the lock; the group's leader is registered and unreaped."""
        if pid in self.processes:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, sig)

    def register(self, process: subprocess.Popen[Any], *, own: bool) -> bool:
        """Track a process started with a new session (pgid == pid). False if stopped."""
        with self.lock:
            self.processes[process.pid] = process
            if own:
                self.own.add(process.pid)
            if self.reason is not None:  # A stop raced the start: end it at once.
                self._signal(process.pid, signal.SIGTERM)
                return False
        return True

    def trip(self, reason: str) -> None:
        with self.lock:
            if self.reason is None:
                self.reason, self.stop_stage = reason, self.stage
            for pid in sorted(self.processes):
                self._signal(pid, signal.SIGTERM)
        self.stopped.set()

    def exited(self, process: subprocess.Popen[Any]) -> bool:
        """Whether the leader exited, without reaping it."""
        with self.lock:
            return self._exited(process)

    @staticmethod
    def _exited(process: subprocess.Popen[Any]) -> bool:
        if process.returncode is not None:
            return True
        try:
            flags = os.WEXITED | os.WNOHANG | os.WNOWAIT
            return os.waitid(os.P_PID, process.pid, flags) is not None
        except ChildProcessError:
            return True

    def wait(self, process: subprocess.Popen[Any], timeout_s: float) -> int:
        """Wait for the leader; on exit, kill stragglers in its group, then reap it."""
        deadline = time.monotonic() + timeout_s
        while True:
            with self.lock:
                if self._exited(process):
                    self._signal(process.pid, signal.SIGKILL)
                    code = process.wait()
                    self.processes.pop(process.pid, None)
                    self.own.discard(process.pid)
                    return code
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(process.args, timeout_s)
            time.sleep(0.02)

    def terminate(self, process: subprocess.Popen[Any], grace_s: float) -> int:
        """TERM the group, then KILL it after the grace period; always reaps."""
        with self.lock:
            self._signal(process.pid, signal.SIGTERM)
        try:
            return self.wait(process, grace_s)
        except subprocess.TimeoutExpired:
            with self.lock:
                self._signal(process.pid, signal.SIGKILL)
            return self.wait(process, 30)

    def run(self) -> None:
        interval = self.thresholds["monitor"]["interval_s"]
        try:
            while not self.done.wait(interval):
                s = self.take()
                self.samples += 1
                self.min_reclaimable = min(self.min_reclaimable, s.reclaimable_gib)
                self.max_own_mib = max(self.max_own_mib, s.own_footprint_mib or 0.0)
                reason = self.monitor.feed(s)
                if reason:
                    self.trip(reason)
                    return
        except Exception as error:  # noqa: BLE001 - an unguarded run must stop.
            self.failure = type(error).__name__
            self.trip("monitor_failure")

    def summary(self) -> dict[str, Any]:
        return {
            "stop_reason": self.reason,
            "stop_stage": self.stop_stage,
            "monitor_failure": self.failure,
            "samples": self.samples,
            "baseline": self.baseline.public(),
            "peak_pressure_level": self.monitor.peak["pressure_level"],
            "peak_swap_growth_mib": round(self.monitor.peak["swap_growth_mib"], 1),
            "min_reclaimable_gib": round(self.min_reclaimable, 2),
            "max_server_footprint_mib": round(self.max_own_mib),
        }


def run_stage(
    dog: Watchdog, name: str, argv: list[str], env: dict[str, str], log: Path, timeout_s: float
) -> dict[str, Any]:
    """Run one stage under the guard. A stop at any time, even before it starts, fails it."""
    dog.set_stage(name)
    started = time.monotonic()
    if dog.reason is not None:  # Stopped between stages: never start the next one.
        return {"stage": name, "status": f"guard_stop:{dog.reason}", "seconds": 0.0}
    with log.open("w") as out:
        try:
            process = subprocess.Popen(  # noqa: S603
                argv,
                cwd=AGENT,
                env=env,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as error:
            return {"stage": name, "status": f"start_failed:{type(error).__name__}", "seconds": 0.0}
        try:
            dog.register(process, own=False)
            code = dog.wait(process, timeout_s)
            status = "ok" if code == 0 else f"exit:{code}"
        except subprocess.TimeoutExpired:
            dog.terminate(process, 30)
            status = "timeout"
        finally:
            if process.returncode is None:  # Any other exception: leave nothing running.
                dog.terminate(process, 30)
    if dog.reason is not None:
        status = f"guard_stop:{dog.reason}"
    return {"stage": name, "status": status, "seconds": round(time.monotonic() - started, 1)}


def wait_for_port(port: int, process: subprocess.Popen[Any], dog: Watchdog, limit_s: float) -> str:
    deadline = time.monotonic() + limit_s
    while time.monotonic() < deadline:
        if dog.reason:
            return f"guard_stop:{dog.reason}"
        if dog.exited(process):
            return "server_exit"
        with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), 1):
            return "ok"
        time.sleep(1)
    return "timeout"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--serve-python", required=True)
    parser.add_argument("--agent-python", required=True)
    parser.add_argument("--browsers", type=Path, required=True)
    parser.add_argument("--thresholds", type=Path, required=True)
    parser.add_argument("--weights-gib", type=float, required=True)
    parser.add_argument("--working-set-gib", type=float, required=True)
    parser.add_argument("--stop-after", choices=STAGES, default="summary")
    parser.add_argument("--label", default="paired-instructions-35b")
    args = parser.parse_args(argv)
    thresholds = memory.load_thresholds(args.thresholds)
    out: Path = args.private / "session"
    out.mkdir(parents=True, exist_ok=False)
    samples = (out / "samples.jsonl").open("w")
    record: dict[str, Any] = {
        "schema": "p03-model-comparison-session/1",
        "date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "thresholds_sha256": sha256(args.thresholds),
        "stages": [],
    }
    try:
        dog = Watchdog(thresholds, samples)
    except Exception as error:  # noqa: BLE001 - no baseline: refuse, record, start nothing.
        samples.close()
        record["stages"].append({"stage": "gate", "status": "monitor_failure"})
        record["guard"] = {
            "stop_reason": "monitor_failure",
            "monitor_failure": type(error).__name__,
        }
        record["verdict"] = "stopped"
        (out / "session.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
        return 5

    def finish(code: int) -> int:
        dog.done.set()
        if dog.ident is not None:  # Not started when the gate refused.
            dog.join(timeout=30)
        samples.close()
        if dog.reason is not None and code == 0:
            code = 6  # A stop at any point, even after the last stage, is not a success.
        record["guard"] = dog.summary()
        record["verdict"] = "completed" if code == 0 else "stopped" if dog.reason else "failed"
        record["files_sha256"] = {
            p.relative_to(args.private).as_posix(): sha256(p)
            for p in sorted(args.private.rglob("*"))
            if p.is_file()
            and p.name != "session.json"
            and "browsers" not in p.parts
            and not any(part.startswith("venv") for part in p.parts)
        }
        (out / "session.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
        print(json.dumps({"stages": record["stages"], "guard": record["guard"]}, indent=1))
        return code

    failures = memory.preload_gate(dog.baseline, args.weights_gib, args.working_set_gib, thresholds)
    record["stages"].append({"stage": "gate", "status": "ok" if not failures else "refused"})
    record["gate_failures"] = failures
    if failures or args.stop_after == "gate":
        return finish(0 if not failures else 2)

    dog.start()
    port = free_port()
    home = args.private / "serve-home"
    home.mkdir()
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "HF_HUB_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "DO_NOT_TRACK": "1",
    }
    command = server_argv(args.serve_python, args.model_dir, port)
    record["server"] = {
        "argv": [Path(a).name if a.startswith("/") else a for a in command[3:]],
        "sandbox_profile_sha256": hashlib.sha256(server_profile(0).encode()).hexdigest(),
        "env_keys": sorted(env),
    }
    with (out / "server.log").open("w") as server_log:
        dog.set_stage("load")
        server = subprocess.Popen(  # noqa: S603
            command, env=env, stdout=server_log, stderr=subprocess.STDOUT, start_new_session=True
        )
        try:
            dog.register(server, own=True)
            code = staged(args, dog, record, server, port, out)
        finally:
            record["server"]["exit"] = dog.terminate(server, 60)
    return finish(code)


def staged(
    args: argparse.Namespace,
    dog: Watchdog,
    record: dict[str, Any],
    server: subprocess.Popen[Any],
    port: int,
    out: Path,
) -> int:
    started = time.monotonic()
    status = wait_for_port(port, server, dog, 900)
    if status == "ok":
        dog.stopped.wait(dog.thresholds["settle_s"])  # Hold under the guard before any request.
        if dog.reason:
            status = f"guard_stop:{dog.reason}"
    record["stages"].append(
        {"stage": "load", "status": status, "seconds": round(time.monotonic() - started, 1)}
    )
    if status != "ok":
        return 3
    if args.stop_after == "load":
        return 0
    # The 9B runs inherited the operator's shell with these three exports.
    agent_env = {
        **os.environ,
        "PLAYWRIGHT_BROWSERS_PATH": str(args.browsers),
        "PYDANTIC_AI_NO_VERSION_CHECK": "1",
        "DO_NOT_TRACK": "1",
    }
    common = ["--model-base-url", f"http://127.0.0.1:{port}/v1"]
    py = args.agent_python
    plan = [
        (
            "preflight",
            [
                py,
                "-m",
                "p03agent.preflight",
                "--out",
                str(out / "preflight.json"),
                "--model-dir",
                str(args.model_dir),
                "--server-pid",
                str(server.pid),
                "--driver",
                "playwright",
                *common,
            ],
            1800,
        ),
        (
            "trial",
            [
                py,
                "-m",
                "p03agent.trial",
                "--label",
                args.label,
                "--out",
                str(args.private / "paired"),
                *TRIAL_ARGS,
                *common,
            ],
            3 * 3600,
        ),
        (
            "summary",
            [
                py,
                "-m",
                "p03agent.summarize",
                str(args.private / "paired"),
                str(out / "evidence.json"),
            ],
            600,
        ),
    ]
    for name, stage_argv, timeout_s in plan:
        result = run_stage(dog, name, stage_argv, agent_env, out / f"{name}.log", timeout_s)
        record["stages"].append(result)
        if result["status"] != "ok":
            return 4  # What the stage wrote is kept; nothing is rerun.
        if args.stop_after == name:
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
