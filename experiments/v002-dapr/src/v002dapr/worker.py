"""Worker process: registers the workflow and activities with the local Dapr sidecar."""

import logging
import signal
import threading

from v002dapr.workflow import WORKER, wfr


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    wfr.start()
    ready = wfr.wait_for_worker_ready(timeout=60)
    logging.getLogger("v002dapr.worker").info("worker %s ready=%s", WORKER, ready)
    stop.wait()
    wfr.shutdown()


if __name__ == "__main__":
    main()
