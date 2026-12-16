"""Candidate-visible input boundary of the #92 detector.

The #85 candidate saw, per request, the history of executed actions with their observed
status and facts (``p03agent.adapter.BrowserTarget.history``). The host record keeps the
same information as runner v2 envelopes: actions in ``runner_output`` and observations in
``runner_input``. This module rebuilds exactly that history and nothing else.

It reads two fields of a host record: ``runner_input`` and ``runner_output``. From them it
keeps, per observed step, the action name, its arguments, the observation status and the
facts, and the product named by the task envelope. Every other field of the host record
(identifiers, configuration, the candidate's report, stop reasons, telemetry, digests) is
never read. A denied proposal has no observation, so the candidate never saw it, and it is
not part of the history either.
"""

from typing import Any

PRODUCTS = ("shop", "booking")
STATUSES = ("ok", "rejected", "unacknowledged", "ambiguous", "cancelled")


class NotVisible(ValueError):
    """The record does not contain a well-formed candidate-visible history."""


def _envelopes(record: dict[str, Any], field: str) -> list[dict[str, Any]]:
    value = record.get(field)
    if not isinstance(value, list) or not all(isinstance(e, dict) for e in value):
        raise NotVisible(field)
    return value


def history(record: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """``(product, steps)`` with steps ``{step, action, args, status, facts}`` in step order."""
    inputs = _envelopes(record, "runner_input")
    outputs = _envelopes(record, "runner_output")
    tasks = [e for e in inputs if e.get("kind") == "task"]
    if len(tasks) != 1 or tasks[0].get("product") not in PRODUCTS:
        raise NotVisible("task")
    product = str(tasks[0]["product"])
    actions: dict[int, dict[str, Any]] = {}
    for event in outputs:
        if event.get("kind") != "action":
            continue
        payload = event.get("payload")
        step = event.get("step")
        if type(step) is not int or not isinstance(payload, dict):
            raise NotVisible("action")
        name, args = payload.get("action"), payload.get("args")
        if not isinstance(name, str) or not isinstance(args, dict):
            raise NotVisible("action")
        actions[step] = {"action": name, "args": dict(args)}
    steps: list[dict[str, Any]] = []
    for event in inputs:
        if event.get("kind") != "observation":
            continue
        step, payload = event.get("step"), event.get("payload")
        if type(step) is not int or step not in actions or not isinstance(payload, dict):
            raise NotVisible("observation")
        status, facts = payload.get("status"), payload.get("facts")
        if status not in STATUSES or not isinstance(facts, dict):
            raise NotVisible("observation")
        steps.append({"step": step, **actions[step], "status": status, "facts": dict(facts)})
    numbers = [s["step"] for s in steps]
    if numbers != sorted(set(numbers)):
        raise NotVisible("order")
    return product, steps
