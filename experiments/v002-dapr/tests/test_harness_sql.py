"""Harness SQL against the real schema, on a private native PostgreSQL (no containers).

Starts a throwaway cluster that listens only on a Unix socket in a new temporary
directory, applies ``sql/ledger.sql`` and ``sql/target.sql``, and runs the real harness
scenario functions whose SQL does not need Dapr. Skipped when no PostgreSQL server
binaries are found (set ``V002_PG_BIN`` to their directory).
"""

import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import run

ROOT = Path(__file__).resolve().parents[1]


def _sh(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=120)


def _pg_bin() -> Path | None:
    candidates = [os.environ.get("V002_PG_BIN", "")]
    found = shutil.which("initdb")
    candidates.append(str(Path(found).parent) if found else "")
    candidates += sorted(glob.glob("/opt/homebrew/opt/postgresql@*/bin"), reverse=True)
    candidates += sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True)
    for c in candidates:
        if c and (Path(c) / "initdb").exists() and (Path(c) / "pg_ctl").exists():
            return Path(c)
    return None


@pytest.fixture(scope="module")
def cluster() -> Iterator[tuple[Path, str]]:
    bin_dir = _pg_bin()
    if bin_dir is None:
        pytest.skip("no PostgreSQL server binaries; set V002_PG_BIN")
    # Short private path: Unix socket paths are limited to about 100 characters.
    base = Path(tempfile.mkdtemp(prefix="v2pg"))
    data, sock = base / "data", str(base)
    try:
        _sh(
            [str(bin_dir / "initdb"), "-D", str(data), "-U", "v002", "--auth=trust", "-E", "UTF8"],
        )
        options = f"-k {sock} -c listen_addresses='' -p 54329"
        log = str(base / "pg.log")
        _sh(
            [str(bin_dir / "pg_ctl"), "-D", str(data), "-o", options, "-l", log, "-w", "start"],
        )
        psql = [
            str(bin_dir / "psql"),
            "-h",
            sock,
            "-p",
            "54329",
            "-U",
            "v002",
            "-v",
            "ON_ERROR_STOP=1",
        ]
        for db in ("passish", "target", "dapr"):
            _sh([*psql, "-d", "postgres", "-c", f"CREATE DATABASE {db}"])
        _sh([*psql, "-d", "passish", "-f", str(ROOT / "sql/ledger.sql")])
        _sh([*psql, "-d", "target", "-f", str(ROOT / "sql/target.sql")])
        yield bin_dir, sock
    finally:
        subprocess.run(
            [str(bin_dir / "pg_ctl"), "-D", str(data), "-m", "immediate", "stop"],
            check=False,
            capture_output=True,
        )
        shutil.rmtree(base, ignore_errors=True)


class LocalEnv(run.Env):
    """The harness Env with ``sql`` and ``ctl`` pointed at the private cluster."""

    bin_dir: Path = Path()
    sock: str = ""

    def dsn(self, db: str) -> str:
        return f"host={self.sock} port=54329 dbname={db} user=v002"

    def sql(self, db: str, query: str) -> list[list[str]]:
        name = {"ledger": "passish", "dapr": "dapr", "target": "target"}[db]
        cmd = [str(self.bin_dir / "psql"), "-h", self.sock, "-p", "54329", "-U", "v002"]
        cmd += ["-d", name, "-At", "-F", "\t", "-v", "ON_ERROR_STOP=1", "-c", query]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise RuntimeError(f"psql: {proc.stderr.strip()[:500]}")
        return [line.split("\t") for line in proc.stdout.split("\n") if line]

    def ctl(self, *args: str, timeout: float = 120) -> dict[str, Any]:
        env = {**os.environ, "LEDGER_DSN": self.dsn("passish"), "PYTHONPATH": str(ROOT / "src")}
        proc = subprocess.run(
            [sys.executable, "-m", "v002dapr.ctl", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=True,
        )
        result = json.loads(proc.stdout.splitlines()[-1])
        self.note("ctl", args=list(args), result=result)
        return result


@pytest.fixture
def env(cluster: tuple[Path, str], tmp_path: Path) -> LocalEnv:
    e = LocalEnv("r00000000abcd", tmp_path)
    e.bin_dir, e.sock = cluster
    return e


def test_insert_without_instance_id_is_rejected(env: LocalEnv) -> None:
    """The defect class this guards against: the schema requires an instance ID."""
    with pytest.raises(RuntimeError, match="instance_id"):
        env.sql(
            "ledger",
            "INSERT INTO operations (operation_key, mission_id, org, product, state, max_attempts)"
            " VALUES ('k-missing', 'm-missing', 'o', 'shop', 'committed', 1)",
        )


def test_dedupe_concurrent_harness_path(env: LocalEnv) -> None:
    result = run.dedupe_concurrent(env, "dedupe-concurrent")
    assert result["checks"] and all(result["checks"].values()), result


def test_dedupe_scoped_identity_harness_path(env: LocalEnv) -> None:
    result = run.dedupe_scoped_identity(env, "dedupe-scoped-identity")
    assert result["checks"] and all(result["checks"].values()), result
    mission = f"{env.run_id}-dedupe-scoped-identity"
    instances = env.sql(
        "ledger",
        f"SELECT instance_id FROM operations WHERE mission_id='{mission}' ORDER BY instance_id",
    )
    assert len({r[0] for r in instances}) == 3


def test_harness_reads_and_fixtures_match_schema(env: LocalEnv) -> None:
    """Exercise the other harness SQL that needs no Dapr: observe, fixtures, totals."""
    s = run.spec(env, "schema-probe", "shop")
    run.synthetic_op(env, s["operation_key"], s["mission_id"], s["org"], "shop")
    instance = f"{s['org']}__shop__{s['mission_id']}"
    run.chaos(env, s, "before_submit")  # positional insert into chaos
    env.sql("ledger", f"INSERT INTO chaos VALUES ('{s['mission_id']}', 'during_evidence', 1, 25)")
    env.sql(
        "ledger",
        "INSERT INTO chaos_fired (instance_id, point, worker) VALUES"
        f" ('{instance}', 'before_submit', 'w1')",
    )
    run.fault(env, "shop", "lookup_unavailable", 1)
    env.sql("ledger", "INSERT INTO budgets VALUES ('org-probe', 'shop', 3, 0)")
    env.sql("target", "INSERT INTO holds (product, operation_key) VALUES ('shop', 'k-hold')")
    env.ctl("complete-concurrent", "--key", s["operation_key"], "--threads", "1")
    obs = env.observe(s["mission_id"], s["operation_key"])
    assert obs["ledger_operation"]["state"] == "committed"
    assert obs["chaos_fired"] == [["before_submit", "w1"]]
    assert [b[1] for b in obs["business_completions"]] == ["committed"]
    assert obs["recovery_seconds"] is not None
    assert run.target_totals(env) == {"submissions": 0, "effects": 0}
    never = run.reconciler_never_submits(env, "reconciler-never-submits")
    assert never["checks"]["no_submission_by_any_reconciler"]
    resolve = env.ctl("resolve", "--id", s["mission_id"])
    assert resolve["resolve"] == "ok" and resolve["instance_id"] == instance
