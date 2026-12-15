"""BC06 mission use cases: scoped authorization, request replay, inbox and atomic saves.

Each use case owns one unit of work. An accepted change persists the new mission
state, any new plan revisions, one immutable history event and one outbox entry
together; a rejected command or a no-op writes no event and dispatches nothing.
Explicit requests are replayed within organization, product, caller, command and
request key after the caller's scope has been resolved. Incoming events are
deduplicated by organization, product, source and event ID in the consuming
transaction. Storage, publication of the outbox and workflow runtimes are adapters.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from passish_api.application.mission_contract import (
    CREATE,
    ActorKind,
    Apply,
    ContractViolation,
    Json,
    MissionEventRecord,
    MissionResult,
    bind_command,
    decode_draft,
    fingerprint,
)
from passish_api.application.registration_contract import ContractError
from passish_api.application.registry import Principal
from passish_api.domain.mission import (
    MAX_TEXT,
    Command,
    ExplicitOrigin,
    Mission,
    MissionRef,
    MissionRejected,
    MissionScope,
    MissionState,
    Origin,
    PolicyOrigin,
    RejectionCode,
)
from passish_api.domain.registry import Access, ErrorCode, Role

# Human decisions and caller-bound origins never arrive through the inbox.
PRINCIPAL_ONLY = frozenset({Command.APPROVE, Command.DENY, Command.COALESCE})


@dataclass(frozen=True)
class RequestKey:
    organization_id: UUID
    product_id: UUID
    principal_id: str
    command: str
    request_key: str


@dataclass(frozen=True)
class StoredRequest:
    fingerprint: str
    result: MissionResult


@dataclass(frozen=True)
class PrincipalRequest:
    """A reserved principal request key: its input fingerprint and, once known, the
    response. Reconciliation reserves with no response before any target lookup."""

    fingerprint: str
    response: Json | None


def request_lock(key: RequestKey) -> str:
    """The serialization key under which one principal request key is decided."""

    return (
        "request|"
        + "|".join(map(str, (key.organization_id, key.product_id, key.principal_id)))
        + f"|{key.command}|{key.request_key}"
    )


@dataclass(frozen=True)
class InboxKey:
    organization_id: UUID
    product_id: UUID
    source: str
    event_id: str


class MissionTransaction(Protocol):
    def membership(self, principal_id: str, organization_id: UUID) -> Role | None:
        """Role of record, for owner-of-record checks on policies and approvals."""
        ...

    def access(self, principal_id: str, organization_id: UUID) -> Access | None:
        """Role and product grants of the caller, for authorization."""
        ...

    def product_exists(self, organization_id: UUID, product_id: UUID) -> bool: ...
    def serialize(self, key: str) -> None:
        """Hold a transaction-scoped lock so equal keys are decided one at a time."""
        ...

    def find_request(self, key: RequestKey) -> StoredRequest | None: ...
    def record_request(self, key: RequestKey, stored: StoredRequest) -> None: ...
    def principal_request(self, key: RequestKey) -> PrincipalRequest | None: ...
    def reserve_principal_request(self, key: RequestKey, request: PrincipalRequest) -> None:
        """Insert once; the caller holds ``request_lock(key)``."""
        ...

    def consumed(self, key: InboxKey) -> bool: ...
    def record_consumed(self, key: InboxKey, mission_id: str) -> None: ...
    def load(self, ref: MissionRef) -> Mission | None: ...
    def add(self, mission: Mission, event: MissionEventRecord) -> None: ...
    def save(self, mission: Mission, previous: Mission, event: MissionEventRecord) -> bool:
        """Compare-and-swap on ``previous.revision``; False when another writer won."""
        ...

    def history(
        self, ref: MissionRef, after_revision: int, limit: int
    ) -> list[MissionEventRecord]: ...


class MissionStore(Protocol):
    def transaction(self) -> AbstractContextManager[MissionTransaction]: ...


def utc_now() -> datetime:
    return datetime.now(UTC)


def no_preauthorization(_: "MissionTransaction", __: MissionRef) -> frozenset[str]:
    """Without a grant port, every planned action needs an explicit approval.

    The port reads within the command's transaction, so a grant revoked by a
    concurrent commit cannot preauthorize a plan submitted after it.
    """

    return frozenset()


def no_tracked_effects(_: "MissionTransaction", __: MissionRef) -> bool:
    """Without an execution port, a mission's unknown effect is its own to settle."""

    return False


