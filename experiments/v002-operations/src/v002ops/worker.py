"""Worker process: registers the approval workflow with the local Dapr sidecar."""

import logging
import signal
import threading

from v002ops.effects import POD, VARIANT
from v002ops.workflows import VARIANTS, wfr


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if VARIANT not in VARIANTS:
        raise SystemExit(f"unknown WORKFLOW_VARIANT {VARIANT}")
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    wfr.start()
    ready = wfr.wait_for_worker_ready(timeout=90)
    logging.getLogger("v002ops.worker").info("worker %s variant=%s ready=%s", POD, VARIANT, ready)
    stop.wait()
    wfr.shutdown()


if __name__ == "__main__":
    main()
