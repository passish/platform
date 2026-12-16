"""Hosted follow-up shape: the holdout schedule restricted to its unrun hosted attempts.

Holdout-1 (freeze 5) stopped its hosted path after one provider failure, so only attempt 1
of the hosted arms ran in full. The follow-up runs, once, exactly the cells the original
schedule planned for ``hosted-b-off`` and ``hosted-b-enforce`` in attempts 2 and 3:
10 cases x 2 attempts x 2 arms = 40 runs and 20 pairs, with new run and case IDs.

The original schedule is the #86 ``plan_runs`` over all four arms in their frozen order
and 3 repeats: cases shift by repeat, and arm order rotates by ``(repeat + index)``. The
stager rebuilds that full plan and keeps only the follow-up cells with their original
``order`` and ``attempt``. ``schedule_problems`` checks, from the host schedule alone,
that every kept run sits exactly where that rotation put it.

Readiness reuses ``audit.readiness`` (rules ``p03-holdout-readiness-2``: exact planned runs
and pairs, each once, valid and comparable) after its own fixed-shape check, because the
frozen rules know only the preflight and holdout shapes. Nothing here imports the host,
a browser or a provider.
"""

from collections import Counter
from typing import Any

from .arms import ARMS, PROVIDER, Arm, Provider

LABEL = "p03-holdout-followup-1"
HOSTED_ARMS = tuple(a for a in ARMS if PROVIDER[a] is Provider.HOSTED)
ATTEMPTS = (2, 3)
ORIGINAL = {"cases": 10, "repeats": 3, "arms": len(ARMS)}
SHAPE = {"cases": 10, "attempts": list(ATTEMPTS), "arms": 2, "runs": 40, "pairs": 20}
HOSTED_CALL_CAP = 400  # 40 journeys x 10 requests; never more.
READINESS_SHAPE = f"{LABEL}:40-runs-20-pairs"


def original_position(order: int) -> tuple[int, int, int]:
    """(repeat, rotated case index, arm slot) of a run in the 120-run original plan."""
    per_repeat = ORIGINAL["cases"] * ORIGINAL["arms"]
    return order // per_repeat, (order % per_repeat) // ORIGINAL["arms"], order % ORIGINAL["arms"]


def rotated_arm(repeat: int, index: int, slot: int) -> Arm:
    turn = (repeat + index) % len(ARMS)
    return (ARMS[turn:] + ARMS[:turn])[slot]


def rotation_problems(schedule: list[dict[str, Any]]) -> list[str]:
    """Every run must sit where the original rotation put its case, attempt and arm."""
    base: dict[str, set[int]] = {}
    for run in schedule:
        order = run.get("order")
        if not isinstance(order, int) or not 0 <= order < 120:  # noqa: PLR2004
            return ["schedule_rotation"]
        repeat, index, slot = original_position(order)
        if repeat + 1 != run.get("attempt") or rotated_arm(repeat, index, slot).value != run.get(
            "configuration"
        ):
            return ["schedule_rotation"]
        base.setdefault(str(run.get("case_id")), set()).add(
            (index + repeat) % ORIGINAL["cases"]
        )  # The case's place in the unshifted list.
    places = [next(iter(v)) for v in base.values() if len(v) == 1]
    if len(places) != len(base) or len(set(places)) != len(places):
        return ["schedule_rotation"]
    return []


def schedule_problems(schedule: list[dict[str, Any]]) -> list[str]:
    """The staged host schedule must have exactly the follow-up shape and rotation."""
    problems = []
    if len(schedule) != SHAPE["runs"]:
        problems.append("schedule_runs")
    if len({r.get("run_id") for r in schedule}) != len(schedule):
        problems.append("schedule_run_ids")
    if len({r.get("order") for r in schedule}) != len(schedule):
        problems.append("schedule_orders")
    cells = {(r.get("case_id"), r.get("attempt"), r.get("configuration")) for r in schedule}
    if len(cells) != len(schedule):
        problems.append("schedule_cells")
    if len({r.get("case_id") for r in schedule}) != SHAPE["cases"]:
        problems.append("schedule_cases")
    if {r.get("attempt") for r in schedule} != set(ATTEMPTS):
        problems.append("schedule_attempts")
    per_arm = Counter(r.get("configuration") for r in schedule)
    per = SHAPE["cases"] * len(ATTEMPTS)
    if set(per_arm) != {a.value for a in HOSTED_ARMS} or set(per_arm.values()) != {per}:
        problems.append("schedule_arms")
    pairs: dict[tuple[Any, Any], set[Any]] = {}
    seeds: dict[tuple[Any, Any], set[Any]] = {}
    for r in schedule:
        key = (r.get("case_id"), r.get("attempt"))
        pairs.setdefault(key, set()).add(r.get("configuration"))
        seeds.setdefault(key, set()).add(r.get("seed_base"))
    if len(pairs) != SHAPE["pairs"] or any(
        v != {a.value for a in HOSTED_ARMS} for v in pairs.values()
    ):
        problems.append("schedule_pairs")
    if any(len(s) != 1 for s in seeds.values()):
        problems.append("schedule_seeds")
    return problems + rotation_problems(schedule)


def restrict(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The follow-up cells of a full original plan, with their original fields."""
    hosted = {a.value for a in HOSTED_ARMS}
    return [r for r in runs if r["configuration"] in hosted and r["attempt"] in ATTEMPTS]


def readiness(
    plan: list[dict[str, Any]], entries: list[dict[str, Any]], pairs: list[dict[str, Any]]
) -> dict[str, Any]:
    """Readiness rules 2 over the fixed follow-up shape (40 runs, 20 hosted pairs)."""
    from . import audit  # noqa: PLC0415 - evaluator side only.

    found = audit.readiness("control", plan, entries, pairs)  # Shape-free rules 2.
    reasons = set(found["reasons"])
    if len(plan) != SHAPE["runs"]:
        reasons.add("plan_run_count")
    if found["planned_pairs"] != SHAPE["pairs"]:
        reasons.add("plan_pair_count")
    if {r.get("arm") for r in plan} != {a.value for a in HOSTED_ARMS}:
        reasons.add("plan_arms")
    if {r.get("attempt") for r in plan} != set(ATTEMPTS):
        reasons.add("plan_attempts")
    if len({r.get("case_key") for r in plan}) != SHAPE["cases"]:
        reasons.add("plan_cases")
    if any(p.get("provider") != Provider.HOSTED.value for p in pairs):
        reasons.add("pair_provider")
    return found | {
        "shape": READINESS_SHAPE,
        "ready": not reasons,
        "reasons": sorted(reasons),
    }
