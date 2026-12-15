"""Explicit local-only identity adapter. No default administrator or header trust."""

import json
import os
import re
import secrets
from dataclasses import dataclass, field
from typing import Any

from passish_api.application.registration_contract import ContractError
from passish_api.application.registry import Principal
from passish_api.domain.registry import ErrorCode


def unique_pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate identity field")
        result[key] = value
    return result


@dataclass(frozen=True)
class Settings:
    database_url: str | None = field(default=None, repr=False)
    identities: dict[str, Principal] = field(default_factory=dict, repr=False)

    @classmethod
    def from_environment(cls) -> "Settings":
        database_url = os.environ.get("PASSISH_DATABASE_URL")
        raw = os.environ.get("PASSISH_LOCAL_IDENTITIES")
        environment = os.environ.get("PASSISH_ENVIRONMENT")
        if database_url is None and raw is None and environment is None:
            return cls()
        if not bool(database_url) or not bool(raw) or environment != "local":
            raise RuntimeError(
                "Registry requires explicit local environment, database and identity mapping"
            )
        try:
            assert raw is not None
            data: Any = json.loads(raw, object_pairs_hook=unique_pairs)
            if not isinstance(data, dict) or not data:
                raise ValueError
            identities = {}
            seen = set()
            for token, entry in data.items():
                if (
                    not isinstance(token, str)
                    or re.fullmatch(r"[A-Za-z0-9_-]{24,128}", token) is None
                    or not isinstance(entry, dict)
                    or set(entry) != {"principal_id", "can_create_organizations"}
                ):
                    raise ValueError
                principal_id = entry["principal_id"]
                allowed = entry["can_create_organizations"]
                if (
                    not isinstance(principal_id, str)
                    or not 1 <= len(principal_id) <= 120
                    or principal_id in seen
                    or type(allowed) is not bool
                ):
                    raise ValueError
                seen.add(principal_id)
                identities[token] = Principal(principal_id, allowed)
            return cls(database_url, identities)
        except (ValueError, TypeError):
            raise RuntimeError("Invalid local identity configuration") from None

    def authenticate(self, authorization: str | None) -> Principal:
        if authorization is not None and authorization.startswith("Bearer "):
            supplied = authorization[7:]
            if not supplied.isascii():
                raise ContractError(ErrorCode.UNAUTHENTICATED)
            for token, principal in self.identities.items():
                if secrets.compare_digest(supplied, token):
                    return principal
        raise ContractError(ErrorCode.UNAUTHENTICATED)
