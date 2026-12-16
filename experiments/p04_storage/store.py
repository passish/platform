"""PostgreSQL adapter for the V006 comparison: schema, load and scoped queries.

Relational tables carry the reference answers. The optional vector table only proposes
candidates; their kind and currency are always resolved against the relational history.
"""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg import sql

from experiments.p04_learning.claims import Scope
from experiments.p04_storage.corpus import DIMENSIONS, Corpus, embed

__all__ = [
    "RUNTIME",
    "candidates",
    "create",
    "create_runtime_role",
    "dependents",
    "disputed",
    "explain",
    "scoped",
    "view",
]

RUNTIME = "p04_runtime"

_RELATIONAL = """
CREATE TABLE claim (
    tenant text NOT NULL, product text NOT NULL, key text NOT NULL,
    revision integer NOT NULL CHECK (revision >= 1),
    subject text NOT NULL, value text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('observed', 'inferred', 'approved')),
    source text NOT NULL,
    effective integer NOT NULL CHECK (effective >= 0),
    recorded integer NOT NULL CHECK (recorded >= 0),
    expires integer CHECK (expires > effective),
    PRIMARY KEY (tenant, product, key, revision)
);
CREATE INDEX claim_history ON claim (tenant, product, subject, key, recorded DESC);
CREATE TABLE dependency (
    tenant text NOT NULL, product text NOT NULL,
    dependent text NOT NULL, prerequisite text NOT NULL,
    PRIMARY KEY (tenant, product, prerequisite, dependent)
);
CREATE FUNCTION reject_change() RETURNS trigger LANGUAGE plpgsql AS
$$ BEGIN RAISE EXCEPTION 'claim revisions are immutable'; END $$;
CREATE TRIGGER claim_immutable BEFORE UPDATE OR DELETE ON claim
    FOR EACH ROW EXECUTE FUNCTION reject_change();
"""

_VECTOR = f"""
CREATE EXTENSION vector;
CREATE TABLE claim_vector (
    tenant text NOT NULL, product text NOT NULL, key text NOT NULL, revision integer NOT NULL,
    embedding vector({DIMENSIONS}) NOT NULL,
    PRIMARY KEY (tenant, product, key, revision),
    FOREIGN KEY (tenant, product, key, revision) REFERENCES claim
);
"""

_POLICY = """
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON {table} FOR SELECT TO {runtime} USING (
    tenant = current_setting('p04.tenant', true)
    AND product = current_setting('p04.product', true)
);
GRANT SELECT ON {table} TO {runtime};
"""


def create_runtime_role(conn: psycopg.Connection) -> None:
    """Cluster-wide role used by every query; it never owns or writes data."""
    conn.execute(
        sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE").format(
            sql.Identifier(RUNTIME)
        )
    )


def create(conn: psycopg.Connection, corpus: Corpus, *, vectors: bool) -> None:
    """Create schema as owner, load the corpus, then build indexes and grants."""
    conn.execute(_RELATIONAL)
    tables = ["claim", "dependency"]
    with conn.cursor() as cur:
        with cur.copy("COPY claim FROM STDIN") as copy:
            for c in corpus.claims:
                copy.write_row(
                    (
                        c.scope.tenant,
                        c.scope.product,
                        c.key,
                        c.revision,
                        c.subject,
                        c.value,
                        c.kind.value,
                        c.source,
                        c.effective,
                        c.recorded,
                        c.expires,
                    )
                )
        with cur.copy("COPY dependency FROM STDIN") as copy:
            for e in corpus.edges:
                copy.write_row((e.scope.tenant, e.scope.product, e.dependent, e.prerequisite))
        if vectors:
            conn.execute(_VECTOR)
            with cur.copy("COPY claim_vector FROM STDIN") as copy:
                for c, text in zip(corpus.claims, corpus.texts, strict=True):
                    copy.write_row(
                        (c.scope.tenant, c.scope.product, c.key, c.revision, literal(embed(text)))
                    )
            conn.execute(
                "CREATE INDEX claim_vector_hnsw ON claim_vector "
                "USING hnsw (embedding vector_cosine_ops)"
            )
            tables.append("claim_vector")
    for table in tables:
        conn.execute(
            sql.SQL(_POLICY).format(table=sql.Identifier(table), runtime=sql.Identifier(RUNTIME))
        )
    conn.execute("ANALYZE")
    conn.commit()


def literal(vector: tuple[float, ...]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vector) + "]"


def scoped(conn: psycopg.Connection, scope: Scope | None) -> None:
    """Bind the session scope that row-level security checks; None clears it."""
    tenant, product = (scope.tenant, scope.product) if scope else ("", "")
    conn.execute(
        "SELECT set_config('p04.tenant', %s, false), set_config('p04.product', %s, false)",
        (tenant, product),
    )


VIEW = """
SELECT tenant, product, key, revision, value, kind FROM (
    SELECT DISTINCT ON (key) tenant, product, key, revision, value, kind, expires
    FROM claim
    WHERE tenant = %(tenant)s AND product = %(product)s AND subject = %(subject)s
      AND recorded <= %(recorded)s AND effective <= %(effective)s
    ORDER BY key, recorded DESC
) latest
WHERE expires IS NULL OR expires > %(effective)s
ORDER BY key
"""

