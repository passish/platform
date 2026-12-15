"""Approval workflow in three code variants selected by WORKFLOW_VARIANT.

v1        prepare via ``effect``; wait for ``approve``; commit via ``effect``.
v2        patched: new instances prepare via ``effect_v2`` behind ``is_patched``;
          in-flight v1 histories replay the original branch.
v2unsafe  the same change without a patch (the original branch is removed).

All variants register both activities so a replay mismatch, not a missing
activity registration, is what an incompatible change exercises.
"""

from datetime import timedelta
from typing import Any

from dapr.ext.workflow import DaprWorkflowContext, WorkflowActivityContext, WorkflowRuntime

from v002ops.effects import VARIANT, record

PATCH = "v2-prepare"
VARIANTS = ("v1", "v2", "v2unsafe")

wfr = WorkflowRuntime()


@wfr.activity(name="effect")
def effect(ctx: WorkflowActivityContext, data: dict[str, Any]) -> dict[str, Any]:
    return record(ctx.workflow_id, data["step"], "effect", float(data.get("sleep", 0)))


@wfr.activity(name="effect_v2")
def effect_v2(ctx: WorkflowActivityContext, data: dict[str, Any]) -> dict[str, Any]:
    return record(ctx.workflow_id, data["step"], "effect_v2", float(data.get("sleep", 0)))


def prepare_activity(variant: str, patched: bool) -> str:
    """Name of the activity the prepare step schedules for a code variant."""
    if variant == "v1":
        return "effect"
    if variant == "v2":
        return "effect_v2" if patched else "effect"
    if variant == "v2unsafe":
        return "effect_v2"
    raise ValueError(f"unknown variant {variant}")


@wfr.workflow(name="approval")
def approval(ctx: DaprWorkflowContext, data: dict[str, Any]) -> Any:  # noqa: ANN401
    patched = ctx.is_patched(PATCH) if VARIANT == "v2" else False
    activity = effect_v2 if prepare_activity(VARIANT, patched) == "effect_v2" else effect
    prepared = yield ctx.call_activity(activity, input={"step": "prepare"})
    if data.get("timer_s"):
        yield ctx.create_timer(timedelta(seconds=int(data["timer_s"])))
    ctx.set_custom_status("awaiting-approval")
    approved = yield ctx.wait_for_external_event("approve")
    committed = yield ctx.call_activity(
        effect, input={"step": "commit", "sleep": data.get("commit_sleep", 0)}
    )
    ctx.set_custom_status("done")
    return {"prepare": prepared, "commit": committed, "approval": approved, "code": VARIANT}
