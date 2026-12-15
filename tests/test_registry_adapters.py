"""Fail-closed configuration, transport validation and protocol boundaries."""

import json
import secrets

import pytest
from fastapi.testclient import TestClient
from passish_api.adapters.identity import Settings
from passish_api.adapters.mission_wire import MissionOperation
from passish_api.adapters.registry_wire import ChildRegistration, Operation, RenameInput
from passish_api.application.registration_contract import RegisteredPayload, RenamedPayload
from passish_api.application.registry import Principal
from passish_api.domain.registry import HistoryAction
from passish_api.main import create_app
from pydantic import TypeAdapter, ValidationError


@pytest.mark.parametrize(
    "mode,dsn,identities",
    [
        ("local", None, None),
        ("production", None, None),
        (None, "postgresql://synthetic.invalid/db", None),
        ("production", "postgresql://synthetic.invalid/db", "{}"),
        ("local", None, "{}"),
        ("local", "postgresql://synthetic.invalid/db", "{}"),
        ("local", "postgresql://synthetic.invalid/db", "not-json"),
        (
            "local",
            "postgresql://synthetic.invalid/db",
            '{"short":{"principal_id":"synthetic","can_create_organizations":true}}',
        ),
    ],
)
def test_invalid_identity_startup_fails_closed(monkeypatch, mode, dsn, identities):
    for key, value in {
        "PASSISH_ENVIRONMENT": mode,
        "PASSISH_DATABASE_URL": dsn,
        "PASSISH_LOCAL_IDENTITIES": identities,
    }.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    with pytest.raises(RuntimeError):
        create_app()


def test_valid_local_config_and_conflicting_principals(monkeypatch):
    token = secrets.token_urlsafe(32)
    mapping = {token: {"principal_id": "synthetic-owner", "can_create_organizations": True}}
    monkeypatch.setenv("PASSISH_ENVIRONMENT", "local")
    monkeypatch.setenv("PASSISH_DATABASE_URL", "postgresql://synthetic@127.0.0.1:1/absent")
    monkeypatch.setenv("PASSISH_LOCAL_IDENTITIES", json.dumps(mapping))
    settings = Settings.from_environment()
    assert settings.authenticate("Bearer " + token) == Principal("synthetic-owner", True)
    assert token not in repr(settings)
    mapping[secrets.token_urlsafe(32)] = next(iter(mapping.values()))
    monkeypatch.setenv("PASSISH_LOCAL_IDENTITIES", json.dumps(mapping))
    with pytest.raises(RuntimeError, match="identity configuration"):
        Settings.from_environment()
    raw = json.dumps({token: next(iter(mapping.values()))})
    monkeypatch.setenv("PASSISH_LOCAL_IDENTITIES", raw[:-1] + "," + raw[1:])
    with pytest.raises(RuntimeError, match="identity configuration"):
        Settings.from_environment()


def test_absent_database_liveness_readiness_auth_and_protocol():
    token = secrets.token_urlsafe(32)
    settings = Settings(
        "postgresql://synthetic@127.0.0.1:1/absent", {token: Principal("synthetic", True)}
    )
    with TestClient(create_app(settings)) as client:
        headers = {"Authorization": "Bearer " + token, "X-Request-ID": "synthetic-failure"}
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").json() == {"status": "not_ready"}
        assert client.get("/readyz").status_code == 503
        failed = client.get("/api/v1/session", headers=headers)
        assert failed.status_code == 503
        assert "postgresql" not in failed.text
        assert failed.json()["error"]["code"] == "unavailable"
        for header in [None, "Bearer invalid", "Basic arbitrary", "Bearer "]:
            denied = client.get(
                "/api/v1/session", headers={"Authorization": header} if header else {}
            )
            assert denied.status_code == 401
        mcp_headers = {
            **headers,
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-11-25",
        }
        tools = client.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=mcp_headers
        ).json()["result"]["tools"]
        # The 14 registry tools are unchanged; mission tools (#47) are additive.
        names = {tool["name"] for tool in tools}
        assert {operation.value for operation in Operation} <= names
        assert len(Operation) == 14
        assert names - {operation.value for operation in Operation} == {
            operation.value for operation in MissionOperation
        }
        register = next(t for t in tools if t["name"] == "register_product")
        assert register["annotations"]["readOnlyHint"] is False
        assert register["inputSchema"]["additionalProperties"] is False
        assert register["inputSchema"]["properties"]["organization_id"]["format"] == "uuid"
        call = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "get_session", "arguments": {}},
            },
            headers=mcp_headers,
        )
        result = call.json()["result"]
        assert result["isError"]
        assert result["structuredContent"] == failed.json()
        assert json.loads(result["content"][0]["text"]) == failed.json()
        malformed = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 3, "method": "unknown/method"},
            headers=mcp_headers,
        )
        assert "error" in malformed.json()
        invalid = client.post("/api/v1/organizations", headers=headers, content="{broken")
        assert invalid.status_code == 422
        assert invalid.json()["error"]["details"] == {
            "fields": [{"path": "/", "reason": "invalid_format"}]
        }
        openapi = client.get("/openapi.json").json()
        schema = openapi["paths"]["/api/v1/organizations"]["post"]["requestBody"]["content"][
            "application/json"
        ]["schema"]
        assert schema["additionalProperties"] is False
        assert schema["properties"]["key"]["pattern"]


@pytest.mark.parametrize("revision", [True, "1", 0, -1])
def test_wire_rejects_revision_coercion(revision):
    with pytest.raises(ValidationError):
        RenameInput.model_validate_json(
            json.dumps(
                {
                    "organization_id": "00000000-0000-4000-8000-000000000001",
                    "product_id": "00000000-0000-4000-8000-000000000101",
                    "display_name": "Synthetic",
                    "expected_revision": revision,
                }
            )
        )


def test_discriminators_and_schema_remain_enum_values():
    assert (
        TypeAdapter(RegisteredPayload).json_schema()["properties"]["action"]["const"]
        == "registered"
    )
    assert TypeAdapter(RenamedPayload).json_schema()["properties"]["action"]["const"] == "renamed"
    assert RegisteredPayload("synthetic", "Synthetic").action is HistoryAction.REGISTERED
    with pytest.raises(ValidationError):
        ChildRegistration.model_validate_json(
            '{"organization_id":12,"product_id":true,"key":"x","display_name":"Synthetic"}'
        )


def test_migration_diagnostics_expose_only_sqlstate(monkeypatch, capsys):
    import psycopg
    from passish_api import migrate

    monkeypatch.setattr("sys.argv", ["passish-migrate"])
    monkeypatch.setenv(
        "PASSISH_DATABASE_URL", "postgresql://synthetic:do-not-print@synthetic.invalid/db"
    )

    def fail(*args):
        raise psycopg.errors.lookup("XX000")("synthetic-private-database-details")

    monkeypatch.setattr(migrate, "upgrade", fail)
    with pytest.raises(SystemExit) as result:
        migrate.main()
    assert result.value.code == 1
    error = capsys.readouterr().err
    assert "SQLSTATE XX000" in error
    assert "do-not-print" not in error
    assert "synthetic-private" not in error
    assert "postgresql://" not in error
