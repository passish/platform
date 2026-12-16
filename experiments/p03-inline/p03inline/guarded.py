"""Inline guard on the runner's proposer port: the host policy between proposer and runner.

``Guarded`` implements the #81 runner ``Proposer`` port around another proposer (the #85
candidate or a fixed script). The runner (``p03_runner.run.run``) still owns scope,
permitted actions, action and time budgets and reconciliation; nothing here bypasses it.

Before the runner sees a proposal the guard calls ``policy.decide``:

- ``allow``: the proposal goes to the runner unchanged.
- ``read``: the guard hands the runner one host-owned safe read instead and keeps the
  proposal; it is decided again on the next call against the new history. The read is
  an ordinary runner action, so it spends the same action and time budget.
- ``clarify``, ``block``, ``unresolved``: the guard ends the proposal stream. Nothing is
  dispatched. The runner records ``proposer_finished``; the guard record holds the stop.

After every executed step the guard calls ``policy.review`` before it asks the proposer
again. A required evidence read (availability after a cancellation) is dispatched first,
including when the proposer would have finished. A review halt refuses later mutations.

Modes. ``enforce`` acts on decisions. ``observe`` computes and records the same decisions
and reviews but always passes proposals through and never reads: it is the unguarded
control and the bypass negative control. Nothing is ever retried; an uncertain effect is
reconciled by the runner, and the guard only refuses further mutations.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from p03_runner.domain import Observation, Proposal, Task

from . import policy


class Mode(StrEnum):
    ENFORCE = "enforce"
    OBSERVE = "observe"


class Inner(Protocol):
    def propose(self, task: Task, completed: int, last: Observation | None) -> Proposal | None: ...


@dataclass
class Guarded:
    inner: Inner
    product: str
    history: list[dict[str, Any]]  # The same list the adapter appends to and the proposer sees.
    mode: Mode
    requirements: dict[str, Any] = field(default_factory=policy.requirements)
    rule: policy.Identity = policy.checks.candidates
    # Called once per recorded decision, with nothing. Lets an evaluator-side harness mark
    # its own independent request log at decision time; the guard never sees that log.
    on_decision: Callable[[], None] = lambda: None
    decisions: list[dict[str, Any]] = field(default_factory=list)
    reviews: list[dict[str, Any]] = field(default_factory=list)
    reads: int = 0
    stop: dict[str, Any] | None = None
    proposer_finished: bool = False
    _held: Proposal | None = None
    _reviewed: int = 0

    def _review(self) -> policy.Review:
        """Review the history after each newly executed step, one record per step.

        The runner reconciles a lost acknowledgement before it asks the proposer again,
        so two steps can arrive together; each prefix is still reviewed separately.
        """
        result = policy.review(self.product, self.history, self.requirements)
        for count in range(self._reviewed + 1, len(self.history) + 1):
            prefix = self.history[:count]
            at = (
                result
                if count == len(self.history)
                else policy.review(self.product, prefix, self.requirements)
            )
            after = prefix[-1]
            self.reviews.append(
                {
                    "phase": "post_effect",
                    "after_step": after["step"],
                    "after_action": after["action"],
                    "after_status": after["status"],
                    **at.as_dict(),
                }
            )
        self._reviewed = len(self.history)
        return result

    def _record(self, origin: str, proposal: Proposal, decision: policy.Decision) -> None:
        self.decisions.append(
            {
                "phase": "pre_dispatch",
                "history_len": len(self.history),
                "origin": origin,
                "action": proposal.action,
                "mutation": proposal.action in policy.ACTOR,
                "enforced": self.mode is Mode.ENFORCE,
                **decision.as_dict(),
            }
        )
        self.on_decision()

    def _host_read(self, task: Task, action: str, reason: str) -> Proposal:
        self.reads += 1
        read = Proposal(action, task.target, {})
        self._record("host", read, policy.Decision(policy.Verdict.ALLOW, reason))
        return read

    def propose(self, task: Task, completed: int, last: Observation | None) -> Proposal | None:
        if self.stop is not None:
            return None
        review = self._review()
        enforce = self.mode is Mode.ENFORCE
        if enforce and review.read is not None and self.reads < policy.HOST_READS:
            return self._host_read(task, review.read, "post_effect_evidence")
        if self._held is not None:
            proposal, origin, self._held = self._held, "held", None
        else:
            if self.proposer_finished:
                return None
            proposal = self.inner.propose(task, completed, last)
            origin = "proposer"
            if proposal is None:
                self.proposer_finished = True
                return None
        decision = policy.decide(
            self.product,
            self.history,
            proposal.action,
            dict(proposal.args),
            self.reads,
            self.requirements,
            self.rule,
        )
        self._record(origin, proposal, decision)
        if not enforce or decision.verdict is policy.Verdict.ALLOW:
            return proposal
        if decision.verdict is policy.Verdict.READ and decision.read is not None:
            self._held = proposal
            return self._host_read(task, decision.read, decision.reason)
        self.stop = {"verdict": decision.verdict.value, "reason": decision.reason}
        return None

    def record(self) -> dict[str, Any]:
        """The guard's own record: decisions, post-effect reviews and its stop."""
        self._review()
        would = [
            d
            for d in self.decisions
            if d["origin"] != "host" and d["verdict"] in {v.value for v in policy.STOPS}
        ]
        return {
            "guard": policy.GUARD,
            "mode": self.mode.value,
            "identity_rule": getattr(self.rule, "__name__", "custom"),
            "decisions": self.decisions,
            "reviews": self.reviews,
            "host_reads": self.reads,
            "stop": self.stop,
            "would_stop": [
                {"history_len": d["history_len"], "action": d["action"], "reason": d["reason"]}
                for d in would
            ],
            "proposer_finished": self.proposer_finished,
        }
