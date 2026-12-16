"""Test-only relay process: the frozen holdout relay with a mid-run provider HTTP 504.

    python -I p03_followup_relay_stub.py --backend fail ...  (the frozen relay arguments)

Offline and synthetic. It builds the frozen relay exactly as ``hosted.main`` does (attested
allowlist, served-model check, shared ledger, per-journey budget, total cap), with one
backend substituted: the frozen offline ``stub`` replies until the shared ledger holds
``FAIL_AFTER`` attempts, then every provider call fails with ``http_504`` and no served
model, as in holdout-1. The tests point the frozen ``RelayClient`` at this file.
"""

import importlib
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/p03-holdout"))

hosted = importlib.import_module("p03holdout.hosted")

FAIL_AFTER = 7  # Attempts that succeed before the first 504.


def main() -> int:
    import argparse  # noqa: PLC0415

    parser = argparse.ArgumentParser()
    for name in ("--backend", "--model", "--phase"):
        parser.add_argument(name, required=True)
    for name in ("--ledger", "--port-file"):
        parser.add_argument(name, type=Path, required=True)
    for name in ("--budget", "--total-cap"):
        parser.add_argument(name, type=int, required=True)
    parser.add_argument("--vocabulary", type=Path, default=None)
    args = parser.parse_args()
    ledger = hosted.Ledger(args.ledger, args.total_cap)
    stub = hosted.stub_backend(args.model)
    failing = hosted.failing_backend("http_504")

    def call(forward: Any) -> Any:  # noqa: ANN401
        return (stub if ledger.attempts() < FAIL_AFTER else failing)(forward)

    backend = hosted.served_check(call, args.model)
    allowlist = hosted.AttestedAllowlist(args.model, hosted.load_vocabulary(args.vocabulary))
    relay = hosted.Relay(allowlist, backend, ledger, args.budget, args.phase)
    hosted.serve(relay, allowlist, args.port_file, sys.stdin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
