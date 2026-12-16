"""Private PostgreSQL prefix, optional pgvector build and a disposable socket-only cluster.

Everything is created under one temporary directory owned by the run and removed afterwards.
The local PostgreSQL installation is only read: its directories are copied with the same
relative layout so the relocatable binaries resolve extensions inside the private copy.
No TCP listener is opened and no existing server is contacted.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

__all__ = ["PGVECTOR", "Cluster", "Prefix", "disposable_cluster", "private_prefix"]

# Upstream tag and the commit it pointed to when this experiment was staged.
PGVECTOR = {
    "repository": "https://github.com/pgvector/pgvector",
    "tag": "v1.0.0",
    "commit": "5ffa949c3f286ec8fe3b37ec4c17dd24d2522afc",
    "license": "PostgreSQL",
}
_DIRS = ("bindir", "pkglibdir", "sharedir", "includedir", "pkgincludedir", "libdir")
_OWNER = "p04_owner"


def _clean_env() -> dict[str, str]:
    """Drop libpq variables so nothing can redirect a command to another server."""
    return {k: v for k, v in os.environ.items() if not k.startswith("PG")}


def _run(*args: str | Path, cwd: Path | None = None) -> str:
    result = subprocess.run(
        [str(a) for a in args],
        cwd=cwd,
        env=_clean_env(),
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@dataclass(frozen=True, slots=True)
class Prefix:
    root: Path
    bindir: Path
    pgvector: dict[str, str] | None  # verified build record, or None when unavailable
    pgvector_blocker: str | None


def _copy_installation(pg_config: Path, root: Path) -> Path:
    paths = {name: Path(_run(pg_config, f"--{name}")).resolve() for name in _DIRS}
    common = Path(os.path.commonpath([str(p) for p in paths.values()]))
    copied: list[Path] = []
    for source in sorted(set(paths.values()), key=lambda p: len(p.parts)):
        if any(source.is_relative_to(done) for done in copied):
            continue
        shutil.copytree(source, root / source.relative_to(common), symlinks=False)
        copied.append(source)
    bindir = root / paths["bindir"].relative_to(common)
    relocated = Path(_run(bindir / "pg_config", "--pkglibdir")).resolve()
    if not relocated.is_relative_to(root.resolve()):
        raise RuntimeError("copied pg_config does not resolve inside the private prefix")
    return bindir


def _build_pgvector(bindir: Path, work: Path) -> dict[str, str]:
    source = work / "pgvector"
    _run(
        "git",
        "-c",
        "advice.detachedHead=false",
        "clone",
        "--quiet",
        "--depth",
        "1",
        "--branch",
        PGVECTOR["tag"],
        PGVECTOR["repository"],
        source,
    )
    commit = _run("git", "-C", source, "rev-parse", "HEAD")
    if commit != PGVECTOR["commit"]:
        raise RuntimeError(f"pgvector tag resolved to unexpected commit {commit}")
    pg_config = f"PG_CONFIG={bindir / 'pg_config'}"
    _run("make", "-s", pg_config, cwd=source)
    _run("make", "-s", "install", pg_config, cwd=source)
    installed = Path(_run(bindir / "pg_config", "--sharedir")) / "extension" / "vector.control"
    if not installed.resolve().is_relative_to(work.resolve()):
        raise RuntimeError("pgvector was not installed inside the private prefix")
    return {**PGVECTOR, "verified_commit": commit}


@contextmanager
def private_prefix(pg_config: Path, *, with_pgvector: bool) -> Iterator[Prefix]:
    work = Path(tempfile.mkdtemp(prefix="p04pfx-"))
    try:
        bindir = _copy_installation(pg_config, work / "root")
        record: dict[str, str] | None = None
        blocker: str | None = None
        if with_pgvector:
            try:
                record = _build_pgvector(bindir, work)
            except (OSError, subprocess.CalledProcessError, RuntimeError) as error:
                blocker = f"pgvector staging failed: {type(error).__name__}"
        else:
            blocker = "pgvector staging not requested"
        yield Prefix(work, bindir, record, blocker)
    finally:
        shutil.rmtree(work)


@dataclass(frozen=True, slots=True)
class Cluster:
    root: Path
    socket: Path
    port: int
    owner: str

    def conninfo(self, dbname: str, user: str | None = None) -> str:
        # host is a directory: libpq uses the Unix socket there and never resolves a hostname.
        return f"host={self.socket} port={self.port} dbname={dbname} user={user or self.owner}"


@contextmanager
def disposable_cluster(bindir: Path, port: int = 5432) -> Iterator[Cluster]:
    """initdb into a fresh temporary directory, start socket-only, stop and delete on exit."""
    root = Path(tempfile.mkdtemp(prefix="p04pg-"))
    data, socket = root / "data", root / "s"
    socket.mkdir(mode=0o700)
    started = False
    try:
        _run(
            bindir / "initdb",
            "-D",
            data,
            "-U",
            _OWNER,
            "-A",
            "trust",
            "-E",
            "UTF8",
            "--locale=C",
            "--no-instructions",
        )
        (data / "pg_hba.conf").write_text("local all all trust\n")
        with (data / "postgresql.conf").open("a") as conf:
            conf.write(
                f"listen_addresses = ''\nunix_socket_directories = '{socket}'\n"
                f"unix_socket_permissions = 0700\nport = {port}\n"
            )
        _run(bindir / "pg_ctl", "-D", data, "-l", root / "server.log", "-w", "start")
        started = True
        yield Cluster(root, socket, port, _OWNER)
    finally:
        if started:
            _run(bindir / "pg_ctl", "-D", data, "-m", "fast", "-w", "stop")
        shutil.rmtree(root)
