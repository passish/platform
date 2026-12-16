"""Measure the precommitted V006 protocol against a disposable PostgreSQL 17 cluster.

Usage (from the repository root):

    uv run --frozen python -m experiments.p04_storage.run --pg-config PATH --out FILE

PATH is the ``pg_config`` of a local PostgreSQL 17 installation, which is only read and
copied. Add ``--no-pgvector`` to skip the upstream pgvector build. The run writes one JSON
evidence file without local paths and removes every temporary directory it created.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

from experiments.p04_learning.claims import Claim, Scope
from experiments.p04_storage import store
from experiments.p04_storage.cluster import Cluster, disposable_cluster, private_prefix
from experiments.p04_storage.corpus import (
    SCOPES,
    Corpus,
    Workload,
    core_corpus,
    digest,
    embed,
    scaled_corpus,
    workload,
)
from experiments.p04_storage.oracle import Oracle, Row, row

HERE = Path(__file__).resolve().parent
TOLERANCE = 1e-4
CORE_VECTOR = ("returns window days", 8, 12)
MODES = {
    "exact": ("SET enable_indexscan = off", store.NEAREST),
    "hnsw_iterative_off": ("SET hnsw.iterative_scan = off", store.NEAREST),
    "hnsw_default": ("RESET hnsw.iterative_scan", store.NEAREST),
    "hnsw_rls_only": ("RESET hnsw.iterative_scan", store.NEAREST_UNFILTERED),
}


def _connect(cluster: Cluster, db: str, user: str | None = None) -> psycopg.Connection:
    return psycopg.connect(cluster.conninfo(db, user), autocommit=True)


def _check(failures: list[str], label: str, ok: bool) -> bool:
    if not ok:
        failures.append(label)
    return ok


def _verdict(checked: int, failures: list[str]) -> dict[str, Any]:
    return {
        "status": "pass" if not failures else "fail",
        "checked": checked,
        "failures": failures[:20],
    }


def _in_scope(rows: Sequence[Sequence[Any]], scope: Scope) -> bool:
    return all(tuple(r[:2]) == (scope.tenant, scope.product) for r in rows)


# --- relational -----------------------------------------------------------------------


def core_relational(conn: psycopg.Connection, expected: dict[str, Any]) -> dict[str, Any]:
    scopes = {tag: Scope(*pair) for tag, pair in expected["scopes"].items()}
    failures: list[str] = []
    checked = 0
    for tag, cutoffs in expected["views"].items():
        scope = scopes[tag]
        store.scoped(conn, scope)
        for cutoff, subjects in cutoffs.items():
            effective, recorded = map(int, cutoff.split(","))
            for subject, rows in subjects.items():
                want = sorted((scope.tenant, scope.product, *r) for r in rows)
                got = sorted(store.view(conn, scope, subject, effective, recorded))
                checked += 1
                _check(failures, f"view {tag} {cutoff} {subject}", got == want)
            got_disputed = store.disputed(conn, scope, effective, recorded)
            checked += 1
            _check(
                failures, f"disputed {tag} {cutoff}", got_disputed == expected["disputed"][cutoff]
            )
        for root, want_dependents in expected["dependents"][tag].items():
            got_rows = store.dependents(conn, scope, root)
            checked += 1
            _check(
                failures,
                f"dependents {tag} {root}",
                _in_scope(got_rows, scope) and [r[2] for r in got_rows] == want_dependents,
            )
    return _verdict(checked, failures)


def scaled_relational(conn: psycopg.Connection, oracle: Oracle, load: Workload) -> dict[str, Any]:
    failures: list[str] = []
    for scope, subject, effective, recorded in load.views:
        store.scoped(conn, scope)
        got = sorted(store.view(conn, scope, subject, effective, recorded))
        _check(
            failures,
            f"view {subject} {effective},{recorded}",
            got == oracle.view(scope, subject, effective, recorded),
        )
    for scope, effective, recorded in load.disputes:
        store.scoped(conn, scope)
        _check(
            failures,
            f"disputed {effective},{recorded}",
            store.disputed(conn, scope, effective, recorded)
            == oracle.disputed(scope, effective, recorded),
        )
    sizes = []
    for scope, root in load.dependents:
        store.scoped(conn, scope)
        got_rows = store.dependents(conn, scope, root)
        sizes.append(len(got_rows))
        _check(
            failures,
            f"dependents {root}",
            _in_scope(got_rows, scope)
            and [r[2] for r in got_rows] == oracle.dependents(scope, root),
        )
    verdict = _verdict(len(load.views) + len(load.disputes) + len(load.dependents), failures)
    verdict["nonempty_views"] = sum(1 for v in load.views if oracle.view(*v))
    verdict["disputed_per_query"] = [len(oracle.disputed(*d)) for d in load.disputes]
    verdict["dependents"] = {
        "median": statistics.median(sizes),
        "max": max(sizes),
        "empty": sizes.count(0),
    }
    return verdict


def _count(table: str, where: str = "") -> sql.Composed:
    return sql.SQL("SELECT count(*) FROM {}" + where).format(sql.Identifier(table))


def isolation(cluster: Cluster, db: str, vectors: bool) -> dict[str, Any]:
    """C4: row-level security returns nothing without, or outside, the session scope."""
    tables = ["claim", "dependency"] + (["claim_vector"] if vectors else [])
    failures: list[str] = []
    checked = 0
    with _connect(cluster, db, store.RUNTIME) as conn:
        for table in tables:  # never set: current_setting(..., true) is NULL
            (count,) = conn.execute(_count(table)).fetchone()
            checked += 1
            _check(failures, f"unset {table}", count == 0)
        store.scoped(conn, None)
        for table in tables:
            (count,) = conn.execute(_count(table)).fetchone()
            checked += 1
            _check(failures, f"cleared {table}", count == 0)
        store.scoped(conn, SCOPES[0])
        for table in tables:
            (count,) = conn.execute(
                _count(table, " WHERE tenant = %s"), (SCOPES[2].tenant,)
            ).fetchone()
            checked += 1
            _check(failures, f"other tenant {table}", count == 0)
            (count,) = conn.execute(_count(table)).fetchone()
            checked += 1
            _check(failures, f"own scope {table} nonempty", count > 0)
        if vectors:
            other = SCOPES[3]
            rows = conn.execute(
                store.NEAREST,
                {
                    "tenant": other.tenant,
                    "product": other.product,
                    "query": store.literal((1.0,) + (0.0,) * 63),
                    "k": 10,
                },
            ).fetchall()
            checked += 1
            _check(failures, "nearest other scope", rows == [])
    return _verdict(checked, failures)


def negative_controls(
    cluster: Cluster, db: str, vectors: bool, scope: Scope, root: str, text: str
) -> dict[str, Any]:
    """C5: the same checks detect leakage when the scope is deliberately dropped."""
    result: dict[str, Any] = {"root": root}
    with _connect(cluster, db) as owner:  # table owner bypasses row-level security
        rows = store.dependents(owner, scope, root, unscoped=True)
        result["unscoped_traversal_foreign_rows"] = sum(
            1 for r in rows if tuple(r[:2]) != (scope.tenant, scope.product)
        )
        if vectors:
            rows = owner.execute(
                store.NEAREST_UNFILTERED, {"query": store.literal(embed(text)), "k": 10}
            ).fetchall()
            result["unscoped_nearest_foreign_rows"] = sum(
                1 for r in rows if tuple(r[:2]) != (scope.tenant, scope.product)
            )
    detected = all(v > 0 for k, v in result.items() if k.endswith("foreign_rows"))
    return {"status": "pass" if detected else "fail", **result}


def immutability(cluster: Cluster, db: str) -> dict[str, Any]:
    """C6: the runtime role cannot write and the owner cannot rewrite a revision."""
    outcomes: dict[str, str] = {}
    statements = {
        "runtime_insert": (store.RUNTIME, "INSERT INTO claim SELECT * FROM claim LIMIT 1"),
        "runtime_update": (store.RUNTIME, "UPDATE claim SET kind = 'approved'"),
        "runtime_delete": (store.RUNTIME, "DELETE FROM claim"),
        "owner_update": (None, "UPDATE claim SET kind = 'approved' WHERE kind = 'observed'"),
        "owner_delete": (None, "DELETE FROM claim"),
    }
    for label, (user, statement) in statements.items():
        with _connect(cluster, db, user) as conn:
            store.scoped(conn, SCOPES[0])
            try:
                conn.execute(statement)
                outcomes[label] = "allowed"
            except psycopg.errors.InsufficientPrivilege:
                outcomes[label] = "permission denied"
            except psycopg.errors.RaiseException:
                outcomes[label] = "rejected by immutability trigger"
    ok = "allowed" not in outcomes.values()
    return {"status": "pass" if ok else "fail", **outcomes}


def _approved(cluster: Cluster, db: str) -> int:
    with _connect(cluster, db) as owner:
        return owner.execute("SELECT count(*) FROM claim WHERE kind = 'approved'").fetchone()[0]


# --- vectors --------------------------------------------------------------------------


def _acceptable(
    oracle: Oracle, scope: Scope, text: str, k: int
) -> tuple[list[tuple[Row, float]], set[Row]]:
    # Rank every revision in scope: hashed vectors produce many exact distance ties.
    ranked = oracle.nearest(scope, text, sys.maxsize)
    boundary = ranked[min(k, len(ranked)) - 1][1]
    return ranked[:k], {r for r, d in ranked if d <= boundary + TOLERANCE}


def _nearest(
    conn: psycopg.Connection, mode: str, scope: Scope, text: str, k: int
) -> tuple[list[Any], str, dict[str, Any]]:
    setting, query = MODES[mode]
    conn.execute("RESET ALL")
    store.scoped(conn, scope)
    conn.execute(setting)
    params = {
        "tenant": scope.tenant,
        "product": scope.product,
        "query": store.literal(embed(text)),
        "k": k,
    }
    return conn.execute(query, params).fetchall(), query, params


def vectors(
    conn: psycopg.Connection, corpus: Corpus, oracle: Oracle, load: Workload, k: int
) -> dict[str, Any]:
    """C7 exact agreement, C8 authority, and descriptive HNSW recall per mode."""
    stored = {row(c)[:4]: c for c in corpus.claims}
    exact_failures: list[str] = []
    authority_failures: list[str] = []
    recall: dict[str, list[float]] = {mode: [] for mode in MODES}
    leaked: dict[str, int] = dict.fromkeys(MODES, 0)
    noncurrent = 0
    total = 0
    tied: list[int] = []
    for scope, text, effective, recorded in load.vectors:
        top, acceptable = _acceptable(oracle, scope, text, k)
        tied.append(len(acceptable))
        for mode in MODES:
            rows, _query, _params = _nearest(conn, mode, scope, text, k)
            leaked[mode] += sum(1 for r in rows if tuple(r[:2]) != (scope.tenant, scope.product))
            ids = [tuple(r[:4]) for r in rows]
            recall[mode].append(sum(1 for i in ids if i in {a[:4] for a in acceptable}) / k)
            if mode == "exact":
                distances_ok = len(rows) == len(top) and all(
                    abs(r[4] - d) <= TOLERANCE for r, (_o, d) in zip(rows, top, strict=True)
                )
                _check(
                    exact_failures,
                    f"exact {text}",
                    distances_ok and all(i in {a[:4] for a in acceptable} for i in ids),
                )
        conn.execute("RESET ALL")
        store.scoped(conn, scope)
        found = store.candidates(conn, scope, text, k, effective, recorded)
        for tenant, product, key, revision, subject, value, kind, _distance, current in found:
            total += 1
            claim: Claim = stored[(tenant, product, key, revision)]
            truth = oracle.view(scope, subject, effective, recorded)
            is_current = row(claim) in truth
            noncurrent += not current
            _check(
                authority_failures,
                f"candidate {key} r{revision}",
                kind == claim.kind.value
                and value == claim.value
                and current == is_current
                and (tenant, product) == (scope.tenant, scope.product),
            )
    return {
        "C7": _verdict(len(load.vectors), exact_failures),
        "C8": {
            **_verdict(total, authority_failures),
            "candidates": total,
            "noncurrent_candidates": noncurrent,
        },
        "recall_at_k": {
            m: {"mean": round(statistics.fmean(v), 4), "min": min(v)} for m, v in recall.items()
        },
        "foreign_rows": leaked,
        # Rows at or inside the k-th exact distance: above k means ties make recall lenient.
        "acceptable_set_size": {"median": statistics.median(tied), "max": max(tied), "k": k},
    }


def core_vector_example(conn: psycopg.Connection) -> list[dict[str, Any]]:
    """Illustration: lexical neighbours of a return-window question in scope a1."""
    text, effective, recorded = CORE_VECTOR
    store.scoped(conn, SCOPES[0])
    found = store.candidates(conn, SCOPES[0], text, 5, effective, recorded)
    return [
        {
            "key": r[2],
            "revision": r[3],
            "value": r[5],
            "kind": r[6],
            "distance": round(r[7], 4),
            "current": r[8],
        }
        for r in found
    ]


# --- descriptive ----------------------------------------------------------------------


def _timed(
    conn: psycopg.Connection, calls: list[Callable[[], object]], warmup: int, rounds: int
) -> dict[str, float]:
    for _ in range(warmup):
        for call in calls:
            call()
    samples = []
    for _ in range(rounds):
        for call in calls:
            start = time.perf_counter()
            call()
            samples.append((time.perf_counter() - start) * 1000)
    samples.sort()
    return {
        "median_ms": round(statistics.median(samples), 3),
        "p95_ms": round(samples[int(0.95 * (len(samples) - 1))], 3),
        "executions": len(samples),
    }


def latency(
    conn: psycopg.Connection, load: Workload, spec: dict[str, Any], k: int, vectors: bool
) -> dict[str, Any]:
    n, warmup, rounds = spec["sample_per_class"], spec["warmup_rounds"], spec["rounds"]
    conn.execute("RESET ALL")

    def scoped_call(scope: Scope, fn: Callable[[], object]) -> Callable[[], object]:
        def call() -> object:
            store.scoped(conn, scope)
            return fn()

        return call

    classes: dict[str, list[Callable[[], object]]] = {
        "view": [
            scoped_call(s, lambda s=s, x=x, e=e, r=r: store.view(conn, s, x, e, r))
            for s, x, e, r in load.views[:n]
        ],
        "disputed": [
            scoped_call(s, lambda s=s, e=e, r=r: store.disputed(conn, s, e, r))
            for s, e, r in load.disputes[:n]
        ],
        "dependents": [
            scoped_call(s, lambda s=s, x=x: store.dependents(conn, s, x))
            for s, x in load.dependents[:n]
        ],
    }
    result: dict[str, Any] = {
        name: _timed(conn, calls, warmup, rounds) for name, calls in classes.items()
    }
    if vectors:
        for mode in MODES:
            calls: list[Callable[[], object]] = [
                lambda s=s, t=t, m=mode: _nearest(conn, m, s, t, k)
                for s, t, _e, _r in load.vectors[:n]
            ]
            result[f"nearest_{mode}"] = _timed(conn, calls, warmup, rounds)
        conn.execute("RESET ALL")
        calls = [
            scoped_call(s, lambda s=s, t=t, e=e, r=r: store.candidates(conn, s, t, k, e, r))
            for s, t, e, r in load.vectors[:n]
        ]
        result["candidates_resolved"] = _timed(conn, calls, warmup, rounds)
    return {
        **result,
        "note": "client round trip on one local machine, including the scope set_config call;"
        " not portable",
    }


def plans(conn: psycopg.Connection, load: Workload, k: int, vectors: bool) -> dict[str, Any]:
    conn.execute("RESET ALL")
    scope, subject, effective, recorded = load.views[0]
    store.scoped(conn, scope)
    found: dict[str, Any] = {
        "view": store.explain(
            conn,
            store.VIEW,
            {
                "tenant": scope.tenant,
                "product": scope.product,
                "subject": subject,
                "effective": effective,
                "recorded": recorded,
            },
        ),
    }
    scope, effective, recorded = load.disputes[0]
    store.scoped(conn, scope)
    found["disputed"] = store.explain(
        conn,
        store.DISPUTED,
        {
            "tenant": scope.tenant,
            "product": scope.product,
            "effective": effective,
            "recorded": recorded,
        },
    )
    scope, root = load.dependents[0]
    store.scoped(conn, scope)
    found["dependents"] = store.explain(
        conn, store.DEPENDENTS, {"tenant": scope.tenant, "product": scope.product, "root": root}
    )
    if vectors:
        scope, text, _e, _r = load.vectors[0]
        for mode in MODES:
            _rows, query, params = _nearest(conn, mode, scope, text, k)
            found[f"nearest_{mode}"] = store.explain(conn, query, params)
    conn.execute("RESET ALL")
    return found


def sizes(conn: psycopg.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("""
        SELECT c.relname, c.relkind::text, pg_relation_size(c.oid), c.reltuples::bigint
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'i')
        ORDER BY c.relname""").fetchall()
    return [
        {
            "relation": r[0],
            "kind": "table" if r[1] == "r" else "index",
            "bytes": r[2],
            "estimated_rows": r[3],
        }
        for r in rows
    ]


# --- orchestration --------------------------------------------------------------------


def measure(pg_config: Path, with_pgvector: bool) -> dict[str, Any]:
    protocol = json.loads((HERE / "protocol.json").read_text())
    expected = json.loads((HERE / "expected_core.json").read_text())
    spec = protocol["corpus"]["scaled"]
    core = core_corpus()
    scaled = scaled_corpus(spec["seed"], spec["subjects_per_scope"], spec["expectations_per_scope"])
    for name, corpus in (("core", core), ("scaled", scaled)):
        if digest(corpus) != protocol["corpus"][name]["sha256"]:
            raise SystemExit(f"{name} corpus differs from the precommitted digest")
    wspec = protocol["workload"]
    load = workload(
        scaled, wspec["seed"], wspec["views"], wspec["dependency_roots"], wspec["vector_queries"]
    )
    k = wspec["k"]
    core_oracle, scaled_oracle = Oracle(core), Oracle(scaled)
    evidence: dict[str, Any] = {
        "protocol": protocol["id"],
        "corpus": {
            "core": {"claims": len(core.claims), "edges": len(core.edges), "sha256": digest(core)},
            "scaled": {
                "claims": len(scaled.claims),
                "edges": len(scaled.edges),
                "sha256": digest(scaled),
            },
        },
        "workload": {
            "views": len(load.views),
            "disputes": len(load.disputes),
            "dependency_roots": len(load.dependents),
            "vector_queries": len(load.vectors),
            "k": k,
        },
        "environment": {
            "python": platform.python_version(),
            "psycopg": psycopg.__version__,
            "machine": platform.machine(),
            "system": platform.system(),
        },
    }
    acceptance: dict[str, Any] = {}
    leftovers: list[Path] = []
    with private_prefix(pg_config, with_pgvector=with_pgvector) as prefix:
        leftovers.append(prefix.root)
        use_vectors = prefix.pgvector is not None
        evidence["pgvector"] = prefix.pgvector or {
            "status": "unavailable",
            "blocker": prefix.pgvector_blocker,
        }
        with disposable_cluster(prefix.bindir) as cluster:
            leftovers.append(cluster.root)
            with _connect(cluster, "postgres") as admin:
                server = admin.execute(
                    "SELECT current_setting('server_version'), "
                    "current_setting('listen_addresses'), inet_server_addr() IS NULL"
                ).fetchone()
                evidence["server"] = {
                    "version": server[0],
                    "listen_addresses": server[1],
                    "unix_socket_only": server[2],
                }
                store.create_runtime_role(admin)
                for db in ("core", "scaled"):
                    admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
            for db, corpus in (("core", core), ("scaled", scaled)):
                with _connect(cluster, db) as owner:
                    owner.autocommit = False
                    store.create(owner, corpus, vectors=use_vectors)
            if use_vectors:
                with _connect(cluster, "scaled") as owner:
                    evidence["pgvector"]["extversion"] = owner.execute(
                        "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
                    ).fetchone()[0]
            approved_before = {db: _approved(cluster, db) for db in ("core", "scaled")}
            with _connect(cluster, "core", store.RUNTIME) as conn:
                acceptance["C1"] = core_relational(conn, expected)
                if use_vectors:
                    evidence["core_vector_example"] = core_vector_example(conn)
            acceptance["C2"] = _oracle_matches(core_oracle, expected)
            with _connect(cluster, "scaled", store.RUNTIME) as conn:
                acceptance["C3"] = scaled_relational(conn, scaled_oracle, load)
                if use_vectors:
                    vector_result = vectors(conn, scaled, scaled_oracle, load, k)
                    acceptance["C7"] = vector_result.pop("C7")
                    acceptance["C8"] = vector_result.pop("C8")
                    evidence["vectors"] = vector_result
                    conn.execute("RESET ALL")
                    evidence["vectors"]["hnsw_iterative_scan_default"] = conn.execute(
                        "SHOW hnsw.iterative_scan"
                    ).fetchone()[0]
                else:
                    acceptance["C7"] = acceptance["C8"] = {
                        "status": "blocked",
                        "blocker": prefix.pgvector_blocker,
                    }
                evidence["plans"] = plans(conn, load, k, use_vectors)
                evidence["latency"] = latency(conn, load, protocol["latency"], k, use_vectors)
            acceptance["C4"] = {
                db: isolation(cluster, db, use_vectors) for db in ("core", "scaled")
            }
            scaled_root = next(
                (sc, r) for sc, r in load.dependents if scaled_oracle.dependents(sc, r)
            )
            acceptance["C5"] = {
                "core": negative_controls(
                    cluster, "core", use_vectors, SCOPES[0], "returns.window", CORE_VECTOR[0]
                ),
                "scaled": negative_controls(
                    cluster, "scaled", use_vectors, *scaled_root, load.vectors[0][1]
                ),
            }
            acceptance["C6"] = {db: immutability(cluster, db) for db in ("core", "scaled")}
            approved_after = {db: _approved(cluster, db) for db in ("core", "scaled")}
            for db in ("core", "scaled"):
                acceptance["C6"][db]["approved_before"] = approved_before[db]
                acceptance["C6"][db]["approved_after"] = approved_after[db]
                if approved_before[db] != approved_after[db]:
                    acceptance["C6"][db]["status"] = "fail"
            with _connect(cluster, "scaled") as owner:
                evidence["sizes"] = sizes(owner)
    evidence["acceptance"] = acceptance
    evidence["cleanup"] = {
        "temporary_directories": len(leftovers),
        "removed": all(not p.exists() for p in leftovers),
    }
    return evidence


def _oracle_matches(oracle: Oracle, expected: dict[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    checked = 0
    scopes = {tag: Scope(*pair) for tag, pair in expected["scopes"].items()}
    for tag, cutoffs in expected["views"].items():
        scope = scopes[tag]
        for cutoff, subjects in cutoffs.items():
            effective, recorded = map(int, cutoff.split(","))
            for subject, rows in subjects.items():
                want = sorted((scope.tenant, scope.product, *r) for r in rows)
                checked += 1
                _check(
                    failures,
                    f"{tag} {cutoff} {subject}",
                    [tuple(w) for w in want] == oracle.view(scope, subject, effective, recorded),
                )
    return _verdict(checked, failures)


def _statuses(acceptance: dict[str, Any]) -> list[str]:
    found = []
    for value in acceptance.values():
        if "status" in value:
            found.append(value["status"])
        else:
            found.extend(v["status"] for v in value.values())
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure the V006 storage protocol.")
    parser.add_argument("--pg-config", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--no-pgvector", action="store_true")
    args = parser.parse_args(argv)
    evidence = measure(args.pg_config, with_pgvector=not args.no_pgvector)
    args.out.write_text(json.dumps(evidence, indent=1, sort_keys=True) + "\n")
    statuses = _statuses(evidence["acceptance"])
    print(json.dumps({"statuses": statuses, "cleanup": evidence["cleanup"]}))
    return 0 if all(s == "pass" for s in statuses) else 1


if __name__ == "__main__":
    sys.exit(main())