DISPUTED = """
WITH latest AS (
    SELECT DISTINCT ON (subject, key) subject, key, value, expires
    FROM claim
    WHERE tenant = %(tenant)s AND product = %(product)s
      AND recorded <= %(recorded)s AND effective <= %(effective)s
    ORDER BY subject, key, recorded DESC
)
SELECT subject FROM latest
WHERE expires IS NULL OR expires > %(effective)s
GROUP BY subject HAVING count(DISTINCT value) > 1
ORDER BY subject
"""

DEPENDENTS = """
WITH RECURSIVE reached(tenant, product, dependent) AS (
    SELECT tenant, product, dependent FROM dependency
    WHERE tenant = %(tenant)s AND product = %(product)s AND prerequisite = %(root)s
    UNION
    SELECT d.tenant, d.product, d.dependent FROM dependency d
    JOIN reached r ON d.prerequisite = r.dependent
        AND d.tenant = r.tenant AND d.product = r.product
)
SELECT tenant, product, dependent FROM reached ORDER BY dependent
"""

# Negative control only: the recursive member forgets the scope join.
DEPENDENTS_UNSCOPED = DEPENDENTS.replace(
    "\n        AND d.tenant = r.tenant AND d.product = r.product", ""
)

NEAREST = """
SELECT tenant, product, key, revision, embedding <=> %(query)s::vector AS distance
FROM claim_vector
WHERE tenant = %(tenant)s AND product = %(product)s
ORDER BY embedding <=> %(query)s::vector
LIMIT %(k)s
"""

# Relies on row-level security alone; used under the runtime role and as a negative
# control under the owner, who bypasses the policy.
NEAREST_UNFILTERED = """
SELECT tenant, product, key, revision, embedding <=> %(query)s::vector AS distance
FROM claim_vector
ORDER BY embedding <=> %(query)s::vector
LIMIT %(k)s
"""

CANDIDATES = f"""
WITH hit AS MATERIALIZED ({NEAREST}),
latest AS (
    SELECT DISTINCT ON (c.key) c.key, c.revision, c.expires
    FROM claim c
    WHERE c.tenant = %(tenant)s AND c.product = %(product)s
      AND c.key IN (SELECT key FROM hit)
      AND c.recorded <= %(recorded)s AND c.effective <= %(effective)s
    ORDER BY c.key, c.recorded DESC
)
SELECT h.tenant, h.product, h.key, h.revision, c.subject, c.value, c.kind, h.distance,
       coalesce(l.revision = h.revision
                AND (l.expires IS NULL OR l.expires > %(effective)s), false) AS current
FROM hit h
JOIN claim c USING (tenant, product, key, revision)
LEFT JOIN latest l ON l.key = h.key
ORDER BY h.distance, h.key, h.revision
"""


def _params(scope: Scope, **extra: object) -> dict[str, object]:
    return {"tenant": scope.tenant, "product": scope.product, **extra}


def view(
    conn: psycopg.Connection, scope: Scope, subject: str, effective: int, recorded: int
) -> list[tuple[Any, ...]]:
    params = _params(scope, subject=subject, effective=effective, recorded=recorded)
    return [tuple(r) for r in conn.execute(VIEW, params).fetchall()]


def disputed(conn: psycopg.Connection, scope: Scope, effective: int, recorded: int) -> list[str]:
    params = _params(scope, effective=effective, recorded=recorded)
    return [r[0] for r in conn.execute(DISPUTED, params).fetchall()]


def dependents(
    conn: psycopg.Connection, scope: Scope, root: str, *, unscoped: bool = False
) -> list[tuple[Any, ...]]:
    query = DEPENDENTS_UNSCOPED if unscoped else DEPENDENTS
    return [tuple(r) for r in conn.execute(query, _params(scope, root=root)).fetchall()]


def candidates(
    conn: psycopg.Connection, scope: Scope, text: str, k: int, effective: int, recorded: int
) -> list[tuple[Any, ...]]:
    params = _params(scope, query=literal(embed(text)), k=k, effective=effective, recorded=recorded)
    return [tuple(r) for r in conn.execute(CANDIDATES, params).fetchall()]


def explain(conn: psycopg.Connection, query: str, params: dict[str, Any]) -> dict[str, Any]:
    """Run EXPLAIN ANALYZE and keep a compact node tree with timing and buffers."""
    (plan,) = conn.execute(
        "EXPLAIN (ANALYZE, BUFFERS, SETTINGS, FORMAT JSON) " + query, params
    ).fetchone()[0]
    return {
        "execution_ms": plan["Execution Time"],
        "planning_ms": plan["Planning Time"],
        "settings": plan["Plan"].get("Settings", plan.get("Settings", {})),
        "nodes": _nodes(plan["Plan"]),
    }


def _nodes(node: dict[str, Any]) -> dict[str, Any]:
    keep = (
        "Node Type",
        "Index Name",
        "Relation Name",
        "Actual Rows",
        "Actual Loops",
        "Rows Removed by Filter",
    )
    summary = {k: node[k] for k in keep if k in node}
    summary["Shared Hit Blocks"] = node.get("Shared Hit Blocks", 0)
    if node.get("Plans"):
        summary["Plans"] = [_nodes(child) for child in node["Plans"]]
    return summary
