"""BC06 admission rules: bounded work, opt-in policies and fair scheduling (#44).

Framework-free. Explicit requests and policy occurrences describe the same bounded
``WorkSpec``; the application computes its work fingerprint and grants, never the
caller. Policy evaluation and scheduling are deterministic functions of supplied
state and time, so they can be tested without clocks, storage or a runtime.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum

from passish_api.domain.assignment import PriorityClass, WorkKind
from passish_api.domain.mission import MAX_TEXT, MissionLimits
from passish_api.domain.resources import Resources


class AdmissionRejection(StrEnum):
    INVALID_INPUT = "invalid_input"
    POLICY_STATE = "policy_state"
    STALE_REVISION = "stale_revision"
    REQUEST_CONFLICT = "request_conflict"
    BUDGET_UNCONFIGURED = "budget_unconfigured"
    CAPACITY_EXCEEDED = "capacity_exceeded"
    UNKNOWN_ENVIRONMENT = "unknown_environment"
    UNAUTHORIZED_AUTHORITY = "unauthorized_authority"


class AdmissionRejected(Exception):
    def __init__(self, code: AdmissionRejection, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _invalid(detail: str) -> AdmissionRejected:
    return AdmissionRejected(AdmissionRejection.INVALID_INPUT, detail)


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise _invalid(f"{name} must be 1-{MAX_TEXT} characters")
    return value


def _names(values: object, name: str, limit: int = 32) -> frozenset[str]:
    if isinstance(values, str | bytes) or not isinstance(values, frozenset | set | tuple | list):
        raise _invalid(f"{name} must be a collection")
    names = frozenset(_text(value, name) for value in values)
    if len(names) > limit:
        raise _invalid(f"{name} allows at most {limit} entries")
    return names


def _aware(value: object, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise _invalid(f"{name} must be timezone-aware")
    return value


def _positive(value: object, name: str) -> timedelta:
    if not isinstance(value, timedelta) or value <= timedelta(0):
        raise _invalid(f"{name} must be positive")
    return value


@dataclass(frozen=True)
class WorkSpec:
    """Bounded work shared by both origins; equal specs in a scope are equivalent work."""

    objective: str
    target_revision: str
    environment_id: str
    execution_profile: str
    evidence: frozenset[str]
    actions: frozenset[str]
    capabilities: frozenset[str]
    kind: WorkKind
    priority: PriorityClass
    estimate: Resources
    mission_budget: Resources
    limits: MissionLimits

    def __post_init__(self) -> None:
        for name in ("objective", "target_revision", "environment_id", "execution_profile"):
            _text(getattr(self, name), name)
        for name in ("evidence", "actions", "capabilities"):
            object.__setattr__(self, name, _names(getattr(self, name), name))
        if not self.evidence:
            raise _invalid("work needs at least one evidence requirement")
        object.__setattr__(self, "kind", WorkKind(self.kind))
        object.__setattr__(self, "priority", PriorityClass(self.priority))
        if self.kind is WorkKind.CLEANUP:
            raise _invalid("cleanup capacity is reserved by the application, not admitted")
        if not isinstance(self.estimate, Resources) or not self.estimate:
            raise _invalid("work needs a non-empty estimate")
        if not isinstance(self.mission_budget, Resources) or not self.estimate.fits(
            self.mission_budget
        ):
            raise _invalid("mission budget must cover one attempt's estimate")
        if not isinstance(self.limits, MissionLimits):
            raise _invalid("limits must be mission limits")


# -- opt-in product policies ------------------------------------------------------------


class PolicyStatus(StrEnum):
    DISABLED = "disabled"
    ENABLED = "enabled"
    SUSPENDED = "suspended"
    REVOKED = "revoked"


class PolicyMode(StrEnum):
    OBSERVE_ONLY = "observe_only"
    APPROVAL_REQUIRED = "approval_required"
    PREAUTHORIZED = "preauthorized"


class TriggerKind(StrEnum):
    RELEASE_EVENT = "release_event"
    SCHEDULE = "schedule"
    STALE_EVIDENCE = "stale_evidence"
    KNOWLEDGE_GAP = "knowledge_gap"


@dataclass(frozen=True)
class PolicyTerms:
    """Owner-set terms of one policy revision."""

    mode: PolicyMode
    triggers: frozenset[TriggerKind]
    work: WorkSpec
    cooldown: timedelta
    concurrency_cap: int
    spend_window: timedelta
    spend_cap: Resources
    expires_at: datetime
    interval: timedelta | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode", PolicyMode(self.mode))
        triggers = frozenset(TriggerKind(t) for t in _names(self.triggers, "triggers"))
        if not triggers:
            raise _invalid("a policy needs at least one trigger")
        object.__setattr__(self, "triggers", triggers)
        if not isinstance(self.work, WorkSpec):
            raise _invalid("work must be a work spec")
        if not isinstance(self.cooldown, timedelta) or self.cooldown < timedelta(0):
            raise _invalid("cooldown must not be negative")
        if type(self.concurrency_cap) is not int or not 1 <= self.concurrency_cap <= 100:
            raise _invalid("concurrency_cap must be 1-100")
        _positive(self.spend_window, "spend_window")
        if not isinstance(self.spend_cap, Resources) or not self.work.estimate.fits(self.spend_cap):
            raise _invalid("spend cap must cover one admission's estimate")
        _aware(self.expires_at, "expires_at")
        if (self.interval is None) == (TriggerKind.SCHEDULE in triggers):
            raise _invalid("only scheduled policies carry an interval")
        if self.interval is not None:
            _positive(self.interval, "interval")

    @property
    def granted_actions(self) -> frozenset[str]:
        """Actions delegated without a per-plan approval."""

        return self.work.actions if self.mode is PolicyMode.PREAUTHORIZED else frozenset()


@dataclass(frozen=True)
class Policy:
    """Continuous operation is off until an owner enables a revision explicitly."""

    policy_id: str
    owner_id: str
    terms: PolicyTerms
    revision: int = 1
    status: PolicyStatus = PolicyStatus.DISABLED
    next_evaluation_at: datetime | None = None
    last_admitted_at: datetime | None = None
    version: int = 1
    """Control version: every owner write (terms or status) advances it by one, so a
    delayed write against an earlier version is stale even when the status or terms
    have since returned to the same value (ABA). ``revision`` remains the grant
    revision that admitted work is bound to; bookkeeping keeps both unchanged."""

    def __post_init__(self) -> None:
        _text(self.policy_id, "policy_id")
        _text(self.owner_id, "owner_id")
        object.__setattr__(self, "status", PolicyStatus(self.status))
        if type(self.version) is not int or self.version < 1:
            raise _invalid("version must be >= 1")

    def _live(self) -> None:
        if self.status is PolicyStatus.REVOKED:
            raise AdmissionRejected(AdmissionRejection.POLICY_STATE, "revocation is final")

    def revise(self, terms: PolicyTerms) -> "Policy":
        """A new revision. Expanding the grant suspends it until re-enabled."""

        self._live()
        expands = not terms.granted_actions <= self.terms.granted_actions
        status = PolicyStatus.SUSPENDED if expands and self.enabled else self.status
        return replace(
            self, terms=terms, revision=self.revision + 1, status=status, version=self.version + 1
        )

    @property
    def enabled(self) -> bool:
        return self.status is PolicyStatus.ENABLED

    def with_status(self, status: PolicyStatus) -> "Policy":
        self._live()
        return replace(self, status=PolicyStatus(status), version=self.version + 1)


@dataclass(frozen=True)
class Occurrence:
    """A scoped trigger occurrence, deduplicated by policy, revision and occurrence."""

    policy_id: str
    policy_revision: int
    occurrence_id: str
    trigger: TriggerKind
    observed_at: datetime
    scheduled_for: datetime | None = None
    caused_by_policy: str | None = None

    def __post_init__(self) -> None:
        _text(self.policy_id, "policy_id")
        _text(self.occurrence_id, "occurrence_id")
        if type(self.policy_revision) is not int or self.policy_revision < 1:
            raise _invalid("policy_revision must be >= 1")
        object.__setattr__(self, "trigger", TriggerKind(self.trigger))
        _aware(self.observed_at, "observed_at")
        if (self.scheduled_for is None) != (self.trigger is not TriggerKind.SCHEDULE):
            raise _invalid("only scheduled occurrences carry scheduled_for")
        if self.scheduled_for is not None:
            _aware(self.scheduled_for, "scheduled_for")
        if self.caused_by_policy is not None:
            _text(self.caused_by_policy, "caused_by_policy")


class Verdict(StrEnum):
    ADMIT = "admit"
    PROPOSE = "propose"
    DEFER = "defer"
    SUPPRESS = "suppress"
    REJECT = "reject"


class VerdictReason(StrEnum):
    POLICY_REVISION_STALE = "policy_revision_stale"
    POLICY_REVOKED = "policy_revoked"
    POLICY_EXPIRED = "policy_expired"
    OWNER_UNAUTHORIZED = "owner_unauthorized"
    POLICY_NOT_ENABLED = "policy_not_enabled"
    TRIGGER_NOT_ALLOWED = "trigger_not_allowed"
    SELF_TRIGGERED = "self_triggered"
    MISSED_INTERVAL = "missed_interval"
    COOLDOWN = "cooldown"
    CONCURRENCY_CAP = "concurrency_cap"
    SPEND_WINDOW = "spend_window"
    OBSERVE_ONLY = "observe_only"


@dataclass(frozen=True)
class Evaluation:
    verdict: Verdict
    reason: VerdictReason | None = None
    next_evaluation_at: datetime | None = None


def evaluate_occurrence(
    policy: Policy,
    occurrence: Occurrence,
    now: datetime,
    owner_authorized: bool,
    active_missions: int,
    window_spend: Resources,
) -> Evaluation:
    """Decide one occurrence. Checks run from authority to capacity; the first fails."""

    terms = policy.terms
    if occurrence.policy_id != policy.policy_id:
        raise _invalid("occurrence names another policy")
    if occurrence.policy_revision != policy.revision:
        return Evaluation(Verdict.REJECT, VerdictReason.POLICY_REVISION_STALE)
    if policy.status is PolicyStatus.REVOKED:
        return Evaluation(Verdict.REJECT, VerdictReason.POLICY_REVOKED)
    if now >= terms.expires_at:
        return Evaluation(Verdict.REJECT, VerdictReason.POLICY_EXPIRED)
    if not owner_authorized:
        return Evaluation(Verdict.REJECT, VerdictReason.OWNER_UNAUTHORIZED)
    if not policy.enabled:
        return Evaluation(Verdict.SUPPRESS, VerdictReason.POLICY_NOT_ENABLED)
    if occurrence.trigger not in terms.triggers:
        return Evaluation(Verdict.REJECT, VerdictReason.TRIGGER_NOT_ALLOWED)
    if occurrence.caused_by_policy == policy.policy_id:
        return Evaluation(Verdict.SUPPRESS, VerdictReason.SELF_TRIGGERED)
    due = policy.next_evaluation_at
    if occurrence.scheduled_for is not None and due is not None and occurrence.scheduled_for < due:
        # Missed intervals after downtime fold into the one current assessment.
        return Evaluation(Verdict.SUPPRESS, VerdictReason.MISSED_INTERVAL, due)
    if policy.last_admitted_at is not None and now < policy.last_admitted_at + terms.cooldown:
        return Evaluation(
            Verdict.DEFER, VerdictReason.COOLDOWN, policy.last_admitted_at + terms.cooldown
        )
    if active_missions >= terms.concurrency_cap:
        return Evaluation(Verdict.DEFER, VerdictReason.CONCURRENCY_CAP)
    if not (window_spend + terms.work.estimate).fits(terms.spend_cap):
        return Evaluation(Verdict.DEFER, VerdictReason.SPEND_WINDOW)
    following = now + terms.interval if terms.interval is not None else None
    if terms.mode is PolicyMode.OBSERVE_ONLY:
        return Evaluation(Verdict.PROPOSE, VerdictReason.OBSERVE_ONLY, following)
    return Evaluation(Verdict.ADMIT, None, following)


# -- bounded fair scheduling ---------------------------------------------------------------


@dataclass(frozen=True)
class SchedulerConfig:
    """Configurable limits; defaults are placeholders, not measured weights (RFC 0002).

    ``exploration_share`` of every ``exploration_window`` allocations is protected for
    exploration while exploration is waiting. Waiting ``aging_step`` promotes work by
    one class, at most ``max_promotion`` classes. Product shares are counted over the
    last ``fairness_window`` allocations and divided by the product's weight.
    """

    aging_step: timedelta = timedelta(minutes=10)
    max_promotion: int = 1
    exploration_share: int = 1
    exploration_window: int = 4
    fairness_window: int = 32
    product_weights: Mapping[str, int] = field(default_factory=dict)
    max_batch: int = 64

    def __post_init__(self) -> None:
        _positive(self.aging_step, "aging_step")
        for name, low in (
            ("max_promotion", 0),
            ("exploration_share", 0),
            ("exploration_window", 1),
            ("fairness_window", 1),
            ("max_batch", 1),
        ):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= 1000:
                raise _invalid(f"{name} must be {low}-1000")
        if self.exploration_share > self.exploration_window:
            raise _invalid("exploration_share cannot exceed its window")
        if any(type(w) is not int or not 1 <= w <= 100 for w in self.product_weights.values()):
            raise _invalid("product weights must be 1-100")

    def weight(self, product_id: str) -> int:
        return self.product_weights.get(product_id, 1)


@dataclass(frozen=True)
class Candidate:
    key: str
    product_id: str
    kind: WorkKind
    priority: PriorityClass
    enqueued_at: datetime


@dataclass(frozen=True)
class Served:
    product_id: str
    kind: WorkKind


class PickRule(StrEnum):
    CLEANUP_FIRST = "cleanup_first"
    PROTECTED_EXPLORATION = "protected_exploration"
    PRIORITY_FAIR_SHARE = "priority_fair_share"


@dataclass(frozen=True)
class Pick:
    """A scheduling decision with the inputs that decided it, for the audit log."""

    candidate: Candidate
    rule: PickRule
    effective_priority: PriorityClass
    queue_delay: timedelta
    product_served: int
    product_weight: int


def effective_priority(candidate: Candidate, now: datetime, config: SchedulerConfig) -> int:
    waited = max(now - candidate.enqueued_at, timedelta(0))
    promotion = min(config.max_promotion, waited // config.aging_step)
    return max(candidate.priority.rank - promotion, 0)


def order(
    candidates: Sequence[Candidate],
    recent: Sequence[Served],
    config: SchedulerConfig,
    now: datetime,
) -> list[Pick]:
    """Order eligible candidates; callers filter permission, capability and budget first.

    Each pick is appended to the simulated history, so a batch respects the same
    shares as successive single picks. Ties break by enqueue time, then key.
    """

    pending = sorted(candidates, key=lambda c: (c.enqueued_at, c.key))
    history = list(recent)
    picks: list[Pick] = []
    while pending and len(picks) < config.max_batch:
        served = Counter(s.product_id for s in history[-config.fairness_window :])
        explored = sum(
            1 for s in history[-config.exploration_window :] if s.kind is WorkKind.EXPLORATION
        )

        def key(c: Candidate, served: Counter[str] = served) -> tuple[int, float, datetime, str]:
            share = served[c.product_id] / config.weight(c.product_id)
            return (effective_priority(c, now, config), share, c.enqueued_at, c.key)

        cleanup = [c for c in pending if c.kind is WorkKind.CLEANUP]
        exploring = [c for c in pending if c.kind is WorkKind.EXPLORATION]
        if cleanup:
            chosen, rule = min(cleanup, key=key), PickRule.CLEANUP_FIRST
        elif exploring and explored < config.exploration_share:
            chosen, rule = min(exploring, key=key), PickRule.PROTECTED_EXPLORATION
        else:
            chosen, rule = min(pending, key=key), PickRule.PRIORITY_FAIR_SHARE
        picks.append(
            Pick(
                chosen,
                rule,
                list(PriorityClass)[effective_priority(chosen, now, config)],
                max(now - chosen.enqueued_at, timedelta(0)),
                served[chosen.product_id],
                config.weight(chosen.product_id),
            )
        )
        pending.remove(chosen)
        history.append(Served(chosen.product_id, chosen.kind))
    return picks
