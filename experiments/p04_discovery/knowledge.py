"""Hypotheses, questions, clarification and assertion gating (frozen learner contract).

Source statements, observations, feedback and decisions are written as scoped claims
to the ADR 0030 journal under distinct keys, so a query returns every alternative with
its provenance. A question keeps competing explanations, sources, impact, optional owner
and confidence. Only an actor granted authority for the exact subject (or for the whole
scope with ``*``) can record a decision; any other answer stays feedback. The
experiment trusts the caller-supplied actor, as ADR 0030 states.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import StrEnum

from experiments.p04_learning.claims import Claim, Journal, Kind, Scope

__all__ = [
    "Answer",
    "AnswerOutcome",
    "Assertion",
    "AssertionKind",
    "Bound",
    "Confidence",
    "Hypothesis",
    "HypothesisStatus",
    "Knowledge",
    "Question",
    "QuestionStatus",
    "Result",
    "Verdict",
]

EVERY_SUBJECT = "*"
_HORIZON = 10**9


def _text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonblank string")


class Bound(StrEnum):
    MAX = "max"
    MIN = "min"


class HypothesisStatus(StrEnum):
    OPEN = "open"
    SUPPORTED = "supported"
    REFUTED = "refuted"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class Hypothesis:
    """A bounded-rule explanation and the conditions it was tested under."""

    key: str
    subject: str
    bound: Bound
    value: int
    origin: str
    status: HypothesisStatus
    support: tuple[str, ...] = ()
    counter: tuple[str, ...] = ()
    conditions: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _text("key", self.key)
        _text("subject", self.subject)
        _text("origin", self.origin)
        if not isinstance(self.bound, Bound) or not isinstance(self.status, HypothesisStatus):
            raise ValueError("bound and status must be enum members")
        if type(self.value) is not int:
            raise ValueError("value must be an integer")

    @property
    def claim(self) -> str:
        return f"{self.bound} {self.value}"


class Confidence(StrEnum):
    """Qualitative only: no numeric score is invented for a contested subject."""

    UNCORROBORATED = "uncorroborated"
    OBSERVATION_FAVORS_ONE = "observation favors one explanation"


class QuestionStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"


@dataclass(frozen=True, slots=True)
class Question:
    key: str
    revision: int
    scope: Scope
    subject: str
    explanations: tuple[str, ...]
    sources: tuple[str, ...]
    impact: tuple[str, ...]
    owner: str | None
    confidence: Confidence
    interpretation: str | None
    status: QuestionStatus
    decision: str | None = None


class AssertionKind(StrEnum):
    POSTCONDITION = "postcondition"
    BOUND = "bound"


@dataclass(frozen=True, slots=True)
class Assertion:
    """A candidate business assertion; identity is separate from any procedure."""

    key: str
    kind: AssertionKind
    description: str
    subjects: tuple[str, ...]
    demonstration: int
    expected: str

    def __post_init__(self) -> None:
        _text("key", self.key)
        _text("description", self.description)
        _text("expected", self.expected)
        if not isinstance(self.kind, AssertionKind):
            raise ValueError("kind must be an AssertionKind")


class Verdict(StrEnum):
    READY = "ready"
    BLOCKED = "blocked"
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class Result:
    assertion: str
    release: str
    verdict: Verdict
    reasons: tuple[str, ...]
    evidence: tuple[str, ...]
    tick: int


class AnswerOutcome(StrEnum):
    APPROVED = "approved"
    FEEDBACK = "feedback"


@dataclass(frozen=True, slots=True)
class Answer:
    outcome: AnswerOutcome
    claim: Claim
    question: Question


class Knowledge:
    """Scoped BC03/BC04 state for one discovery session."""

    __slots__ = (
        "_assertions",
        "_grants",
        "_hypotheses",
        "_questions",
        "_results",
        "_tick",
        "journal",
        "queue",
        "scope",
    )

    def __init__(self, scope: Scope) -> None:
        if not isinstance(scope, Scope):
            raise ValueError("scope must be a Scope")
        self.scope = scope
        self.journal = Journal()
        self.queue: list[str] = []
        self._tick = 0
        self._hypotheses: dict[str, Hypothesis] = {}
        self._questions: dict[str, list[Question]] = {}
        self._assertions: dict[str, Assertion] = {}
        self._results: list[Result] = []
        self._grants: dict[str, set[str]] = {}

    # time -----------------------------------------------------------------
    def tick(self) -> int:
        self._tick += 1
        return self._tick

    # claims ---------------------------------------------------------------
    def _revision(self, key: str, subject: str) -> tuple[int, str | None]:
        for claim in self.journal.view(self.scope, subject, effective=_HORIZON, recorded=_HORIZON):
            if claim.key == key:
                return claim.revision, claim.value
        return 0, None

    def claim(self, *, key: str, subject: str, value: str, kind: Kind, source: str) -> Claim | None:
        """Append a non-approved claim revision when its value changed."""
        if kind is Kind.APPROVED:
            raise ValueError("approved claims are written only through answer()")
        revision, current = self._revision(key, subject)
        if current == value:
            return None
        tick = self.tick()
        claim = Claim(self.scope, key, revision + 1, subject, value, kind, source, tick, tick)
        self.journal.append(claim, expected=revision)
        return claim

    def alternatives(self, subject: str) -> tuple[Claim, ...]:
        return self.journal.view(self.scope, subject, effective=_HORIZON, recorded=_HORIZON)

    def decision(self, subject: str) -> tuple[Bound, int] | None:
        for claim in self.alternatives(subject):
            if claim.key == f"decision:{subject}" and claim.kind is Kind.APPROVED:
                bound, value = claim.value.split(" ")
                return Bound(bound), int(value)
        return None

    def decision_revision(self, subject: str) -> int:
        return self._revision(f"decision:{subject}", subject)[0]

    # hypotheses -----------------------------------------------------------
    def hypothesize(self, hypothesis: Hypothesis) -> Hypothesis:
        if not isinstance(hypothesis, Hypothesis):
            raise ValueError("hypothesis must be a Hypothesis")
        self._hypotheses[hypothesis.key] = hypothesis
        return hypothesis

    def hypothesis(self, key: str) -> Hypothesis:
        return self._hypotheses[key]

    def hypotheses(self, subject: str | None = None) -> tuple[Hypothesis, ...]:
        return tuple(
            hypothesis
            for _, hypothesis in sorted(self._hypotheses.items())
            if subject is None or hypothesis.subject == subject
        )

    # authority ------------------------------------------------------------
    def grant(self, actor: str, subject: str) -> None:
        """Register knowledge-owner authority for one subject, or ``*`` for the scope."""
        _text("actor", actor)
        _text("subject", subject)
        self._grants.setdefault(subject, set()).add(actor)

    def authorized(self, actor: str, subject: str) -> bool:
        return actor in self._grants.get(subject, set()) or actor in self._grants.get(
            EVERY_SUBJECT, set()
        )

    def _owner(self, subject: str) -> str | None:
        owners = sorted(self._grants.get(subject, set()))
        return owners[0] if owners else None

    # questions ------------------------------------------------------------
    def question(self, key: str) -> Question:
        return self._questions[key][-1]

    def question_history(self, key: str) -> tuple[Question, ...]:
        return tuple(self._questions.get(key, ()))

    def questions(self, status: QuestionStatus | None = None) -> tuple[Question, ...]:
        return tuple(
            history[-1]
            for _, history in sorted(self._questions.items())
            if status is None or history[-1].status is status
        )

    def open_for(self, subject: str) -> Question | None:
        for history in self._questions.values():
            if history[-1].subject == subject and history[-1].status is QuestionStatus.OPEN:
                return history[-1]
        return None

    def reconcile(self, subject: str) -> Question | None:
        """Open or refresh a question when explanations for a subject disagree."""
        hypotheses = self.hypotheses(subject)
        claims = {hypothesis.claim for hypothesis in hypotheses}
        if len(claims) < 2:
            return None
        key = f"question:{subject}"
        history = self._questions.get(key, [])
        explanations = tuple(hypothesis.key for hypothesis in hypotheses)
        supported = {
            hypothesis.claim
            for hypothesis in hypotheses
            if hypothesis.status is HypothesisStatus.SUPPORTED
        }
        interpretation = None
        if len(supported) == 1:
            interpretation = next(
                hypothesis.key
                for hypothesis in hypotheses
                if hypothesis.status is HypothesisStatus.SUPPORTED
            )
        content = Question(
            key=key,
            revision=len(history) + 1,
            scope=self.scope,
            subject=subject,
            explanations=explanations,
            sources=tuple(sorted({hypothesis.origin for hypothesis in hypotheses})),
            impact=tuple(
                assertion.key
                for _, assertion in sorted(self._assertions.items())
                if subject in assertion.subjects
            ),
            owner=self._owner(subject),
            confidence=(
                Confidence.OBSERVATION_FAVORS_ONE if interpretation else Confidence.UNCORROBORATED
            ),
            interpretation=interpretation,
            status=history[-1].status if history else QuestionStatus.OPEN,
            decision=history[-1].decision if history else None,
        )
        if history and replace(history[-1], revision=content.revision) == content:
            return history[-1]
        self._questions.setdefault(key, []).append(content)
        return content

    def answer(self, question: str, explanation: str, *, actor: str, read: int) -> Answer:
        """Record a clarification; only authorized actors create a decision revision.

        ``read`` is the decision revision the actor read (0 when none). A late correction
        names the current revision; a stale one is rejected by the journal.
        """
        _text("actor", actor)
        current = self.question(question)
        if explanation not in current.explanations:
            raise ValueError("answer must choose one of the competing explanations")
        chosen = self._hypotheses[explanation]
        tick = self.tick()
        if not self.authorized(actor, current.subject):
            key = f"feedback:{current.subject}:{actor}"
            revision, _ = self._revision(key, current.subject)
            claim = Claim(
                self.scope,
                key,
                revision + 1,
                current.subject,
                chosen.claim,
                Kind.OBSERVED,
                f"feedback:{actor}",
                tick,
                tick,
            )
            self.journal.append(claim, expected=revision)
            return Answer(AnswerOutcome.FEEDBACK, claim, current)
        claim = Claim(
            self.scope,
            f"decision:{current.subject}",
            read + 1,
            current.subject,
            chosen.claim,
            Kind.APPROVED,
            f"clarification:{actor}",
            tick,
            tick,
        )
        self.journal.append(claim, expected=read, authority=(self.scope, current.subject))
        resolved = replace(
            current,
            revision=current.revision + 1,
            status=QuestionStatus.RESOLVED,
            decision=explanation,
        )
        self._questions[question].append(resolved)
        for assertion in resolved.impact:
            if assertion not in self.queue:
                self.queue.append(assertion)
        return Answer(AnswerOutcome.APPROVED, claim, resolved)

    # assertions -----------------------------------------------------------
    def propose(self, assertion: Assertion) -> Assertion:
        existing = self._assertions.get(assertion.key)
        if existing is not None and existing != assertion:
            raise ValueError(f"{assertion.key}: assertion identity is fixed once proposed")
        self._assertions[assertion.key] = assertion
        return assertion

    def assertion(self, key: str) -> Assertion:
        return self._assertions[key]

    def assertions(self) -> tuple[Assertion, ...]:
        return tuple(assertion for _, assertion in sorted(self._assertions.items()))

    def gate(self, key: str) -> tuple[Verdict, tuple[str, ...]]:
        """BLOCKED while a subject has an open question or no approved decision."""
        reasons: list[str] = []
        for subject in self._assertions[key].subjects:
            question = self.open_for(subject)
            if question is not None:
                reasons.append(question.key)
            elif self.decision(subject) is None:
                reasons.append(f"unapproved:{subject}")
        return (Verdict.BLOCKED if reasons else Verdict.READY), tuple(reasons)

    def record(self, result: Result) -> Result:
        self._results.append(result)
        if result.verdict in (Verdict.PASSED, Verdict.FAILED) and result.assertion in self.queue:
            self.queue.remove(result.assertion)
        return result

    def results(self, release: str | None = None) -> tuple[Result, ...]:
        return tuple(
            result for result in self._results if release is None or result.release == release
        )

    def latest(self, key: str, release: str) -> Result | None:
        found = [
            result
            for result in self._results
            if (result.assertion, result.release)
            == (
                key,
                release,
            )
        ]
        return found[-1] if found else None

    def subjects(self) -> tuple[str, ...]:
        return tuple(sorted({hypothesis.subject for hypothesis in self._hypotheses.values()}))


def unique(items: Iterable[str]) -> tuple[str, ...]:
    """Order-preserving de-duplication used for evidence id lists."""
    return tuple(dict.fromkeys(items))
