"""Contract examples only: fake atomic port is not a persistence implementation."""

import json
from dataclasses import asdict, replace
from uuid import UUID, uuid4

import pytest
from passish_api.application.registration_contract import (
    ContractError,
    FieldReason,
    OrganizationGrant,
    ProductSummary,
    RegisteredPayload,
    Registration,
    RegistryHistory,
    RenamedPayload,
    Scope,
    SessionProjection,
    get_product,
    register_product,
    rename_product,
)
from passish_api.domain.registry import (
    AccessScope,
    Capability,
    EntityKind,
    ErrorCode,
    InvalidReason,
)


class ExamplePort:
    def __init__(self):
        self.rows: dict[UUID, ProductSummary] = {}
        self.history: list[ProductSummary] = []
        self.calls = 0

    def insert(self, organization_id: UUID, command: Registration) -> ProductSummary:
        self.calls += 1
        if any(
            p.organization_id == organization_id and p.key == command.key
            for p in self.rows.values()
        ):
            raise ContractError(ErrorCode.DUPLICATE_KEY)
        product = ProductSummary(uuid4(), organization_id, command.key, command.display_name, 1)
        self.rows[product.product_id] = product
        self.history.append(product)
        return product

    def get(self, organization_id: UUID, product_id: UUID) -> ProductSummary:
        self.calls += 1
        product = self.rows.get(product_id)
        if product is None or product.organization_id != organization_id:
            raise ContractError(ErrorCode.NOT_FOUND)
        return product

    def rename(
        self, organization_id: UUID, product_id: UUID, display_name: str, expected_revision: int
    ) -> ProductSummary:
        product = self.get(organization_id, product_id)
        if product.revision != expected_revision:
            raise ContractError(ErrorCode.STALE_REVISION)
        updated = replace(product, display_name=display_name, revision=product.revision + 1)
        self.rows[product_id] = updated
        self.history.append(updated)
        return updated


def test_independent_products_and_scoped_duplicate():
    port = ExamplePort()
    owner = Scope(uuid4(), True, True)
    shop = register_product(owner, Registration("shop", " Synthetic Shop "), port)
    booking = register_product(owner, Registration("booking", "Synthetic Booking"), port)
    assert shop.product_id != booking.product_id
    assert shop.display_name == "Synthetic Shop"
    for name in ["Synthetic Shop", "Changed payload"]:
        with pytest.raises(ContractError, match="duplicate_key"):
            register_product(owner, Registration("shop", name), port)
    other = register_product(Scope(uuid4(), True, True), Registration("shop", "Other"), port)
    assert other.organization_id != shop.organization_id
    assert len(port.history) == 3


def test_revision_conflict_preserves_state_and_history():
    port = ExamplePort()
    owner = Scope(uuid4(), True, True)
    product = register_product(owner, Registration("shop", "Shop"), port)
    updated = rename_product(owner, product.product_id, "Updated", 1, port)
    assert updated.revision == 2
    with pytest.raises(ContractError, match="stale_revision"):
        rename_product(owner, product.product_id, "Overwrite", 1, port)
    assert get_product(owner, product.product_id, port) == updated
    assert len(port.history) == 2


def test_authority_precedes_port_and_foreign_resource_is_absent():
    port = ExamplePort()
    owner = Scope(uuid4(), True, True)
    reader = Scope(owner.organization_id, True, False)
    product = register_product(owner, Registration("shop", "Shop"), port)
    calls = port.calls
    with pytest.raises(ContractError, match="forbidden"):
        register_product(reader, Registration("booking", "Booking"), port)
    with pytest.raises(ContractError, match="forbidden"):
        rename_product(reader, product.product_id, "Overwrite", 1, port)
    with pytest.raises(ContractError, match="forbidden"):
        get_product(Scope(owner.organization_id, False, False), product.product_id, port)
    assert port.calls == calls
    outsider = Scope(uuid4(), True, True)
    for identity in [product.product_id, uuid4()]:
        with pytest.raises(ContractError, match="not_found"):
            get_product(outsider, identity, port)
        with pytest.raises(ContractError, match="not_found"):
            rename_product(outsider, identity, "Overwrite", 1, port)
    assert len(port.history) == 1


