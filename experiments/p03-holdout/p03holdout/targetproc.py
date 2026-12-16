"""Holdout target process: one fresh target behind the corrected page, with the ledger.

    python -I -S targetproc.py BROWSER_DIR ACCEPTANCE_DIR HOLDOUT_DIR RECORDS_DIR FIXTURES_DIR

It speaks the frozen #85 line protocol (``start``, ``mark``, ``count``, ``seal``, ``stop``)
and writes the same ``p03-agent-target-record/1`` record, so the unchanged bridge scores
it. Two additions, both evaluator-side:

- ``decision``: the host reports that the guard recorded a decision. The process stores
  the ledger length at that moment and answers only ``{"ok": true}``. The guard and the
  host never see the ledger.
- ``seal`` also writes ``RUN.ledger.json`` beside the target record, after in-flight late
  effects have settled (bounded wait). Its digest is returned with the record's.

``start`` names either an opaque fixture reference (``fx-`` + 16 hex, a #86 fixture staged
by the evaluator) or a public #83 variant name for disposable controls. The fresh target is
reset on every start; nothing is reused between runs.
"""

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

RECORD_SCHEMA = "p03-agent-target-record/1"
REF = re.compile(r"fx-[0-9a-f]{16}")
PUBLIC = ("clean", "defect", "ambiguous", "relabel", "incomplete")
SETTLE_MARGIN_S = 2.0


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def main(argv: list[str]) -> int:
    browser_dir, acceptance_dir, holdout_dir = Path(argv[1]), Path(argv[2]), Path(argv[3])
    records_dir, fixtures_dir = Path(argv[4]), Path(argv[5])
    sys.path[:0] = [str(browser_dir), str(acceptance_dir), str(holdout_dir)]
    from p03acceptance.faults import build
    from p03browser.targets import Product, Variant, make_target

    from p03holdout.fixture import HoldoutServer, transport

    server: Any = None
    target: Any = None
    reset_snapshot: dict[str, Any] = {}
    late_max = 0.0

    def reply(message: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(message, sort_keys=True) + "\n")
        sys.stdout.flush()

    for line in sys.stdin:
        command = json.loads(line)
        op = command.get("op")
        if op == "start" and server is None:
            ref, product = command.get("variant"), command.get("product")
            options = {str(k): float(v) for k, v in command.get("ack_delays", {}).items()}
            if isinstance(ref, str) and REF.fullmatch(ref):
                fixture = json.loads((fixtures_dir / f"{ref}.json").read_text())
                if fixture["product"] != product:
                    reply({"error": "product mismatch"})
                    continue
                target = build(fixture["case"], fixture["revision"])
            elif ref in PUBLIC and product in {p.value for p in Product}:
                target = make_target(Product(product), Variant(ref))
            else:
                reply({"error": "bad fixture reference"})
                continue
            target.reset()
            reset_snapshot = target.snapshot()
            server = HoldoutServer(target, options)
            late_max = max(transport(options)[1].values(), default=0.0)
            server.start()
            reply({"origin": server.origin, "revision": target.revision})
        elif op == "mark" and target is not None:
            reply({"mark": len(target.records())})
        elif op == "count" and target is not None:
            records = target.records()[int(command["since"]) :]
            reply({"count": sum(1 for r in records if r["kind"] == command["kind"])})
        elif op == "decision" and server is not None:
            server.mark_decision()
            reply({"ok": True})
        elif op == "seal" and target is not None and server is not None:
            server.settle(late_max + SETTLE_MARGIN_S)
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
            ledger = canonical(server.ledger() | {"run_id": command["run_id"]})
            (records_dir / f"{command['run_id']}.target.json").write_bytes(data + b"\n")
            (records_dir / f"{command['run_id']}.ledger.json").write_bytes(ledger + b"\n")
            reply(
                {
                    "sealed": hashlib.sha256(data).hexdigest(),
                    "ledger_sealed": hashlib.sha256(ledger).hexdigest(),
                }
            )
        elif op == "stop":
            break
        else:
            reply({"error": "bad command"})
    if server is not None:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
