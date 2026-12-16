"""Deterministic proposer adapter: a fixed plan per goal. It stands in for an agent; no model."""

from collections.abc import Mapping, Sequence

from .domain import FactValue, Goal, Observation, Proposal, Task

PLANS: Mapping[Goal, Sequence[tuple[str, Mapping[str, FactValue]]]] = {
    Goal.PURCHASE: (
        ("open_catalog", {}),
        ("add_item", {"quantity": 2, "sku": "mug"}),
        ("checkout", {}),
        ("read_inventory", {"sku": "mug"}),
    ),
    Goal.RESERVE_CANCEL: (
        ("read_availability", {}),
        ("reserve", {"slot": "slot-09"}),
        ("cancel", {"slot": "slot-09"}),
        ("read_availability", {}),
    ),
}


class ScriptedProposer:
    def propose(self, task: Task, completed: int, last: Observation | None) -> Proposal | None:
        plan = PLANS[task.goal]
        if completed >= len(plan):
            return None
        action, args = plan[completed]
        return Proposal(action, task.target, args)
