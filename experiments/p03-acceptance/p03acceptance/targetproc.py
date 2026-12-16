"""Acceptance target process: one fresh fixture behind the unchanged #83 server.

    python -I targetproc.py BROWSER_DIR ACCEPTANCE_DIR RECORDS_DIR FIXTURES_DIR

It speaks the frozen ``targetproc.py`` line protocol (``start``, ``mark``, ``count``,
``seal``, ``stop``) and writes the same ``p03-agent-target-record/1`` record. The only
difference is ``start``. It names an opaque fixture reference, which this process loads
from the evaluator-owned fixtures directory, instead of a #83 variant. The host forwards
that reference and never reads the fixture.
"""

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

RECORD_SCHEMA = "p03-agent-target-record/1"
REF = re.compile(r"fx-[0-9a-f]{16}")


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def main(argv: list[str]) -> int:
    browser_dir, package_dir = Path(argv[1]), Path(argv[2])
    records_dir, fixtures_dir = Path(argv[3]), Path(argv[4])
    sys.path[:0] = [str(browser_dir), str(package_dir)]
    from p03browser.server import TargetServer

    from p03acceptance.faults import build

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
            ref = command.get("variant")  # The host's CaseSpec.variant carries the reference.
            if not isinstance(ref, str) or not REF.fullmatch(ref):
                reply({"error": "bad fixture reference"})
                continue
            fixture = json.loads((fixtures_dir / f"{ref}.json").read_text())
            if fixture["product"] != command.get("product"):
                reply({"error": "product mismatch"})
                continue
            target = build(fixture["case"], fixture["revision"])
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
            (records_dir / f"{command['run_id']}.target.json").write_bytes(data + b"\n")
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
