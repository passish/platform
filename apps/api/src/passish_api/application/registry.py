"""Authorized registry use cases; transactions and history are application-owned."""

import base64
import json
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from passish_api.application.registration_contract import (
    ContractError,
    OrganizationGrant,
    RegisteredPayload,
    Registration,
    RegistryHistory,
    RenamedPayload,
    SessionProjection,
)
from passish_api.domain.registry import Access, Capability, EntityKind, ErrorCode


@dataclass(frozen=True)
class Principal:
    principal_id: str
    can_create_organizations: bool = False


@dataclass(frozen=True)
class RegistryRecord:
    entity_id: UUID
    organization_id: UUID
    product_id: UUID | None
    kind: EntityKind
    key: str
    display_name: str
    revision: int


@dataclass(frozen=True)
class Page[T]:
    items: list[T]
    next_cursor: str | None


class RegistryTransaction(Protocol):
    def memberships(self, principal_id: str) -> list[tuple[UUID, Access]]: ...
    def access(self, principal_id: str, organization_id: UUID) -> Access | None: ...
    def add_owner(self, principal_id: str, organization_id: UUID) -> None: ...
    def insert(
        self,
        kind: EntityKind,
        organization_id: UUID,
        product_id: UUID | None,
        command: Registration,
    ) -> RegistryRecord: ...
    def get(
        self,
        kind: EntityKind,
        organization_id: UUID,
        product_id: UUID | None,
        entity_id: UUID,
    ) -> RegistryRecord: ...
    def rename(
        self,
        kind: EntityKind,
        organization_id: UUID,
        product_id: UUID | None,
        entity_id: UUID,
        display_name: str,
        expected_revision: int,
    ) -> RegistryRecord: ...
    def list_records(
        self,
        kind: EntityKind,
        organization_id: UUID | None,
        product_id: UUID | None,
        principal_id: str,
        after: str | None,
        limit: int,
        products: frozenset[UUID] | None = None,
    ) -> list[RegistryRecord]:
        """``products`` limits a product listing to those ids; ``None`` is unrestricted."""
        ...

    def append_history(self, event: RegistryHistory) -> None: ...
    def list_history(
        self,
        organization_id: UUID,
        product_id: UUID,
        after: str | None,
        limit: int,
    ) -> list[RegistryHistory]: ...


class RegistryStore(Protocol):
    def transaction(self) -> AbstractContextManager[RegistryTransaction]: ...
    def ready(self) -> bool: ...


def invalid(path: str, reason: str = "invalid_format") -> ContractError:
    return ContractError(ErrorCode.INVALID_INPUT, {"fields": [{"path": path, "reason": reason}]})


def cursor_value(cursor: str | None, scope: list[str]) -> str | None:
    if cursor is None:
        return None
    try:
        if len(cursor) > 2048:
            raise ValueError
        data = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
        if not isinstance(data, dict) or data.get("scope") != scope:
            raise ValueError
        last = data["last"]
        if not isinstance(last, str):
            raise ValueError
        if scope[0] == "history":
            timestamp, identity = last.split("|", 1)
            if datetime.fromisoformat(timestamp).tzinfo is None:
                raise ValueError
            UUID(identity)
        else:
            UUID(last)
        return last
    except (ValueError, KeyError, TypeError):
        raise invalid("/cursor") from None


def next_cursor(scope: list[str], last: str) -> str:
    return base64.urlsafe_b64encode(json.dumps({"scope": scope, "last": last}).encode()).decode()


