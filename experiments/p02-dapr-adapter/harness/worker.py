"""Workflow worker process: hosts the attempt workflow and activity on upstream Dapr."""

import argparse
import signal
import threading
from pathlib import Path

from passish_api.adapters.dapr_workflow import register, worker_runtime
from passish_api.adapters.runtime_postgres import PostgresRuntimeStore
from passish_api.application.admission import wire
from passish_api.application.runtime import AttemptExecutor
from target import Target


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--grpc-port", type=int, required=True)
    parser.add_argument("--shop", required=True)
    parser.add_argument("--crash-marker", type=Path)
    args = parser.parse_args()
    runtime_url = Path(args.crash_marker.parent / "runtime.dsn").read_text().strip()
    target_url = Path(args.crash_marker.parent / "target.dsn").read_text().strip()
    store = PostgresRuntimeStore(runtime_url)
    hold = args.crash_marker.parent / "hold.marker"
    target = Target(target_url, args.shop, args.crash_marker, hold)
    executor = AttemptExecutor(wire(store), store, target)
    runtime = worker_runtime("127.0.0.1", args.grpc_port)
    register(runtime, executor.execute)
    runtime.start()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    stop.wait()
    runtime.shutdown()


if __name__ == "__main__":
    main()
