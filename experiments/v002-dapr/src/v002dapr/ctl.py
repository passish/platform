"""Control commands run inside a worker pod against its sidecar; prints JSON lines."""

import argparse
import json
import os
import sys
from typing import Any

import psycopg
from dapr.ext.workflow import DaprWorkflowClient


def _state(client: DaprWorkflowClient, instance_id: str) -> dict[str, Any]:
    state = client.get_workflow_state(instance_id, fetch_payloads=True)
    if state is None:
        return {"instance_id": instance_id, "status": "NOT_FOUND"}
    return {
        "instance_id": instance_id,
        "status": state.runtime_status.name,
        "custom_status": state.serialized_custom_status,
        "output": state.serialized_output,
        "failure": str(state.failure_details.message) if state.failure_details else None,
    }


def _scoped_missions(product: str, mission: str | None) -> list[str]:
    """Return blocked missions within the requested product scope only."""
    with psycopg.connect(os.environ["LEDGER_DSN"]) as conn:
        rows = conn.execute(
            "SELECT mission_id FROM operations WHERE product = %s AND state = 'blocked'"
            " AND (%s::text IS NULL OR mission_id = %s) ORDER BY mission_id",
            (product, mission, mission),
        ).fetchall()
    return [r[0] for r in rows]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command")
    parser.add_argument("--id")
    parser.add_argument("--spec")
    parser.add_argument("--event")
    parser.add_argument("--product")
    parser.add_argument("--timeout", type=int, default=60)
    args = parser.parse_args(argv)
    client = DaprWorkflowClient()
    out: dict[str, Any]
    try:
        match args.command:
            case "schedule":
                spec = json.loads(args.spec)
                iid = client.schedule_new_workflow(
                    "mission", input=spec, instance_id=spec["mission_id"]
                )
                out = {"scheduled": iid}
            case "status":
                out = _state(client, args.id)
            case "wait":
                client.wait_for_workflow_completion(args.id, timeout_in_seconds=args.timeout)
                out = _state(client, args.id)
            case "raise":
                client.raise_workflow_event(args.id, args.event)
                out = {"raised": args.event, "instance_id": args.id}
            case "cancel":
                # Business cancellation: record intent in the ledger within scope, then wake.
                with psycopg.connect(os.environ["LEDGER_DSN"]) as conn:
                    cur = conn.execute(
                        "UPDATE operations SET cancel_requested = true"
                        " WHERE mission_id = %s AND product = %s",
                        (args.id, args.product),
                    )
                if cur.rowcount != 1:
                    out = {"cancel": "rejected", "reason": "not in scope", "instance_id": args.id}
                else:
                    client.raise_workflow_event(args.id, "cancel")
                    out = {"cancel": "requested", "instance_id": args.id}
            case "recover":
                missions = _scoped_missions(args.product, args.id)
                for mission_id in missions:
                    client.raise_workflow_event(mission_id, "reconcile")
                out = {"recover": args.product, "requested_for": args.id, "signalled": missions}
            case "terminate":
                client.terminate_workflow(args.id)
                out = {"terminated": args.id}
            case "purge":
                client.purge_workflow(args.id)
                out = {"purged": args.id}
            case _:
                parser.error(f"unknown command {args.command}")
    except Exception as error:  # noqa: BLE001 - report engine responses as evidence
        out = {"error": type(error).__name__, "detail": str(error)[:500], "command": args.command}
    print(json.dumps(out, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
