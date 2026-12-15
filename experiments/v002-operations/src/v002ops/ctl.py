"""Administration commands run inside a worker pod against its sidecar; prints one JSON line.

Uses only the community Python SDK and the local sidecar: no Dapr CLI, dashboard,
account or remote service.
"""

import argparse
import json
import sys
from typing import Any

from dapr.ext.workflow import DaprWorkflowClient

from v002ops.effects import counts


def _state(client: DaprWorkflowClient, instance_id: str) -> dict[str, Any]:
    state = client.get_workflow_state(instance_id, fetch_payloads=True)
    if state is None:
        return {"id": instance_id, "status": "NOT_FOUND"}
    failure = state.failure_details
    return {
        "id": instance_id,
        "status": state.runtime_status.name,
        "custom_status": state.serialized_custom_status,
        "output": json.loads(state.serialized_output) if state.serialized_output else None,
        "failure": f"{failure.error_type}: {failure.message}"[:400] if failure else None,
    }


def _history(client: DaprWorkflowClient, instance_id: str) -> list[str]:
    return [
        f"{e.event_id}:{e.event_type.name}:{e.name or ''}:{e.timestamp.isoformat()}"
        for e in client.get_workflow_history(instance_id)
    ]


def run(client: DaprWorkflowClient, args: argparse.Namespace) -> dict[str, Any]:
    ids = [i for i in (args.ids or "").split(",") if i]
    match args.command:
        case "schedule":
            data = json.loads(args.input or "{}")
            return {
                "scheduled": [
                    client.schedule_new_workflow("approval", input=data, instance_id=i) for i in ids
                ]
            }
        case "status":
            return {"states": [_state(client, i) for i in ids]}
        case "approve":
            for i in ids:
                client.raise_workflow_event(i, "approve", data={"by": "synthetic-approver"})
            return {"approved": ids}
        case "pause":
            for i in ids:
                client.pause_workflow(i)
            return {"paused": ids}
        case "resume":
            for i in ids:
                client.resume_workflow(i)
            return {"resumed": ids}
        case "terminate":
            for i in ids:
                client.terminate_workflow(i)
            return {"terminated": ids}
        case "purge":
            for i in ids:
                client.purge_workflow(i)
            return {"purged": ids}
        case "list":
            listed = [i for i in client.iter_workflow_instance_ids() if i.startswith(args.prefix)]
            return {"listed": sorted(listed)}
        case "rerun":
            new = client.rerun_workflow_from_event(
                ids[0], int(args.event), new_instance_id=args.new_id
            )
            return {"rerun_of": ids[0], "from_event": int(args.event), "new_instance": new}
        case "history":
            return {"history": {i: _history(client, i) for i in ids}}
        case "counts":
            return {"counts": counts(args.prefix)}
        case _:
            raise ValueError(f"unknown command {args.command}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command")
    parser.add_argument("--ids")
    parser.add_argument("--input")
    parser.add_argument("--prefix", default="")
    parser.add_argument("--event")
    parser.add_argument("--new-id")
    args = parser.parse_args(argv)
    client = DaprWorkflowClient()
    try:
        out = run(client, args)
    except Exception as error:  # noqa: BLE001 - engine responses are evidence
        out = {"error": type(error).__name__, "detail": str(error)[:500], "command": args.command}
    print(json.dumps(out, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
