"""Dapr Workflow definition and activities for the V002 prototype.

Activities are registered without a Dapr retry policy: the application owns business
retries for the mutating step, so there is no second overlapping retry path.
"""

import logging
import os
from collections.abc import Generator
from datetime import timedelta
from typing import Any

from dapr.ext.workflow import (
    DaprWorkflowContext,
    WorkflowActivityContext,
    WorkflowRuntime,
    when_any,
)

from v002dapr.decision import OpState, Step
from v002dapr.ledger import Ledger
from v002dapr.target_client import SubmitOutcome, TargetClient

LOG = logging.getLogger("v002dapr.workflow")
WORKER = os.environ.get("WORKER_ID", "local")
LEDGER = Ledger(os.environ.get("LEDGER_DSN", ""), WORKER)
TARGET = TargetClient(os.environ.get("TARGET_URL", "http://v002dapr-target:8080"), WORKER)
MAX_LOOPS = 25

wfr = WorkflowRuntime()


def _iid(spec: dict[str, Any]) -> str:
    """Engine instance ID; the baseline suites use the mission ID itself."""
    return str(spec.get("instance_id") or spec["mission_id"])


def _log(event: str, **fields: object) -> None:
    LOG.info("%s %s", event, " ".join(f"{k}={v}" for k, v in fields.items()))


@wfr.workflow(name="mission")
def mission(ctx: DaprWorkflowContext, spec: dict[str, Any]) -> Generator[object, Any, object]:
    mission_id, key = spec["mission_id"], spec["operation_key"]
    yield ctx.call_activity(record_intent, input=spec)
    if spec.get("gate"):
        ctx.set_custom_status("awaiting go")
        winner = yield when_any(
            [ctx.wait_for_external_event("go"), ctx.wait_for_external_event("cancel")]
        )
        _ = winner  # The ledger cancellation flag, not the event, decides the next step.
    result: dict[str, Any] = {}
    for loop in range(MAX_LOOPS):
        result = yield ctx.call_activity(submit_or_reconcile, input=spec)
        kind = result["kind"]
        if kind in ("committed", "cancelled", "failed"):
            break
        if kind == "blocked":
            ctx.set_custom_status(f"blocked: {result.get('reason', '')}")
            yield when_any(
                [ctx.wait_for_external_event("reconcile"), ctx.wait_for_external_event("cancel")]
            )
            ctx.set_custom_status("reconciling")
            continue
        delay = float(result.get("delay", 1))
        ctx.set_custom_status(f"{kind}: retry {loop + 1} after {delay:.1f}s")
        yield ctx.create_timer(timedelta(seconds=delay))
    else:
        result = {"kind": "failed", "reason": "recovery loop limit"}
    if result["kind"] == "committed":
        evidence = yield ctx.call_activity(capture_evidence, input={**spec, **result})
        result = {**result, "fingerprint": evidence}
    outcome = yield ctx.call_activity(complete, input={**spec, **result})
    ctx.set_custom_status(outcome)
    return {"mission_id": mission_id, "operation_key": key, "outcome": outcome, **result}


@wfr.activity(name="record_intent")
def record_intent(ctx: WorkflowActivityContext, spec: dict[str, Any]) -> bool:
    LEDGER.chaos(_iid(spec), "before_intent")
    created = LEDGER.record_intent(
        spec["operation_key"],
        spec["mission_id"],
        spec["product"],
        int(spec["max_attempts"]),
        org=spec.get("org", "org-synthetic"),
        target_fencing=bool(spec.get("target_fencing", False)),
        instance_id=_iid(spec),
    )
    _log("intent", key=spec["operation_key"], created=created, worker=WORKER)
    LEDGER.chaos(_iid(spec), "after_intent")
    return created


