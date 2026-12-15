"""Pure evaluation of approvals raised while placement was down (no I/O, unit-tested).

Acceptance is read from each instance's own history. A missing acceptance is
inconclusive and is never re-approved by the harness, so the scenario cannot pass
unless every instance accepted exactly one approval.
"""

from typing import Any

Check = tuple[str, bool, object]


def approvals(history: list[str]) -> list[str]:
    """Timestamps of approve events in a ``ctl history`` list (``id:TYPE:name:ts``)."""
    return [h.split(":", 3)[3] for h in history if ":EVENT_RAISED:approve:" in h]


def evaluate(
    instances: list[str], histories: dict[str, list[str]], rows: list[dict[str, Any]]
) -> tuple[list[Check], list[str]]:
    """Return checks and the inconclusive instances (no recorded approval)."""
    raised = {i: approvals(histories.get(i, [])) for i in instances}
    accepted = [i for i in instances if raised[i]]
    inconclusive = [i for i in instances if not raised[i]]
    per = {(r["instance_id"], r["step"]): r for r in rows}

    def effects(i: str, step: str) -> int:
        return int(per[(i, step)]["effects"]) if (i, step) in per else 0

    def attempts(i: str, step: str) -> int:
        return int(per[(i, step)]["attempts"]) if (i, step) in per else 0

    checks: list[Check] = [
        (
            "every switch instance accepted its approval",
            bool(instances) and not inconclusive,
            {"accepted": accepted, "inconclusive": inconclusive},
        ),
        (
            "exactly one recorded approval per instance",
            bool(instances) and all(len(raised[i]) == 1 for i in instances),
            {i: len(raised[i]) for i in instances},
        ),
        (
            "exactly one prepare effect per instance",
            bool(instances) and all(effects(i, "prepare") == 1 for i in instances),
            {i: effects(i, "prepare") for i in instances},
        ),
        (
            "exactly one commit effect per approved instance",
            bool(accepted) and all(effects(i, "commit") == 1 for i in accepted),
            {i: effects(i, "commit") for i in accepted},
        ),
        (
            "no commit attempt or effect without a recorded approval",
            all(attempts(i, "commit") == 0 and effects(i, "commit") == 0 for i in inconclusive),
            {i: (attempts(i, "commit"), effects(i, "commit")) for i in inconclusive},
        ),
    ]
    return checks, inconclusive
