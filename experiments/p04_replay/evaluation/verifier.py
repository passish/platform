"""Independent verification of one replay run (#111, prepared for #112).

Inputs are the replayer's plain run record and the recorder's events for that run. The
verifier imports neither the learner nor the replayer nor the targets. It checks that
the record matches what was really sent, that the business effect happened exactly
once (or, for a claimed failure, that it really did not happen), that the dataset was
fresh and that cleanup restored the starting records.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from experiments.p04_replay.evaluation.expectations import EXPECTATIONS, Expectation, Sent
from experiments.p04_replay.evaluation.recorder import Event, Snapshot, fingerprint

__all__ = ["Verification", "distinct", "verify"]


@dataclass(frozen=True, slots=True)
class Verification:
    run: str
    claimed: str
    verdict: str  # verified, regression, automation, refused or disputed
    checks: Mapping[str, bool]
    problems: tuple[str, ...]
    initial: str

    @property
    def passed(self) -> bool:
        return self.verdict == "verified"

    def record(self) -> dict[str, object]:
        return {
            "run": self.run,
            "claimed": self.claimed,
            "verdict": self.verdict,
            "checks": dict(self.checks),
            "problems": list(self.problems),
        }


def _created(before: Snapshot, after: Snapshot) -> dict[str, int]:
    return {
        name: len(after[name]) - len(before[name])
        for name in after
        if len(after[name]) != len(before[name])
    }


def _sent(acts: Sequence[Event]) -> Sent:
    rows = tuple(
        a.locator.removeprefix("row:")
        for a in acts
        if a.locator.startswith("row:") and not a.raised
    )
    inputs: dict[str, str] = {}
    for act in acts:
        if not act.raised:
            inputs.update(act.inputs)
    return Sent(rows, inputs)


def _consistent(record: Mapping[str, object], acts: Sequence[Event]) -> bool:
    steps = record.get("steps")
    if not isinstance(steps, list):
        return False
    done = [a for a in acts if not a.raised]
    if len(done) != len(steps) or len(acts) - len(done) > 1:
        return False
    for act, step in zip(done, steps, strict=True):
        if not isinstance(step, dict):
            return False
        inputs = tuple(tuple(pair) for pair in step.get("inputs", []))
        if act.locator != step.get("locator") or act.inputs != inputs:
            return False
    return True


def verify(
    record: Mapping[str, object],
    events: Sequence[Event],
    references: Mapping[str, Snapshot],
    expectations: Mapping[str, Expectation] = EXPECTATIONS,
) -> Verification:
    run, claimed = str(record.get("id")), str(record.get("status"))
    resets = [e for e in events if e.kind == "reset"]
    acts = [e for e in events if e.kind == "act"]
    if claimed == "refused":
        untouched = not acts and all(e.before == e.after for e in resets[1:])
        verdict = "refused" if untouched else "disputed"
        issues = () if untouched else ("refused run touched the target",)
        return Verification(run, claimed, verdict, {"untouched": untouched}, issues, "")
    if not resets:
        return Verification(run, claimed, "disputed", {}, ("no reset observed",), "")
    initial = resets[0].after
    after = acts[-1].after if acts else initial
    problems: list[str] = []
    checks: dict[str, bool] = {}
    checks["consistent"] = _consistent(record, acts) and resets[0].dataset == record.get("dataset")
    checks["fresh"] = resets[0].dataset not in references and all(
        initial != snapshot for snapshot in references.values()
    )
    cleaned = record.get("cleaned") is True and len(resets) >= 2
    checks["cleanup"] = cleaned and resets[-1].after == initial
    expectation = expectations.get(str(record.get("goal")))
    created = _created(initial, after)
    raised = any(a.raised for a in acts)
    if expectation is None:
        problems.append(f"no evaluator expectation for {record.get('goal')}")
        effect: list[str] = ["unknown"]
        checks["single_write"] = False
    else:
        effect = expectation.check(_sent(acts), initial, after)
        allowed = expectation.creates if not raised and claimed == "passed" else {}
        checks["single_write"] = all(
            count <= allowed.get(name, 0) for name, count in created.items()
        )
    if not checks["single_write"]:
        problems.append(f"unexpected writes {created}")
    for name in ("consistent", "fresh", "cleanup"):
        if not checks[name]:
            problems.append(f"{name} check failed")
    checks["effect"] = not effect
    if raised or claimed == "inconclusive":
        verdict = "automation" if initial == after else "disputed"
    elif claimed == "passed":
        verdict = "verified" if not effect else "disputed"
        problems.extend(effect)
    elif claimed == "failed":
        verdict = "regression" if effect and initial == after else "disputed"
    else:
        verdict = "disputed"
    if verdict in ("verified", "regression", "automation") and not all(
        checks[name] for name in ("consistent", "fresh", "cleanup", "single_write")
    ):
        verdict = "disputed"
    return Verification(run, claimed, verdict, checks, tuple(problems), fingerprint(initial))


def distinct(verifications: Iterable[Verification]) -> bool:
    """True when every verified run started from different target records."""
    starts = [v.initial for v in verifications if v.passed]
    return len(starts) == len(set(starts))
