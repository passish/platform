"""Run verdicts for the #50 harnesses, kept pure so they can be tested offline.

A run passes only when every required criterion was recorded and passed, no error
occurred, and every safety condition (cleanup, bounds, shared inventories) was
positively verified. Anything missing counts as a failure, never as a pass.
"""

from collections.abc import Iterable, Mapping
from typing import Any

# Every criterion of the native harness; product_restricted_operator was expected to fail
# before #71 and still counts.
REQUIRED_NATIVE = (
    "registration",
    "preview",
    "explicit_create_replay",
    "approval_controls",
    "approval",
    "commit_before_ack",
    "policy_enabled",
    "occurrence_dedup",
    "booking_while_busy",
    "shop_capacity_bound",
    "uncertain_after_expiry",
    "fail_closed_control",
    "reconcile_from_target",
    "reconcile_replay",
    "budget_freed",
    "duplicate_delivery",
    "effects_once",
    "no_resubmission",
    "one_completion",
    "approvals",
    "business_verdict",
    "timeline",
    "budget_release",
    "cleanup_evidence",
    "control_evaluator",
    "control_blind_retry",
    "rest_mcp_parity",
    "cross_organization_isolation",
    "organization_reader",
    "product_restricted_operator",
)

# Every criterion of the combined local run on the shipped runtime.
REQUIRED_LOCAL = (
    "seed",
    "preview",
    "explicit_gate",
    "exit_after_commit",
    "recover_after_exit",
    "lose_response",
    "effects_once",
    "no_blind_resubmission",
    "faults_consumed_once",
    "one_completion_cleanup",
    "timeline",
    "rest_mcp_parity",
    "booking_reader_zero",
    "booking_reader_granted",
    "booking_reader_revoked",
    "org_wide_roles_unchanged",
)

# Every criterion of the cluster trial on native Jobs and V007.
REQUIRED_CLUSTER = (
    "netpol_baseline",
    "netpol_enforced",
    "jobs_commit_before_ack",
    "jobs_duplicate_start",
    "jobs_booking_while_busy",
    "jobs_pod_loss_uncertain",
    "jobs_recovered_from_target",
    "jobs_no_intent_duplicate_control",
    "jobs_target_bound",
    "jobs_effects_once",
    "jobs_one_completion",
    "jobs_business_verdict",
    "v007_provision_release",
    "v007_paused_writer_orphan",
    "v007_orphan_after_hold_lapse",
    "v007_release_after_writer_return",
    "v007_cleanup_holds_returned",
)


def problems(
    checks: Iterable[Mapping[str, Any]],
    required: Iterable[str],
    error: str | None,
    conditions: Mapping[str, bool],
) -> list[str]:
    """Everything that makes a run fail; empty only for a complete, verified pass."""

    found: list[str] = []
    if error is not None:
        found.append(f"error: {error}")
    recorded: dict[str, bool] = {}
    for check in checks:
        check_id = str(check["id"])
        if check_id in recorded:
            found.append(f"recorded twice: {check_id}")
        recorded[check_id] = recorded.get(check_id, True) and check["passed"] is True
    found += [f"failed: {i}" for i, passed in recorded.items() if not passed]
    found += [f"missing: {i}" for i in required if i not in recorded]
    found += [f"unverified: {name}" for name, held in conditions.items() if held is not True]
    return found


def exit_code(found: list[str]) -> int:
    return 0 if not found else 1


def stack_cleaned(teardown: Mapping[str, Any] | None) -> bool:
    """A private native stack: every owned port closed and the private directory gone."""

    return (
        teardown is not None
        and "error" not in teardown
        and teardown.get("ports_closed") is True
        and teardown.get("private_directory_removed") is True
    )


def cluster_removed(teardown: Mapping[str, Any] | None) -> bool:
    """The owned cluster: node, network and private directory each confirmed removed."""

    if teardown is None or "error" in teardown:
        return False
    return all(
        teardown.get(key) == "removed" for key in ("cluster", "network", "private_directory")
    )


def inventory_unchanged(comparison: Mapping[str, Any] | None) -> bool:
    """Shared containers, networks, images and kind clusters equal before and after."""

    if comparison is None:
        return False
    clusters = comparison.get("kind_clusters")
    if not isinstance(clusters, list) or len(clusters) != 2 or clusters[0] != clusters[1]:
        return False
    for key in ("containers", "networks", "images"):
        entry = comparison.get(key)
        if not isinstance(entry, Mapping) or entry.get("unchanged") is not True:
            return False
    return True


def no_intent_control(observed: Mapping[str, Any]) -> tuple[bool, list[str]]:
    """Judge the Jobs negative control: a live, non-fencing writer past its lease.

    The control counts only if it demonstrated both a live writer (paused before
    submit, its pod still running when reconciled) and an expired lease (the mission
    recovering with an unknown effect). Settling that writer as retryable is a failure
    whatever the target later shows (#73). The safe outcome keeps the work blocked
    with no new generation, submission or effect until the writer returns; after it
    returns, reconciliation finds the effect and the mission completes with exactly
    one submission and one effect.
    """

    reasons: list[str] = []
    if observed.get("writer_paused_before_submit") is not True:
        reasons.append("no live writer: the pause before submit was not observed")
    if observed.get("writer_running_at_reconcile") is not True:
        reasons.append("no live writer: its pod was not running when reconciled")
    if observed.get("lease_expired") is not True:
        reasons.append("lease expiry not demonstrated")
    first = observed.get("first_reconcile") or {}
    if first.get("decision") == "retry" or first.get("proof") == "no_intent":
        reasons.append("a live external writer was settled as retryable (#73)")
    else:
        before = observed.get("before_resume") or {}
        if first.get("result") == "present":
            reasons.append("the effect was reported present before the writer submitted")
        if before.get("mission_state") == "completed":
            reasons.append("the mission completed before the writer returned")
        if before.get("generations") != [1]:
            reasons.append("a new generation was claimed while the writer was out")
        if before.get("jobs") != 1:
            reasons.append("another Job started while the writer was out")
        if before.get("submissions") != 0 or before.get("effects") != 0:
            reasons.append("the target saw a submission or effect before the writer returned")
        if before.get("hold") != "active":
            reasons.append("the work hold was not retained while blocked")
        after = observed.get("after_resume") or {}
        final = after.get("reconcile") or {}
        if final.get("result") != "present" or final.get("decision") != "completed":
            reasons.append("the returned writer's effect was not reconciled as present")
        if after.get("mission_state") != "completed":
            reasons.append("the mission did not complete after the writer returned")
    after = observed.get("after_resume") or {}
    if after.get("submissions") != 1 or after.get("effects") != 1:
        reasons.append("the target did not end with exactly one submission and one effect")
    return not reasons, reasons


def cluster_conditions(
    report: dict[str, Any], teardown_failures: dict[str, str]
) -> dict[str, bool]:
    """Safety conditions that must each be positively verified for a passing run."""

    guard = report.get("guard") or {}
    return {
        "teardown_phases_completed": not teardown_failures,
        "cluster_removed": cluster_removed(report.get("teardown")),
        "platform_cleaned": stack_cleaned(report.get("platform_teardown")),
        "bounds_held": bool(guard) and guard.get("stopped") is None,
        "shared_inventory_unchanged": inventory_unchanged(report.get("inventory")),
        "driver_clean": report.get("driver_errors") == [],
    }