class RegistryService:
    def __init__(self, store: RegistryStore) -> None:
        self.store = store

    @staticmethod
    def authorize(
        tx: RegistryTransaction,
        principal: Principal,
        organization_id: UUID,
        write: bool,
        product_id: UUID | None = None,
    ) -> Access:
        """Membership first, then the product grant, then write authority.

        A product outside a restricted reader's grants is ``not_found``, exactly
        like a product of another organization, so its existence is not disclosed.
        """

        access = tx.access(principal.principal_id, organization_id)
        if access is None:
            raise ContractError(ErrorCode.NOT_FOUND)
        if product_id is not None and not access.reads(product_id):
            raise ContractError(ErrorCode.NOT_FOUND)
        if write and not access.writes:
            raise ContractError(ErrorCode.FORBIDDEN)
        return access

    def session(self, principal: Principal) -> SessionProjection:
        with self.store.transaction() as tx:
            grants = tuple(
                OrganizationGrant(
                    org,
                    (Capability.READ, Capability.WRITE) if access.writes else (Capability.READ,),
                    access.scope,
                    tuple(sorted(access.products)) if access.restricted else None,
                )
                for org, access in tx.memberships(principal.principal_id)
            )
        return SessionProjection(
            (Capability.CREATE_ORGANIZATION,) if principal.can_create_organizations else (),
            grants,
        )

    @staticmethod
    def append(
        tx: RegistryTransaction,
        record: RegistryRecord,
        principal: Principal,
        request_id: str,
        previous: RegistryRecord | None = None,
    ) -> None:
        now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        payload = (
            RegisteredPayload(record.key, record.display_name)
            if previous is None
            else RenamedPayload(previous.display_name, record.display_name)
        )
        tx.append_history(
            RegistryHistory(
                uuid4(),
                record.organization_id,
                record.product_id,
                record.entity_id,
                record.kind,
                record.revision,
                principal.principal_id,
                request_id,
                now,
                now,
                payload,
            )
        )

    def create_organization(
        self,
        principal: Principal,
        command: Registration,
        request_id: str,
    ) -> RegistryRecord:
        if not principal.can_create_organizations:
            raise ContractError(ErrorCode.FORBIDDEN)
        with self.store.transaction() as tx:
            record = tx.insert(EntityKind.ORGANIZATION, uuid4(), None, command)
            tx.add_owner(principal.principal_id, record.organization_id)
            self.append(tx, record, principal, request_id)
            return record

    def register(
        self,
        principal: Principal,
        kind: EntityKind,
        organization_id: UUID,
        product_id: UUID | None,
        command: Registration,
        request_id: str,
    ) -> RegistryRecord:
        if kind == EntityKind.ORGANIZATION:
            raise invalid("/entity_kind")
        if kind in (EntityKind.SYSTEM, EntityKind.ENVIRONMENT) and product_id is None:
            raise invalid("/product_id", "required")
        with self.store.transaction() as tx:
            self.authorize(tx, principal, organization_id, True, product_id)
            if product_id is not None:
                tx.get(EntityKind.PRODUCT, organization_id, None, product_id)
            record = tx.insert(kind, organization_id, product_id, command)
            self.append(tx, record, principal, request_id)
            return record

    def get_product(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
    ) -> RegistryRecord:
        with self.store.transaction() as tx:
            self.authorize(tx, principal, organization_id, False, product_id)
            return tx.get(EntityKind.PRODUCT, organization_id, None, product_id)

    def rename(
        self,
        principal: Principal,
        kind: EntityKind,
        organization_id: UUID,
        product_id: UUID | None,
        entity_id: UUID,
        display_name: str,
        expected_revision: int,
        request_id: str,
    ) -> RegistryRecord:
        if kind == EntityKind.ORGANIZATION:
            raise invalid("/entity_kind")
        if kind in (EntityKind.SYSTEM, EntityKind.ENVIRONMENT) and product_id is None:
            raise invalid("/product_id", "required")
        if type(expected_revision) is not int or expected_revision < 1:
            raise invalid("/expected_revision", "out_of_range")
        name = Registration("validation", display_name).display_name
        with self.store.transaction() as tx:
            self.authorize(
                tx,
                principal,
                organization_id,
                True,
                entity_id if kind == EntityKind.PRODUCT else product_id,
            )
            if product_id is not None:
                tx.get(EntityKind.PRODUCT, organization_id, None, product_id)
            previous = tx.get(kind, organization_id, product_id, entity_id)
            if previous.revision != expected_revision:
                raise ContractError(
                    ErrorCode.STALE_REVISION, {"current_revision": previous.revision}
                )
            # Lock-free CAS still arbitrates competing updates after this read.
            record = tx.rename(
                kind, organization_id, product_id, entity_id, name, expected_revision
            )
            self.append(tx, record, principal, request_id, previous)
            return record

    def list_records(
        self,
        principal: Principal,
        kind: EntityKind,
        organization_id: UUID | None = None,
        product_id: UUID | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> Page[RegistryRecord]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise invalid("/limit", "out_of_range")
        scope = [kind.value, str(organization_id), str(product_id), principal.principal_id]
        after = cursor_value(cursor, scope)
        with self.store.transaction() as tx:
            products = None
            if organization_id is not None:
                access = self.authorize(tx, principal, organization_id, False, product_id)
                if access.restricted and kind == EntityKind.PRODUCT:
                    products = access.products
            if product_id is not None and organization_id is not None:
                tx.get(EntityKind.PRODUCT, organization_id, None, product_id)
            rows = tx.list_records(
                kind,
                organization_id,
                product_id,
                principal.principal_id,
                after,
                limit + 1,
                products,
            )
        token = next_cursor(scope, str(rows[limit - 1].entity_id)) if len(rows) > limit else None
        return Page(rows[:limit], token)

    def history(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        limit: int = 50,
        cursor: str | None = None,
    ) -> Page[RegistryHistory]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise invalid("/limit", "out_of_range")
        scope = ["history", str(organization_id), str(product_id), principal.principal_id]
        after = cursor_value(cursor, scope)
        with self.store.transaction() as tx:
            self.authorize(tx, principal, organization_id, False, product_id)
            tx.get(EntityKind.PRODUCT, organization_id, None, product_id)
            rows = tx.list_history(organization_id, product_id, after, limit + 1)
        last = rows[limit - 1] if len(rows) > limit else None
        return Page(
            rows[:limit],
            next_cursor(scope, f"{last.recorded_at}|{last.event_id}") if last else None,
        )
