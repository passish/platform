"""Separate OS processes for the acceptance stack; started only by ``accept_missions``.

``api``: the merged FastAPI application from ``create_app`` with a ``MissionApi`` whose
reconciliation uses the harness target reconciler. Identities come from the product's
explicit local identity settings in the environment.

``runtime``: the product relay, in-process engine, executor and worker in one loop, plus
the labelled harness planner and closer. It can be told to pause right after the target
commits a given task, so the runner can kill it before the engine records the result.

Configuration is read from a private mode-0600 file; nothing is printed except
``ready`` and exception type names.
"""

import argparse
import json
import signal
import sys
import threading
from pathlib import Path
from typing import Any
from uuid import UUID

import uvicorn
from passish_api.adapters.identity import Settings
from passish_api.adapters.mission_views_postgres import PostgresMissionApiStore
from passish_api.application.admission import wire
from passish_api.application.mission_api import MissionApi
from passish_api.application.recovery import RecoveryService, RecoverySettings
from passish_api.application.registry import Principal

from scripts.mission_acceptance.compose import HarnessCloser, HarnessPlanner, runtime, settings
from scripts.mission_acceptance.target import PauseRule, TargetReconciler, WorkerTarget


def serve_api(config: dict[str, Any], port: int) -> None:
    from passish_api.main import create_app  # Importing builds the default app; only here.

    url = config["platform_runtime"]
    views = PostgresMissionApiStore(url)
    admission = wire(views, settings(config["lease_s"]))
    target = TargetReconciler(config["target_reconciler"])
    recovery = RecoveryService(admission, views, target, RecoverySettings())
    app = create_app(Settings.from_environment(), missions=MissionApi(admission, views, recovery))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)


def run_runtime(config: dict[str, Any], args: argparse.Namespace) -> None:
    pause = None
    if args.pause_task:
        pause = PauseRule(args.pause_task, Path(args.marker))
    target = WorkerTarget(config["target_writer"], config["seeded_shop"], pause)
    rt = runtime(config["platform_runtime"], target, config["lease_s"])
    owner = Principal(config["owner_principal"])
    kinds = config["kinds"]
    planner = HarnessPlanner(rt.admission, config["platform_runtime"], owner, kinds)
    closer = HarnessCloser(rt.admission, config["platform_runtime"], owner, kinds)
    organization = UUID(config["organization"])
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    alive = Path(args.alive)
    print("ready", flush=True)
    ticks = 0
    while not stop.is_set():
        try:
            rt.relay.consume_outbox()
            planner.step()
            for worker in args.workers:
                for _ in range(10):
                    if rt.admission.claim(organization, worker) is None:
                        break
            rt.relay.tick()
            rt.worker.run()
            rt.relay.observe()
            closer.step()
            closer.cleanup()
        except Exception as error:  # noqa: BLE001 - record and keep serving; runner checks state.
            print("runtime:", type(error).__name__, flush=True)
        ticks += 1
        alive.write_text(str(ticks))
        stop.wait(config["interval_s"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("role", choices=("api", "runtime"))
    parser.add_argument("--config", required=True)
    parser.add_argument("--port", type=int)
    parser.add_argument("--workers", nargs="*", default=[])
    parser.add_argument("--pause-task")
    parser.add_argument("--marker")
    parser.add_argument("--alive")
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text())
    if args.role == "api":
        serve_api(config, args.port)
    else:
        run_runtime(config, args)
    sys.exit(0)


if __name__ == "__main__":
    main()
