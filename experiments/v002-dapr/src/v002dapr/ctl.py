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


def _scoped_missions(org: str, product: str, mission: str | None) -> list[str]:
    """Return engine instance IDs of blocked missions in the (org, product) scope only."""
    with psycopg.connect(os.environ["LEDGER_DSN"]) as conn:
        rows = conn.execute(
            "SELECT instance_id FROM operations WHERE org = %s AND product = %s"
            " AND state = 'blocked' AND (%s::text IS NULL OR mission_id = %s)"
            " ORDER BY instance_id",
            (org, product, mission, mission),
        ).fetchall()
    return [r[0] for r in rows]


def _resolve(mission: str, org: str | None, product: str | None) -> dict[str, Any]:
    """Map a logical mission ID to one engine instance; fail closed unless exactly one."""
    with psycopg.connect(os.environ["LEDGER_DSN"]) as conn:
        rows = conn.execute(
            "SELECT instance_id, operation_key, org, product FROM operations"
            " WHERE mission_id = %s AND (%s::text IS NULL OR org = %s)"
            " AND (%s::text IS NULL OR product = %s) ORDER BY instance_id",
            (mission, org, org, product, product),
        ).fetchall()
    if len(rows) != 1:
        return {
            "resolve": "rejected",
            "reason": "ambiguous" if rows else "not found",
            "matches": len(rows),
        }
    return {"resolve": "ok", "instance_id": rows[0][0], "operation_key": rows[0][1]}


def _concurrent_complete(key: str, outcome: str, threads: int) -> dict[str, Any]:
    """Deliver the same business completion concurrently from separate connections."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from v002dapr.ledger import Ledger

    with psycopg.connect(os.environ["LEDGER_DSN"]) as conn:
        row = conn.execute(
            "SELECT mission_id FROM operations WHERE operation_key = %s", (key,)
        ).fetchone()
    if row is None:
        return {"error": "unknown operation"}
    barrier = threading.Barrier(threads)

    def deliver(i: int) -> tuple[bool, str]:
        ledger = Ledger(os.environ["LEDGER_DSN"], f"concurrent-{i}")
        barrier.wait()
        return ledger.complete(row[0], key, outcome, settled_by="concurrent-probe")

    with ThreadPoolExecutor(threads) as pool:
        results = list(pool.map(deliver, range(threads)))
    return {
        "operation_key": key,
        "accepted": sum(a for a, _ in results),
        "duplicates": sum(not a for a, _ in results),
        "recorded": sorted({r for _, r in results}),
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command")
    parser.add_argument("--id")
    parser.add_argument("--spec")
    parser.add_argument("--event")
    parser.add_argument("--product")
    parser.add_argument("--org", default="org-synthetic")
    parser.add_argument("--org-filter", help="resolve only: optional org; omitted = any")
    parser.add_argument("--threads", type=int, default=16)
    parser.add_argument("--key")
    parser.add_argument("--outcome", default="committed")
    parser.add_argument("--timeout", type=int, default=60)
    args = parser.parse_args(argv)
    client = DaprWorkflowClient()
    out: dict[str, Any]
    try:
        match args.command:
            case "schedule":
                spec = json.loads(args.spec)
                iid = client.schedule_new_workflow(
                    "mission", input=spec, instance_id=spec.get("instance_id") or spec["mission_id"]
                )
                out = {"scheduled": iid}
            case "status":
                out = _state(client, args.id)
            case "wait":
                client.wait_for_workflow_completion(args.id, timeout_in_seconds=args.timeout)
                out = _state(client, args.id)
            case "raise":
                # --id accepts a comma-separated list to release several missions at once.
                ids = args.id.split(",")
                for instance_id in ids:
                    client.raise_workflow_event(instance_id, args.event)
                out = {"raised": args.event, "instance_id": args.id if len(ids) == 1 else ids}
            case "cancel":
                # Business cancellation: record intent in the ledger within scope, then wake.
                # --id is the logical mission ID; the event goes to the scoped engine ID.
                with psycopg.connect(os.environ["LEDGER_DSN"]) as conn:
                    rows = conn.execute(
                        "UPDATE operations SET cancel_requested = true"
                        " WHERE mission_id = %s AND org = %s AND product = %s"
                        " RETURNING instance_id",
                        (args.id, args.org, args.product),
                    ).fetchall()
                if len(rows) != 1:
                    out = {"cancel": "rejected", "reason": "not in scope", "mission_id": args.id}
                else:
                    client.raise_workflow_event(rows[0][0], "cancel")
                    out = {"cancel": "requested", "mission_id": args.id, "instance_id": rows[0][0]}
            case "cancel-scope":
                with psycopg.connect(os.environ["LEDGER_DSN"]) as conn:
                    rows = conn.execute(
                        "UPDATE operations SET cancel_requested = true WHERE org = %s"
                        " AND product = %s AND state NOT IN ('committed','failed','cancelled')"
                        " RETURNING instance_id",
                        (args.org, args.product),
                    ).fetchall()
                missions = sorted(r[0] for r in rows)  # engine instance IDs
                for mission_id in missions:
                    client.raise_workflow_event(mission_id, "cancel")
                out = {"cancel_scope": [args.org, args.product], "signalled": missions}
            case "revoke":
                with psycopg.connect(os.environ["LEDGER_DSN"]) as conn:
                    conn.execute(
                        "INSERT INTO policies (org, product, revoked, revoked_at)"
                        " VALUES (%s, %s, true, clock_timestamp()) ON CONFLICT (org, product)"
                        " DO UPDATE SET revoked = true, revoked_at = clock_timestamp()",
                        (args.org, args.product),
                    )
                out = {"revoked": [args.org, args.product]}
            case "confirm-absent":
                # Operator assertion that no earlier holder can still submit (for example
                # its worker is verified gone). Scoped; one-shot; recorded in the ledger.
                with psycopg.connect(os.environ["LEDGER_DSN"]) as conn:
                    rows = conn.execute(
                        "UPDATE operations SET absence_confirmed = true WHERE mission_id = %s"
                        " AND org = %s AND product = %s AND state = 'blocked'"
                        " RETURNING instance_id",
                        (args.id, args.org, args.product),
                    ).fetchall()
                if len(rows) != 1:
                    out = {"confirm_absent": "rejected", "reason": "not blocked in scope"}
                else:
                    out = {"confirm_absent": "recorded", "instance_id": rows[0][0]}
                    try:
                        client.raise_workflow_event(rows[0][0], "reconcile")
                        out["reconcile_event"] = "raised"
                    except Exception as error:  # noqa: BLE001 - e.g. terminated instance
                        out["reconcile_event"] = f"not raised: {type(error).__name__}"
            case "resolve":
                out = _resolve(args.id, args.org_filter, args.product)
            case "complete-concurrent":
                out = _concurrent_complete(args.key, args.outcome, args.threads)
            case "recover":
                missions = _scoped_missions(args.org, args.product, args.id)
                for mission_id in missions:
                    client.raise_workflow_event(mission_id, "reconcile")
                out = {
                    "recover": [args.org, args.product],
                    "requested_for": args.id,
                    "signalled": missions,
                }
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
