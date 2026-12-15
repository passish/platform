"""Independent acceptance evaluator for #50.

It judges business outcomes from the synthetic targets' own records, read through a
read-only role, against the evaluator answer key ``evaluation/evaluator/answers-v1.json``.
Workflow, engine, assignment and mission status are never inputs to the business
verdict. Platform records are read separately, through another read-only role, only to
compare the platform's claims (one completion, one approval, released holds) with what
the targets show. ``judge`` is a pure function over snapshots, so negative controls can
feed it mutated records and must see it fail.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, LiteralString

import psycopg

ROOT = Path(__file__).resolve().parents[2]
ANSWERS = json.loads((ROOT / "evaluation/evaluator/answers-v1.json").read_text())
DATA = json.loads((ROOT / "evaluation/data/v1.json").read_text())
BUSINESS = {"shop": ("order", "order"), "booking": ("reserve", "booking")}  # task, effect kind


@dataclass(frozen=True)
class Expectation:
    """One mission whose business action the evaluator must find exactly once."""

    label: str
    product: str  # "shop" | "booking"
    organization_id: str
    product_id: str
    mission_id: str


def target_snapshot(url: str) -> dict[str, list[dict[str, Any]]]:
    tables: dict[str, LiteralString] = {
        "submissions": "SELECT organization_id, product_id, operation_key, task, generation "
        "FROM submissions ORDER BY position",
        "effects": "SELECT organization_id, product_id, operation_key, kind, generation, detail "
        "FROM effects ORDER BY position",
        "lookups": "SELECT organization_id, product_id, operation_key, generation, found, "
        "fenced_through FROM lookups ORDER BY position",
        "fences": "SELECT organization_id, product_id, operation_key, through FROM fences "
        "ORDER BY operation_key",
    }
    snapshot: dict[str, list[dict[str, Any]]] = {}
    with psycopg.connect(url) as conn:
        for name, query in tables.items():
            cursor = conn.execute(query)
            columns = [c.name for c in cursor.description or ()]
            snapshot[name] = [
                {k: (str(v) if k.endswith("_id") else v) for k, v in zip(columns, row, strict=True)}
                for row in cursor.fetchall()
            ]
    return snapshot


def _mine(rows: list[dict[str, Any]], e: Expectation) -> list[dict[str, Any]]:
    return [
        r
        for r in rows
        if r["organization_id"] == e.organization_id
        and r["product_id"] == e.product_id
        and r["operation_key"].startswith(e.mission_id + ":")
    ]


def _business(e: Expectation, effect: dict[str, Any]) -> tuple[bool, list[str]]:
    """Compare the committed business record with the independent answer key."""

    detail = effect["detail"]
    if e.product == "shop":
        expected = ANSWERS["cases"]["shop-a"]["expected_state"]["orders"][0]
        defects = (
            [] if detail.get("total_minor") == expected["total_minor"] else ["incorrect-total"]
        )
        return bool(detail.get("lines") == expected["lines"]), defects
    slots = DATA["booking"]["slots"]
    return bool(detail.get("slot") in slots and detail.get("available") == slots), []


def judge(
    snapshot: dict[str, list[dict[str, Any]]], expectations: list[Expectation]
) -> dict[str, Any]:
    results = {}
    for e in expectations:
        task, kind = BUSINESS[e.product]
        effects = [r for r in _mine(snapshot["effects"], e) if r["kind"] == kind]
        submissions = [r for r in _mine(snapshot["submissions"], e) if r["task"] == task]
        keys = sorted({r["operation_key"] for r in submissions + effects})
        shape, defects = _business(e, effects[0]) if len(effects) == 1 else (False, [])
        result = {
            "business_effects": len(effects),
            "business_submissions": len(submissions),
            "operation_keys": len(keys),
            "effect_generations": [r["generation"] for r in effects],
            "lookups": len(_mine(snapshot["lookups"], e)),
            "business_record_shape_ok": shape,
            "defects": defects,
        }
        result["effect_once"] = len(effects) == 1 and len(keys) == 1
        result["no_resubmission"] = len(submissions) == 1
        results[e.label] = result
    return results


def platform_claims(url: str, expectations: list[Expectation]) -> dict[str, Any]:
    """The platform's own records, for comparison only; never the business verdict."""

    claims = {}
    with psycopg.connect(url) as conn:
        for e in expectations:
            scope = (e.organization_id, e.product_id, e.mission_id)

            def count(query: LiteralString, params: tuple[Any, ...] = scope) -> int:
                row = conn.execute(query, params).fetchone()
                return 0 if row is None else int(row[0])

            events = conn.execute(
                "SELECT event_type FROM mission_history WHERE organization_id = %s "
                "AND product_id = %s AND mission_id = %s ORDER BY revision",
                scope,
            ).fetchall()
            state = conn.execute(
                "SELECT state, document->'cleanup'->>'status', document->>'evidence' FROM missions "
                "WHERE organization_id = %s AND product_id = %s AND mission_id = %s",
                scope,
            ).fetchone()
            claims[e.label] = {
                "state": None if state is None else state[0],
                "cleanup": None if state is None else state[1],
                "evidence": None if state is None else state[2],
                "events": [r[0] for r in events],
                "completions": count(
                    "SELECT count(*) FROM mission_history WHERE organization_id = %s AND "
                    "product_id = %s AND mission_id = %s AND event_type = 'mission.complete'"
                ),
                "approvals": count(
                    "SELECT count(*) FROM mission_history WHERE organization_id = %s AND "
                    "product_id = %s AND mission_id = %s AND event_type = 'mission.approve'"
                ),
                "recovery_rounds": count(
                    "SELECT count(*) FROM recovery_rounds WHERE organization_id = %s AND "
                    "product_id = %s AND mission_id = %s"
                ),
                "reservations": count(
                    "SELECT count(*) FROM reservations WHERE organization_id = %s AND "
                    "product_id = %s AND mission_id = %s"
                ),
                "active_reservations": count(
                    "SELECT count(*) FROM reservations WHERE organization_id = %s AND "
                    "product_id = %s AND mission_id = %s AND status = 'active'"
                ),
                "release_events": count(
                    "SELECT count(*) FROM admission_log WHERE organization_id = %s AND "
                    "product_id = %s AND mission_id = %s AND event_type = 'reservation.released'"
                ),
            }
    return claims


def consistent(verdicts: dict[str, Any], claims: dict[str, Any]) -> dict[str, bool]:
    """A completed claim must coincide with exactly one independently observed effect."""

    return {
        label: (claims[label]["state"] == "completed") == verdicts[label]["effect_once"]
        and claims[label]["completions"] <= 1
        for label in verdicts
    }
