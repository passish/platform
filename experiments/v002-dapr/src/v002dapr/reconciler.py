"""Independent settlement reconciler for missions whose workflow no longer runs.

Runs as its own process (its own container in the prototype). For one (org, product)
scope it settles operations whose workflow instance is TERMINATED, FAILED, COMPLETED or
missing, and that have no business completion yet. It never submits to the target: it
only reads the ledger, performs fenced read-only lookups and records the completion. Each
pass is idempotent; a repeat pass over settled work records ``already_settled``.

Usage: python -m v002dapr.reconciler --org ORG --product PRODUCT --dapr-host HOST [--pass-id ID]
"""

import argparse
import json
import os
import sys
import uuid
from collections.abc import Callable

import psycopg

from v002dapr.decision import OpState
from v002dapr.ledger import Ledger
from v002dapr.target_client import TargetClient

ACTIVE = {"RUNNING", "PENDING", "SUSPENDED", "CONTINUED_AS_NEW"}


def settle_pass(
    ledger: Ledger,
    target: TargetClient,
    engine_status: Callable[[str], str],
    org: str,
    product: str,
    pass_id: str,
) -> list[dict[str, object]]:
    decisions = []
    for op in ledger.unsettled(org, product):
        key, mission = str(op["operation_key"]), str(op["mission_id"])
        status = engine_status(str(op.get("instance_id") or mission))
        decision: dict[str, object] = {
            "operation_key": key,
            "engine_status": status,
            "from_state": op["state"],
        }
        if status in ACTIVE:
            decision |= {"action": "skip_engine_active", "to_state": op["state"]}
        else:
            action, generation, _row = ledger.settle_claim(key)
            decision["action"] = action
            to_state = str(op["state"])
            if action == "lookup":
                lookup = target.lookup(product, key, fence=generation)
                state = ledger.resolve_lookup(key, generation, lookup, settle=True)
                decision["lookup"] = {"found": lookup.found, "fenced": lookup.fenced}
                to_state = str(state) if state else "stale"
                if state in (OpState.COMMITTED, OpState.CANCELLED):
                    action = f"complete_{state}"
            elif action.startswith("complete_"):
                to_state = action.removeprefix("complete_")
            if action.startswith("complete_"):
                outcome = {
                    "committed": f"committed_engine_{status.lower()}",
                    "cancelled": f"not_submitted_engine_{status.lower()}",
                }.get(to_state, f"{to_state}_engine_{status.lower()}")
                accepted, recorded = ledger.complete(mission, key, outcome, settled_by="reconciler")
                decision |= {"completion_accepted": accepted, "recorded_outcome": recorded}
            decision["to_state"] = to_state
        decisions.append(decision)
        _record(ledger, pass_id, decision)
    return decisions


def _record(ledger: Ledger, pass_id: str, d: dict[str, object]) -> None:
    detail = {
        k: v
        for k, v in d.items()
        if k not in ("operation_key", "engine_status", "from_state", "to_state", "action")
    }
    with ledger._connect() as conn:  # noqa: SLF001 - same adapter, prototype scope
        conn.execute(
            "INSERT INTO reconciliations (pass_id, operation_key, engine_status, from_state,"
            " to_state, action, detail) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                pass_id,
                d["operation_key"],
                d["engine_status"],
                d["from_state"],
                d["to_state"],
                d["action"],
                json.dumps(detail, default=str),
            ),
        )


def dapr_status(host: str) -> Callable[[str], str]:
    from dapr.ext.workflow import DaprWorkflowClient

    client = DaprWorkflowClient(host=host, port="50001")

    def status(instance_id: str) -> str:
        state = client.get_workflow_state(instance_id, fetch_payloads=False)
        return "NOT_FOUND" if state is None else state.runtime_status.name

    return status


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", required=True)
    parser.add_argument("--product", required=True, choices=["shop", "booking"])
    parser.add_argument("--dapr-host", required=True)
    parser.add_argument("--pass-id", default=f"pass-{uuid.uuid4().hex[:8]}")
    args = parser.parse_args(argv)
    ledger = Ledger(os.environ["LEDGER_DSN"], f"reconciler:{args.pass_id}")
    target = TargetClient(os.environ["TARGET_URL"], f"reconciler:{args.pass_id}")
    try:
        decisions = settle_pass(
            ledger, target, dapr_status(args.dapr_host), args.org, args.product, args.pass_id
        )
    except (psycopg.Error, LookupError) as error:
        print(json.dumps({"pass_id": args.pass_id, "error": str(error)[:300]}))
        return 1
    print(json.dumps({"pass_id": args.pass_id, "decisions": decisions}, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