def effects_lock(ref: MissionRef) -> str:
    """Serializes every change of a mission's unknown-effect flag (#46)."""

    scope = ref.scope
    return f"effects|{scope.organization_id}|{scope.product_id}|{ref.mission_id}"


class InvalidArgument(MissionRejected):
    """An invalid input that keeps the JSON pointer and reason for transports (#47)."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(RejectionCode.INVALID_INPUT, f"{path}: {reason}")
        self.path = path
        self.reason = reason


def invalid(error: ContractViolation) -> MissionRejected:
    return InvalidArgument(error.path, error.reason)


def parse_command(value: object) -> Command:
    try:
        return Command(value)
    except ValueError:
        raise MissionRejected(RejectionCode.INVALID_INPUT, "unknown command") from None


def _key_text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise MissionRejected(RejectionCode.INVALID_INPUT, f"{name} must be 1-{MAX_TEXT} chars")
    return value


class MissionService:
    def __init__(
        self,
        store: MissionStore,
        clock: Callable[[], datetime] = utc_now,
        new_id: Callable[[], UUID] = uuid4,
        preauthorized: Callable[
            [MissionTransaction, MissionRef], frozenset[str]
        ] = no_preauthorization,
        effects_unresolved: Callable[[MissionTransaction, MissionRef], bool] = (no_tracked_effects),
    ) -> None:
        self.store = store
        self.clock = clock
        self.new_id = new_id
        self.preauthorized = preauthorized
        self.effects_unresolved = effects_unresolved

    # -- authorization ----------------------------------------------------------------

    @staticmethod
    def authorize(
        tx: MissionTransaction,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        write: bool,
    ) -> MissionScope:
        """Resolve scope before any mission, request or replay lookup."""

        return MissionService.authorize_access(tx, principal, organization_id, product_id, write)[0]

    @staticmethod
    def authorize_access(
        tx: MissionTransaction,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        write: bool,
    ) -> tuple[MissionScope, Access]:
        """As ``authorize``, also returning the caller's access for projections.

        A product outside a restricted reader's grants is ``not_found`` before any
        write check, exactly like a product of another organization (ADR 0028).
        """

        access = tx.access(principal.principal_id, organization_id)
        if access is None or not access.reads(product_id):
            raise ContractError(ErrorCode.NOT_FOUND)
        if write and not access.writes:
            raise ContractError(ErrorCode.FORBIDDEN)
        if not tx.product_exists(organization_id, product_id):
            raise ContractError(ErrorCode.NOT_FOUND)
        return MissionScope(str(organization_id), str(product_id)), access

    @staticmethod
    def replay(tx: MissionTransaction, key: RequestKey, digest: str) -> MissionResult | None:
        tx.serialize(request_lock(key))
        stored = tx.find_request(key)
        if stored is None:
            return None
        if stored.fingerprint != digest:
            raise MissionRejected(
                RejectionCode.REQUEST_CONFLICT, "request key reused for new input"
            )
        return stored.result

    # -- writes -------------------------------------------------------------------------

    def event(
        self,
        ref: MissionRef,
        revision: int,
        command: str,
        from_state: MissionState | None,
        mission: Mission,
        actor: tuple[ActorKind, str, str],
        occurred_at: datetime,
    ) -> MissionEventRecord:
        kind, actor_id, correlation = actor
        return MissionEventRecord(
            uuid4(),  # Event identities are global; mission IDs are scoped (``new_id``).
            ref,
            revision,
            command,
            from_state,
            mission.state,
            mission.reason,
            kind,
            actor_id,
            correlation,
            occurred_at,
        )

    def create_in(
        self,
        tx: MissionTransaction,
        scope: MissionScope,
        origin: Origin,
        arguments: Json,
        actor: tuple[ActorKind, str, str],
    ) -> MissionResult:
        try:
            draft = decode_draft(arguments)
        except ContractViolation as error:
            raise invalid(error) from None
        repeats = None
        if draft.repeats is not None:
            repeats = MissionRef(scope, str(draft.repeats))
            previous = tx.load(repeats)
            if previous is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            if not previous.terminal:
                raise MissionRejected(
                    RejectionCode.ILLEGAL_TRANSITION, "only a finished mission can be repeated"
                )
        now = self.clock()
        ref = MissionRef(scope, str(self.new_id()))
        mission = Mission.create(
            ref, origin, draft.objective, draft.work_fingerprint, draft.limits, now, repeats
        )
        event = self.event(ref, mission.revision, CREATE, None, mission, actor, now)
        tx.add(mission, event)
        return MissionResult(mission, event.event_id)

    def perform_in(
        self,
        tx: MissionTransaction,
        ref: MissionRef,
        command: Command,
        apply: Apply,
        expected_revision: int,
        actor: tuple[ActorKind, str, str],
    ) -> MissionResult:
        mission = tx.load(ref)
        if mission is None:
            raise ContractError(ErrorCode.NOT_FOUND)
        now = self.clock()
        change = apply(mission, expected_revision, now)
        if change.event is None:
            return MissionResult(mission, None)
        updated = change.mission
        if mission.unknown_effect and not updated.unknown_effect:
            # Every path (principal command, inbox event, internal use case) clears the
            # flag only once no execution record may still hold an unsettled effect.
            # Such records settle only through recovery from independent target records.
            tx.serialize(effects_lock(ref))
            if self.effects_unresolved(tx, ref):
                raise MissionRejected(
                    RejectionCode.UNRESOLVED_EFFECT,
                    "an execution effect is unsettled; reconcile it through recovery",
                )
        event = self.event(
            ref, updated.revision, command.value, change.event.from_state, updated, actor, now
        )
        if not tx.save(updated, mission, event):
            raise MissionRejected(RejectionCode.STALE_REVISION, "another change committed first")
        return MissionResult(updated, event.event_id)

    def create(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        request_key: str,
        arguments: Json,
    ) -> MissionResult:
        """Create from an explicit request; the same key and input replay the result."""

        _key_text(request_key, "request_key")
        try:
            canonical = decode_draft(arguments).canonical
        except ContractViolation as error:
            raise invalid(error) from None
        digest = fingerprint({"command": CREATE, "arguments": canonical})
        with self.store.transaction() as tx:
            scope = self.authorize(tx, principal, organization_id, product_id, True)
            key = RequestKey(
                organization_id, product_id, principal.principal_id, CREATE, request_key
            )
            replayed = self.replay(tx, key, digest)
            if replayed is not None:
                return replayed
            origin = ExplicitOrigin(principal.principal_id, request_key, digest)
            actor = (ActorKind.PRINCIPAL, principal.principal_id, request_key)
            result = self.create_in(tx, scope, origin, canonical, actor)
            tx.record_request(key, StoredRequest(digest, result))
            return result

    def command(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        mission_id: UUID,
        request_key: str,
        command: Command,
        expected_revision: int,
        arguments: Json,
    ) -> MissionResult:
        """Apply one domain command; the same key and input replay the first result."""

        _key_text(request_key, "request_key")
        command = parse_command(command)
        if type(expected_revision) is not int or expected_revision < 0:
            raise MissionRejected(RejectionCode.INVALID_INPUT, "expected_revision must be >= 0")
        with self.store.transaction() as tx:
            scope = self.authorize(tx, principal, organization_id, product_id, True)
            ref = MissionRef(scope, str(mission_id))
            try:
                canonical, apply = bind_command(
                    command, arguments, ref, principal.principal_id, self.preauthorized(tx, ref)
                )
            except ContractViolation as error:
                raise invalid(error) from None
            digest = fingerprint(
                {
                    "command": command.value,
                    "mission_id": ref.mission_id,
                    "expected_revision": expected_revision,
                    "arguments": canonical,
                }
            )
            key = RequestKey(
                organization_id, product_id, principal.principal_id, command.value, request_key
            )
            replayed = self.replay(tx, key, digest)
            if replayed is not None:
                return replayed
            actor = (ActorKind.PRINCIPAL, principal.principal_id, request_key)
            result = self.perform_in(tx, ref, command, apply, expected_revision, actor)
            tx.record_request(key, StoredRequest(digest, result))
            return result

    def _consume(
        self,
        organization_id: UUID,
        product_id: UUID,
        source: str,
        event_id: str,
        perform: Callable[[MissionTransaction, MissionScope], MissionResult],
    ) -> MissionResult | None:
        _key_text(source, "source")
        _key_text(event_id, "event_id")
        key = InboxKey(organization_id, product_id, source, event_id)
        with self.store.transaction() as tx:
            if not tx.product_exists(organization_id, product_id):
                raise ContractError(ErrorCode.NOT_FOUND)
            tx.serialize(f"inbox|{organization_id}|{product_id}|{source}|{event_id}")
            if tx.consumed(key):
                return None
            result = perform(tx, MissionScope(str(organization_id), str(product_id)))
            tx.record_consumed(key, result.mission.ref.mission_id)
            return result

    def receive(
        self,
        organization_id: UUID,
        product_id: UUID,
        source: str,
        event_id: str,
        mission_id: UUID,
        command: Command,
        expected_revision: int,
        arguments: Json,
    ) -> MissionResult | None:
        """Consume one authenticated runtime or worker event; None if already consumed.

        The calling adapter authenticates ``source``. A rejected command rolls back,
        including the inbox record, so redelivery is decided again.
        """

        command = parse_command(command)
        if command in PRINCIPAL_ONLY:
            raise MissionRejected(RejectionCode.INVALID_INPUT, f"{command} needs a principal")

        def perform(tx: MissionTransaction, scope: MissionScope) -> MissionResult:
            ref = MissionRef(scope, str(mission_id))
            try:
                _, apply = bind_command(
                    command, arguments, ref, source, self.preauthorized(tx, ref)
                )
            except ContractViolation as error:
                raise invalid(error) from None
            actor = (ActorKind.SOURCE, source, event_id)
            return self.perform_in(tx, ref, command, apply, expected_revision, actor)

        return self._consume(organization_id, product_id, source, event_id, perform)

    def receive_policy_occurrence(
        self,
        organization_id: UUID,
        product_id: UUID,
        origin: PolicyOrigin,
        arguments: Json,
    ) -> MissionResult | None:
        """Create from an enabled policy occurrence, once per policy revision."""

        source = f"policy:{origin.policy_id}:{origin.policy_revision}"

        def perform(tx: MissionTransaction, scope: MissionScope) -> MissionResult:
            actor = (ActorKind.SOURCE, source, origin.occurrence_id)
            return self.create_in(tx, scope, origin, arguments, actor)

        return self._consume(organization_id, product_id, source, origin.occurrence_id, perform)

    # -- reads ----------------------------------------------------------------------------

    def get(
        self, principal: Principal, organization_id: UUID, product_id: UUID, mission_id: UUID
    ) -> Mission:
        with self.store.transaction() as tx:
            scope = self.authorize(tx, principal, organization_id, product_id, False)
            mission = tx.load(MissionRef(scope, str(mission_id)))
        if mission is None:
            raise ContractError(ErrorCode.NOT_FOUND)
        return mission

    def history(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        mission_id: UUID,
        after_revision: int = 0,
        limit: int = 50,
    ) -> list[MissionEventRecord]:
        if type(after_revision) is not int or after_revision < 0:
            raise MissionRejected(RejectionCode.INVALID_INPUT, "after_revision must be >= 0")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise MissionRejected(RejectionCode.INVALID_INPUT, "limit must be 1-100")
        with self.store.transaction() as tx:
            scope = self.authorize(tx, principal, organization_id, product_id, False)
            ref = MissionRef(scope, str(mission_id))
            if tx.load(ref) is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            return tx.history(ref, after_revision, limit)
