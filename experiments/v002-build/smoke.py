"""Basic Workflow readiness and Conversation-unavailable probes for the experimental daprd.

Phases:
  run      start a worker, run one workflow with one activity, probe Conversation endpoints
  persist  after a daprd restart, read the same workflow instance back from the state store
Prints one JSON object; exits non-zero when any check fails.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any

import grpc
from dapr.ext.workflow import (
    DaprWorkflowClient,
    DaprWorkflowContext,
    WorkflowActivityContext,
    WorkflowRuntime,
    WorkflowStatus,
)
from dapr.proto.runtime.v1 import ai_pb2, dapr_pb2_grpc

HOST = "127.0.0.1"
GRPC_PORT = os.environ["DAPR_GRPC_PORT"]
HTTP_PORT = os.environ["DAPR_HTTP_PORT"]
INSTANCE_ID = os.environ.get("SMOKE_INSTANCE_ID", "smoke-1")

runtime = WorkflowRuntime(host=HOST, port=GRPC_PORT)


@runtime.activity(name="double")
def double(ctx: WorkflowActivityContext, value: int) -> int:
    return value * 2


@runtime.workflow(name="smoke")
def smoke(ctx: DaprWorkflowContext, value: int) -> Any:  # noqa: ANN401
    doubled = yield ctx.call_activity(double, input=value)
    return {"input": value, "doubled": doubled}


def probe_http(version: str) -> dict[str, Any]:
    url = f"http://{HOST}:{HTTP_PORT}/{version}/conversation/any/converse"
    body = json.dumps({"inputs": [{"content": "synthetic text"}]}).encode()
    request = urllib.request.Request(
        url, data=body, method="POST", headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return {"status": response.status, "body": response.read().decode()}
    except urllib.error.HTTPError as error:
        return {"status": error.code, "body": json.loads(error.read().decode())}


def probe_grpc() -> dict[str, str]:
    results: dict[str, str] = {}
    with grpc.insecure_channel(f"{HOST}:{GRPC_PORT}") as channel:
        stub = dapr_pb2_grpc.DaprStub(channel)
        calls = {
            "ConverseAlpha1": lambda: stub.ConverseAlpha1(
                ai_pb2.ConversationRequest(name="any"), timeout=10
            ),
            "ConverseAlpha2": lambda: stub.ConverseAlpha2(
                ai_pb2.ConversationRequestAlpha2(name="any"), timeout=10
            ),
        }
        for name, call in calls.items():
            try:
                call()
                results[name] = "OK"
            except grpc.RpcError as error:
                results[name] = f"{error.code().name}: {error.details()}"
    return results


def run() -> dict[str, Any]:
    runtime.start()
    try:
        client = DaprWorkflowClient(host=HOST, port=GRPC_PORT)
        started = time.monotonic()
        client.schedule_new_workflow(workflow=smoke, input=21, instance_id=INSTANCE_ID)
        state = client.wait_for_workflow_completion(INSTANCE_ID, timeout_in_seconds=60)
        elapsed = round(time.monotonic() - started, 2)
    finally:
        runtime.shutdown()
    http = {v: probe_http(v) for v in ("v1.0-alpha1", "v1.0-alpha2")}
    grpc_results = probe_grpc()
    workflow = {
        "status": state.runtime_status.name if state else None,
        "output": state.serialized_output if state else None,
        "seconds": elapsed,
    }
    checks = {
        "workflow_completed": workflow["status"] == WorkflowStatus.COMPLETED.name,
        "workflow_output": workflow["output"] == json.dumps({"input": 21, "doubled": 42}),
        "http_501": all(r["status"] == 501 for r in http.values()),
        "grpc_unimplemented": all(v.startswith("UNIMPLEMENTED") for v in grpc_results.values()),
    }
    return {"phase": "run", "workflow": workflow, "http": http, "grpc": grpc_results} | {
        "checks": checks
    }


def persist() -> dict[str, Any]:
    client = DaprWorkflowClient(host=HOST, port=GRPC_PORT)
    state = client.get_workflow_state(INSTANCE_ID)
    status = state.runtime_status.name if state else None
    output = state.serialized_output if state else None
    checks = {
        "persisted_completed": status == WorkflowStatus.COMPLETED.name,
        "persisted_output": output == json.dumps({"input": 21, "doubled": 42}),
    }
    return {"phase": "persist", "status": status, "output": output, "checks": checks}


if __name__ == "__main__":
    result = {"run": run, "persist": persist}[sys.argv[1]]()
    print(json.dumps(result, sort_keys=True))
    sys.exit(0 if all(result["checks"].values()) else 1)
