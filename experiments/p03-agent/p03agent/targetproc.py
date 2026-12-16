"""Target process: one synthetic loopback target and its independent recorder.

Started by the host with ``python -I targetproc.py BROWSER_EXPERIMENT_DIR RECORDS_DIR``.
It owns the #83 target (state, business rules, append-only effect records) and serves it
on 127.0.0.1. Commands arrive as JSON lines on stdin; answers go to stdout. The host gets
the origin, effect counts for reconciliation and a digest of the sealed record. It never
receives the records, the snapshot or the variant's expectations. ``seal`` writes the
record to the evaluator-owned directory, which the candidate cannot read.
"""

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

RECORD_SCHEMA = "p03-agent-target-record/1"


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def main(argv: list[str]) -> int:
    browser_dir, records_dir = Path(argv[1]), Path(argv[2])
    sys.path.insert(0, str(browser_dir))
    from p03browser.server import TargetServer
    from p03browser.targets import Product, Variant, make_target

    server: Any = None
    target: Any = None
    reset_snapshot: dict[str, Any] = {}

    def reply(message: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(message, sort_keys=True) + "\n")
        sys.stdout.flush()

    for line in sys.stdin:
        command = json.loads(line)
        op = command.get("op")
        if op == "start" and server is None:
            target = make_target(Product(command["product"]), Variant(command["variant"]))
            for path, delay in command.get("ack_delays", {}).items():
                target.ack_delays[path] = float(delay)
            target.reset()
            reset_snapshot = target.snapshot()
            server = TargetServer(target)
            server.start()
            reply({"origin": server.origin, "revision": target.revision})
        elif op == "mark" and target is not None:
            reply({"mark": len(target.records())})
        elif op == "count" and target is not None:
            # Reconciliation only: how many effects of one kind since a mark.
            records = target.records()[int(command["since"]) :]
            reply({"count": sum(1 for r in records if r["kind"] == command["kind"])})
        elif op == "seal" and target is not None:
            record = {
                "schema": RECORD_SCHEMA,
                "run_id": command["run_id"],
                "product": target.product.value,
                "revision": target.revision,
                "reset_snapshot": reset_snapshot,
                "events": target.records(),
                "final_snapshot": target.snapshot(),
            }
            data = canonical(record)
            path = records_dir / f"{command['run_id']}.target.json"
            path.write_bytes(data + b"\n")
            reply({"sealed": hashlib.sha256(data).hexdigest()})
        elif op == "stop":
            break
        else:
            reply({"error": "bad command"})
    if server is not None:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