@wfr.activity(name="submit_or_reconcile")
def submit_or_reconcile(ctx: WorkflowActivityContext, spec: dict[str, Any]) -> dict[str, Any]:
    key, product, iid = spec["operation_key"], spec["product"], _iid(spec)
    claim = LEDGER.claim(key)
    _log("claim", key=key, step=claim.step, gen=claim.generation, worker=WORKER)
    match claim.step:
        case Step.ALREADY_COMMITTED:
            return {"kind": "committed", "effect_id": claim.effect_id, "via": "ledger"}
        case Step.TERMINAL | Step.CANCEL | Step.FAIL | Step.REVOKED | Step.BUDGET_EXHAUSTED:
            snap = LEDGER.snapshot(key)
            kind = "cancelled" if snap["state"] == OpState.CANCELLED else "failed"
            return {"kind": kind, "reason": snap.get("reason")}
        case Step.BUSY:
            return {"kind": "busy", "delay": claim.lease_remaining + 0.5}
        case Step.LOOKUP:
            lookup = TARGET.lookup(product, key, fence=claim.generation)
            state = LEDGER.resolve_lookup(key, claim.generation, lookup)
            _log(
                "lookup",
                key=key,
                found=lookup.found,
                fenced=lookup.fenced,
                state=state,
                worker=WORKER,
            )
            if state is OpState.COMMITTED:
                return {"kind": "committed", "effect_id": lookup.effect_id, "via": "lookup"}
            if state is OpState.BLOCKED:
                return {"kind": "blocked", "reason": LEDGER.snapshot(key).get("reason")}
            return {"kind": "retry", "delay": 0.5}  # authoritative absence or stale
        case Step.SUBMIT:
            LEDGER.chaos(iid, "before_submit")
            result = TARGET.submit(product, key, spec["payload"], fence=claim.generation)
            _log("submit", key=key, outcome=result.outcome, gen=claim.generation, worker=WORKER)
            if result.outcome is SubmitOutcome.COMMITTED:
                LEDGER.chaos(iid, "after_commit_before_ack")
                LEDGER.finish(
                    key,
                    claim.generation,
                    OpState.COMMITTED,
                    effect_id=result.effect_id,
                    kind="submit",
                )
                return {"kind": "committed", "effect_id": result.effect_id, "via": "submit"}
            if result.outcome is SubmitOutcome.REJECTED:
                LEDGER.finish(
                    key, claim.generation, OpState.INTENDED, reason="rejected", kind="submit"
                )
                return {"kind": "retry", "delay": 1.0}
            if result.outcome is SubmitOutcome.FENCED:
                # A newer holder owns the operation; record our stale attempt and step back.
                LEDGER.finish(
                    key, claim.generation, OpState.INTENDED, reason="fenced", kind="submit"
                )
                return {"kind": "retry", "delay": 0.5}
            # Unknown outcome: keep SUBMITTING and let the lease lapse; next pass looks up.
            # Logged under our generation; a superseded caller is recorded as stale.
            LEDGER.record_unknown(key, claim.generation, result.detail)
            return {"kind": "retry", "delay": 0.5}
    raise AssertionError(claim.step)


@wfr.activity(name="capture_evidence")
def capture_evidence(ctx: WorkflowActivityContext, spec: dict[str, Any]) -> str:
    iid = _iid(spec)
    return LEDGER.capture_evidence(
        spec["operation_key"],
        int(spec["effect_id"]),
        lambda: LEDGER.chaos(iid, "during_evidence"),
    )


@wfr.activity(name="complete")
def complete(ctx: WorkflowActivityContext, spec: dict[str, Any]) -> str:
    snap = LEDGER.snapshot(spec["operation_key"])
    outcome = spec["kind"]
    if outcome == "committed" and snap.get("cancel_requested"):
        # Cancellation arrived after the target committed; the effect is not undone.
        outcome = "committed_cancel_late"
    accepted, recorded = LEDGER.complete(spec["mission_id"], spec["operation_key"], outcome)
    _log(
        "complete",
        key=spec["operation_key"],
        outcome=outcome,
        accepted=accepted,
        recorded=recorded,
        worker=WORKER,
    )
    LEDGER.chaos(_iid(spec), "after_complete_before_ack")
    return recorded
