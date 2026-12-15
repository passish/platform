"""Synthetic target records: every activity start and every effect is a separate row.

There is deliberately no uniqueness on (instance_id, step) so a repeated activity
execution stays visible instead of being absorbed by the target.
"""

import os
import socket
import time
from typing import Any

import psycopg

VARIANT = os.environ.get("WORKFLOW_VARIANT", "v1")
POD = os.environ.get("POD_NAME", socket.gethostname())


def _dsn() -> str:
    return os.environ["TARGET_DSN"]


def record(instance_id: str, step: str, activity: str, sleep: float = 0.0) -> dict[str, Any]:
    """Count the attempt in its own transaction, optionally hold, then apply the effect."""
    row = (instance_id, step, activity, VARIANT, POD)
    with psycopg.connect(_dsn(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO attempts (instance_id, step, activity, variant, pod)"
            " VALUES (%s, %s, %s, %s, %s)",
            row,
        )
    if sleep > 0:
        time.sleep(sleep)
    with psycopg.connect(_dsn(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO effects (instance_id, step, activity, variant, pod)"
            " VALUES (%s, %s, %s, %s, %s)",
            row,
        )
    return {"step": step, "activity": activity, "variant": VARIANT, "pod": POD}


def counts(prefix: str) -> list[dict[str, Any]]:
    """Attempts and effects per instance and step for instance IDs with this prefix."""
    query = """
        SELECT i.instance_id, i.step,
               (SELECT count(*) FROM attempts a
                 WHERE a.instance_id = i.instance_id AND a.step = i.step) AS attempts,
               (SELECT count(*) FROM effects e
                 WHERE e.instance_id = i.instance_id AND e.step = i.step) AS effects,
               (SELECT string_agg(DISTINCT e.activity || '@' || e.variant, ',') FROM effects e
                 WHERE e.instance_id = i.instance_id AND e.step = i.step) AS made_by
          FROM (SELECT DISTINCT instance_id, step FROM attempts
                 WHERE instance_id LIKE %s) i
         ORDER BY 1, 2
    """
    with psycopg.connect(_dsn()) as conn:
        cur = conn.execute(query, (prefix + "%",))
        cols = [c.name for c in cur.description or ()]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
