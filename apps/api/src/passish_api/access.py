"""Operator tool for product-restricted readers (#69, ADR 0028). Not an endpoint.

Runs with the migration or owner role in ``PASSISH_DATABASE_URL``; the runtime role
can only read grants. Each command is one transaction and prints the resulting
membership as JSON. Commands are idempotent, so a seed script can be repeated.

    python -m passish_api.access restrict --organization ORG --principal P
    python -m passish_api.access grant --organization ORG --principal P --product PRODUCT
    python -m passish_api.access revoke --organization ORG --principal P --product PRODUCT
    python -m passish_api.access show --organization ORG --principal P
    python -m passish_api.access remove --organization ORG --principal P

Only ``product_reader`` memberships are created or removed here. Owners and
organization readers are never converted: narrowing or widening an existing role
is a separate, reviewed decision.
"""

import argparse
import json
import os
import sys
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from passish_api.adapters.postgres import access
from passish_api.domain.registry import Role


class AccessError(Exception):
    """A refused change; nothing was written."""


def _role(conn: psycopg.Connection[dict[str, Any]], organization: UUID, principal: str) -> Role:
    row = conn.execute(
        "SELECT role FROM memberships WHERE organization_id = %s AND principal_id = %s FOR UPDATE",
        (organization, principal),
    ).fetchone()
    if row is None:
        raise AccessError("no membership; run restrict first")
    return Role(row["role"])


def _restricted(
    conn: psycopg.Connection[dict[str, Any]], organization: UUID, principal: str
) -> None:
    if _role(conn, organization, principal) is not Role.PRODUCT_READER:
        raise AccessError("membership is not product_reader; it already covers the organization")


def run(
    conn: psycopg.Connection[dict[str, Any]],
    command: str,
    organization: UUID,
    principal: str,
    product: UUID | None = None,
) -> dict[str, Any]:
    """Apply one command in the caller's transaction and describe the result."""

    if (
        conn.execute("SELECT 1 FROM organizations WHERE id = %s", (organization,)).fetchone()
        is None
    ):
        raise AccessError("organization not found")
    if command == "restrict":
        conn.execute(
            "INSERT INTO memberships (organization_id, principal_id, role) "
            "VALUES (%s, %s, 'product_reader') ON CONFLICT DO NOTHING",
            (organization, principal),
        )
        _restricted(conn, organization, principal)
    elif command in ("grant", "revoke"):
        assert product is not None
        _restricted(conn, organization, principal)
        if command == "grant":
            found = conn.execute(
                "SELECT 1 FROM products WHERE organization_id = %s AND id = %s",
                (organization, product),
            ).fetchone()
            if found is None:
                raise AccessError("product not found in this organization")
            conn.execute(
                "INSERT INTO membership_products (organization_id, principal_id, role, "
                "product_id) VALUES (%s, %s, 'product_reader', %s) ON CONFLICT DO NOTHING",
                (organization, principal, product),
            )
        else:
            conn.execute(
                "DELETE FROM membership_products WHERE organization_id = %s "
                "AND principal_id = %s AND product_id = %s",
                (organization, principal, product),
            )
    elif command == "remove":
        _restricted(conn, organization, principal)
        conn.execute(
            "DELETE FROM membership_products WHERE organization_id = %s AND principal_id = %s",
            (organization, principal),
        )
        conn.execute(
            "DELETE FROM memberships WHERE organization_id = %s AND principal_id = %s "
            "AND role = 'product_reader'",
            (organization, principal),
        )
    elif command != "show":
        raise AccessError("unknown command")
    current = access(conn, principal, organization)
    return {
        "organization_id": str(organization),
        "principal_id": principal,
        "role": current.role.value if current else None,
        "product_ids": sorted(str(p) for p in current.products) if current else [],
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Seed product-restricted readers (ADR 0028)")
    parser.add_argument("command", choices=["restrict", "grant", "revoke", "show", "remove"])
    parser.add_argument("--organization", type=UUID, required=True)
    parser.add_argument("--principal", required=True)
    parser.add_argument("--product", type=UUID)
    args = parser.parse_args(argv)
    if (args.product is None) == (args.command in ("grant", "revoke")):
        parser.error("--product is required for grant and revoke, and only for them")
    if not 1 <= len(args.principal) <= 120:
        parser.error("--principal must be 1-120 characters")
    database_url = os.environ.get("PASSISH_DATABASE_URL")
    if database_url is None:
        parser.error("PASSISH_DATABASE_URL must contain the migration-role connection URL")
    try:
        with psycopg.Connection[dict[str, Any]].connect(
            database_url, connect_timeout=3, row_factory=dict_row
        ) as conn:
            result = run(conn, args.command, args.organization, args.principal, args.product)
    except AccessError as error:
        parser.exit(1, f"Refused: {error}\n")
    except psycopg.Error as error:
        state = getattr(error, "sqlstate", None) or "unknown"
        parser.exit(1, f"Access change failed (database SQLSTATE {state}); nothing changed\n")
    json.dump(result, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
