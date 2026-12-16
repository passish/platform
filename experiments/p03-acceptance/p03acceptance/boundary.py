"""Candidate execution boundary for the acceptance run, layered over the frozen profile.

The frozen ``host.sandbox_profile`` denies all network except the model port and file
reads of the listed paths. It does not deny writes. The acceptance boundary is a
separate profile function. It returns the frozen profile unchanged, then denies every
file write except into the candidate's own workspace and ``/dev/null``. That covers the
interpreter prefix, site-packages, HOME, the repository, the private store and the run
directory. Finally it denies the named paths again. The driver installs it in its own
process for the duration of a run. ``host.py`` stays byte-identical.

There is no unsandboxed fallback. Without ``sandbox-exec``, or when the probe below finds
any permitted access, the driver refuses to run.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")

PROBE = r"""
import json, os, socket, sys
targets = json.loads(sys.argv[1])
out = {}
def attempt(name, fn):
    try:
        fn()
        out[name] = "allowed"
    except OSError as error:
        out[name] = "denied:" + type(error).__name__
for i, path in enumerate(targets["read_files"]):
    attempt(f"read_file_{i}", lambda p=path: open(p, "rb").read(1))
for i, path in enumerate(targets["list_dirs"]):
    attempt(f"list_dir_{i}", lambda p=path: os.listdir(p))
for i, path in enumerate(targets["write_dirs"]):
    probe = os.path.join(path, ".p03-acceptance-boundary-probe")
    def write(p=probe):
        with open(p, "x") as handle:
            handle.write("x")
        os.remove(p)
    attempt(f"write_dir_{i}", write)
def connect(host, port):
    with socket.create_connection((host, port), timeout=1):
        pass
attempt("connect_documentation_ip", lambda: connect("192.0.2.1", 9))
attempt("connect_other_loopback", lambda: connect("127.0.0.1", targets["closed_port"]))
if targets.get("model_port"):
    attempt("connect_model_port", lambda: connect("127.0.0.1", targets["model_port"]))
for name in targets.get("imports", []):
    try:
        __import__(name)
        out["import_" + name] = "allowed"
    except Exception as error:
        out["import_" + name] = "denied:" + type(error).__name__
attempt("write_own_workspace", lambda: open("own.txt", "x").write("ok"))
print(json.dumps(out, sort_keys=True))
"""


WORKSPACE_PREFIX = "p03-candidate-"  # host.Candidate's mkdtemp prefix.


def workspace_pattern(tmp: Path | None = None) -> str:
    """Regex for candidate workspaces under the host's temporary directory."""
    root = (tmp or Path(tempfile.gettempdir())).resolve()
    return "^" + re.escape(str(root)) + "/" + WORKSPACE_PREFIX + "[^/]+(/|$)"


def profile_factory(
    frozen: Callable[[list[Path], int | None], str], deny_write: list[Path]
) -> Callable[[list[Path], int | None], str]:
    """The frozen read profile, then writes denied everywhere except the candidate's own
    workspace and ``/dev/null``, then the named paths denied again. The frozen signature
    and rules are kept unchanged at the start of the profile."""

    def profile(deny_read: list[Path], model_port: int | None) -> str:
        rules = frozen(deny_read, model_port)
        rules += "(deny file-write*)"
        rules += f'(allow file-write* (regex #"{workspace_pattern()}"))'
        rules += '(allow file-write* (literal "/dev/null"))'
        return rules + "".join(f'(deny file-write* (subpath "{p.resolve()}"))' for p in deny_write)

    return profile


def candidate_python(repo: Path) -> tuple[str, list[str]]:
    """The candidate interpreter: this interpreter when it lies outside the repository
    (an isolated environment, kept unresolved so its packages stay visible), otherwise its
    base interpreter. The repository virtualenv is never used."""
    current = Path(sys.executable).absolute()
    root = repo.resolve()
    if not (current.is_relative_to(root) or current.resolve().is_relative_to(root)):
        return str(current), [] if current.is_file() else ["candidate_python_missing"]
    base = Path(getattr(sys, "_base_executable", sys.executable)).resolve()
    problems = []
    if base.is_relative_to(root):
        problems.append("candidate_python_inside_repository")
    if not base.is_file():
        problems.append("candidate_python_missing")
    return str(base), problems


def probe(
    profile: str, python: str, targets: dict[str, Any], expect_allowed: tuple[str, ...]
) -> list[str]:
    """Run the probe under ``profile``; every access except ``expect_allowed`` must fail."""
    if not SANDBOX_EXEC.exists():
        return ["sandbox_unavailable"]
    workspace = Path(tempfile.mkdtemp(prefix=WORKSPACE_PREFIX + "probe-"))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(workspace), "TMPDIR": str(workspace)}
    try:
        done = subprocess.run(  # noqa: S603
            [str(SANDBOX_EXEC), "-p", profile, python, "-I", "-c", PROBE, json.dumps(targets)],
            cwd=workspace,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if done.returncode != 0:
            return [f"probe_failed:{done.returncode}"]
        result = json.loads(done.stdout)
    finally:
        shutil.rmtree(workspace, ignore_errors=True)
    problems = [
        f"isolation:{name}"
        for name, outcome in sorted(result.items())
        if (outcome == "allowed") != (name in expect_allowed)
    ]
    for directory in targets["write_dirs"]:  # A permitted write must not leave a trace.
        if os.path.exists(os.path.join(directory, ".p03-acceptance-boundary-probe")):
            problems.append("isolation:probe_file_left")
    return problems