@pytest.mark.parametrize("key", ["", "UPPER", "space key", "a" * 64, "-prefix"])
def test_invalid_keys(key):
    with pytest.raises(ValueError, match="key"):
        Registration(key, "Name")


@pytest.mark.parametrize("name", ["", "   ", "x" * 121])
def test_invalid_names(name):
    with pytest.raises(ValueError, match="display_name"):
        Registration("shop", name)


@pytest.mark.parametrize("revision", [0, -1, True])
def test_invalid_revision_never_calls_port(revision):
    port = ExamplePort()
    with pytest.raises(ValueError, match="expected_revision"):
        rename_product(Scope(uuid4(), True, True), uuid4(), "Name", revision, port)
    assert port.calls == 0


def test_session_and_validation_wire_examples():
    organization_id = uuid4()
    session = SessionProjection(
        (Capability.CREATE_ORGANIZATION,),
        (OrganizationGrant(organization_id, (Capability.READ, Capability.WRITE)),),
    )
    wire = json.loads(json.dumps(asdict(session), default=str))
    assert wire == {
        "capabilities": ["platform:organizations:create"],
        "organizations": [
            {
                "organization_id": str(organization_id),
                "capabilities": ["registry:read", "registry:write"],
                "access": "organization",
                "product_ids": None,
            }
        ],
    }
    product_id = uuid4()
    restricted = OrganizationGrant(
        organization_id, (Capability.READ,), AccessScope.PRODUCTS, (product_id,)
    )
    assert json.loads(json.dumps(asdict(restricted), default=str)) == {
        "organization_id": str(organization_id),
        "capabilities": ["registry:read"],
        "access": "products",
        "product_ids": [str(product_id)],
    }
    assert OrganizationGrant(organization_id, (), AccessScope.PRODUCTS, ()).product_ids == ()
    with pytest.raises(ValueError, match="read-only"):
        OrganizationGrant(
            organization_id, (Capability.READ, Capability.WRITE), AccessScope.PRODUCTS, ()
        )
    with pytest.raises(ValueError, match="product access only"):
        OrganizationGrant(organization_id, (Capability.READ,), AccessScope.ORGANIZATION, ())
    with pytest.raises(ValueError, match="product access only"):
        OrganizationGrant(organization_id, (Capability.READ,), AccessScope.PRODUCTS)
    assert asdict(FieldReason("/display_name", InvalidReason.REQUIRED)) == {
        "path": "/display_name",
        "reason": "required",
    }
    with pytest.raises(ValueError, match="organization capability"):
        OrganizationGrant(organization_id, (Capability.CREATE_ORGANIZATION,))
    with pytest.raises(ValueError, match="platform capability"):
        SessionProjection((Capability.WRITE,), ())
    for path in ["body.display_name", "/bad~2escape"]:
        with pytest.raises(ValueError, match="JSON pointer"):
            FieldReason(path, InvalidReason.INVALID_FORMAT)


@pytest.mark.parametrize("kind", ["system", "environment"])
@pytest.mark.parametrize("action", ["registered", "renamed"])
def test_child_history_wire_contains_discriminators_and_text_fallback(kind, action):
    payload = (
        RegisteredPayload("storefront", "Synthetic Storefront")
        if action == "registered"
        else RenamedPayload("Test", "Disposable Test")
    )
    history = RegistryHistory(
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        kind,
        1,
        "synthetic-owner",
        "synthetic-request",
        "2026-01-01T10:00:00Z",
        "2026-01-01T10:00:00Z",
        payload,
    )
    # Example REST body and MCP structured/text fallback must contain event_type;
    # this is a DTO serialization check, not an actual adapter parity test.
    rest_body = json.loads(json.dumps(asdict(history), default=str))
    mcp_text = json.dumps(rest_body)
    assert json.loads(mcp_text)["event_type"] == f"registry.{kind}_{action}"
    assert rest_body["entity_kind"] == kind
    assert rest_body["payload"]["action"] == action
    assert rest_body["entity_id"] != rest_body["product_id"]
    with pytest.raises(ValueError, match="product history scope"):
        replace(history, product_id=None)
    with pytest.raises(ValueError, match="organization history scope"):
        replace(history, entity_kind=EntityKind.ORGANIZATION)
    with pytest.raises(ValueError, match="product history identity"):
        replace(history, entity_kind=EntityKind.PRODUCT)
