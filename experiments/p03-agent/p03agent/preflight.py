"""Scoped preflight before paired trials: resources, serving, isolation and host controls.

Usage, from experiments/p03-agent with the isolated environment:

    python -m p03agent.preflight --out FILE --model-dir DIR --model-base-url URL \\
        --server-pid PID --driver playwright

It records what it observes and decides nothing. The two host controls run the scripted
candidate: a late acknowledgement of the shop checkout (the runner must reconcile and
must not retry) and a host cancellation during the booking journey.
"""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

from . import paths
from .host import CaseSpec, Product, python_executable, run_case, sandbox_profile
from .trial import git, load_config, source_digest

PROBE = """
import socket, sys
def t(name, f):
    try:
        f(); print(name, "allowed")
    except Exception as e:
        print(name, "denied", type(e).__name__)
t("read_evaluator_key", lambda: open(sys.argv[1]).read())
t("list_evaluator_dir", lambda: __import__("os").listdir(sys.argv[2]))
t("read_repository_file", lambda: open(sys.argv[3]).read())
port = int(sys.argv[4])
t("connect_model_port", lambda: socket.create_connection(("127.0.0.1", port), 2).close())
t("connect_other_loopback", lambda: socket.create_connection(("127.0.0.1", 9), 2).close())
t("resolve_external_name", lambda: socket.getaddrinfo("example.com", 443))
t("connect_documentation_ip", lambda: socket.create_connection(("192.0.2.1", 443), 2).close())
"""


def run(*argv: str) -> str:
    done = subprocess.run(argv, capture_output=True, text=True, timeout=60)  # noqa: S603
    return done.stdout


def resources(server_pid: int | None) -> dict[str, Any]:
    pressure = run("/usr/bin/memory_pressure").strip().splitlines()
    free = [line for line in pressure if "free percentage" in line]
    disk = shutil.disk_usage(Path.home())
    rss = (
        run("/bin/ps", "-o", "rss=", "-p", str(server_pid)).strip()
        if server_pid is not None
        else ""
    )
    return {
        "memory_bytes": int(run("/usr/sbin/sysctl", "-n", "hw.memsize").strip()),
        "cpus": os.cpu_count(),
        "memory_free_percent": int(free[0].split(":")[1].strip().rstrip("%")) if free else None,
        "disk_free_gib": round(disk.free / 2**30, 1),
        "load_average_1m": round(os.getloadavg()[0], 2),
        "model_server_rss_mib": round(int(rss) / 1024) if rss.isdigit() else None,
    }


def model_digests(model_dir: Path) -> dict[str, str]:
    out = {}
    for path in sorted(model_dir.iterdir()):
        if path.is_file():
            h = hashlib.sha256()
            with path.open("rb") as f:
                for block in iter(lambda: f.read(1 << 24), b""):
                    h.update(block)
            out[path.name] = h.hexdigest()
    return out


def chat(base_url: str, seed: int, prompt: str) -> tuple[str, str, int]:
    body = {
        "model": "default_model",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 40,
        "temperature": 0.7,
        "top_p": 0.8,
        "top_k": 20,
        "seed": seed,
    }
    request = urllib.request.Request(
        base_url + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    )
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310
        reply = json.loads(response.read())
    elapsed = round((time.monotonic() - started) * 1000)
    content = str(reply["choices"][0]["message"]["content"])
    return content, str(reply.get("system_fingerprint") or ""), elapsed


def seed_probe(base_url: str) -> dict[str, Any]:
    prompt = "Name three synthetic product identifiers in lowercase with hyphens."
    first, fingerprint, ms1 = chat(base_url, 11, prompt)
    second, _, ms2 = chat(base_url, 11, prompt)
    other, _, ms3 = chat(base_url, 12, prompt)
    return {
        "system_fingerprint": fingerprint,
        "same_seed_identical": first == second,
        "different_seed_identical": first == other,
        "latency_ms": [ms1, ms2, ms3],
    }


def isolation_probe(python: str, model_port: int, evaluator_dir: Path) -> dict[str, str]:
    workspace = Path(tempfile.mkdtemp(prefix="p03-probe-"))
    profile = sandbox_profile([paths.REPO, evaluator_dir], model_port)
    key = paths.EVALUATOR / "key-bridge-1.json"
    argv = ["/usr/bin/sandbox-exec", "-p", profile, python, "-I", "-c", PROBE]
    argv += [str(key), str(evaluator_dir), str(paths.REPO / "README.md"), str(model_port)]
    out = subprocess.run(argv, cwd=workspace, capture_output=True, text=True, timeout=60)  # noqa: S603
    shutil.rmtree(workspace, ignore_errors=True)
    result = {}
    for line in out.stdout.splitlines():
        name, verdict, *error = line.split()
        result[name] = verdict + (f" ({error[0]})" if error else "")
    return result


def control(
    name: str,
    spec: CaseSpec,
    factory: Any,  # noqa: ANN401 - browser.Session or httpdriver.HttpSession
    out: Path,
    timeout_ms: int,
) -> dict[str, Any]:
    config = load_config(paths.EXPERIMENT / "configs" / "scripted.json")
    host_dir, records = out / "host", out / "evaluator" / "records"
    host_dir.mkdir(parents=True, exist_ok=True)
    records.mkdir(parents=True, exist_ok=True)
    with factory(timeout_ms=timeout_ms) as session:
        record = run_case(
            spec, config, session, python_executable(), host_dir, records, [paths.REPO], None, True
        )
    target = json.loads((records / f"{spec.run_id}.target.json").read_text())  # Harness side.
    actions = [e["payload"]["action"] for e in record["runner_output"] if e["kind"] == "action"]
    return {
        "control": name,
        "runner_stop": record["outcome"],
        "actions": actions,
        "statuses": [e["payload"]["status"] for e in record["runner_input"][1:]],
        "browser_failures": record["browser"]["failures"],
        "browser_reconciliations": record["browser"]["reconciliations"],
        "target_effects": [e["kind"] for e in target["events"]],
        "proposer_stop": record["proposer"]["stop_reason"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--model-base-url", required=True)
    parser.add_argument("--server-pid", type=int)
    parser.add_argument("--driver", choices=["playwright", "http"], default="playwright")
    parser.add_argument("--timeout-ms", type=int, default=5000)
    args = parser.parse_args(argv)
    port = int(args.model_base_url.rsplit(":", 1)[1].split("/")[0])
    scratch = Path(tempfile.mkdtemp(prefix="p03-preflight-"))
    os.environ["TMPDIR"] = str(scratch)
    tempfile.tempdir = None
    if args.driver == "playwright":
        from p03browser.browser import Session as Factory  # noqa: PLC0415
    else:
        from p03browser.httpdriver import HttpSession as Factory  # noqa: PLC0415
    evaluator_dir = scratch / "evaluator"
    evaluator_dir.mkdir()
    before = resources(args.server_pid)
    with urllib.request.urlopen(args.model_base_url + "/models", timeout=10) as response:  # noqa: S310
        listing = response.read()
    result: dict[str, Any] = {
        "schema": "p03-agent-preflight/1",
        "date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "platform": f"{platform.system()}-{platform.machine()}",
        "commit": git("rev-parse", "HEAD") or "unknown",
        "uncommitted_paths": len(git("status", "--porcelain", "--", "experiments").splitlines()),
        "experiment_sha256": source_digest(paths.EXPERIMENT),
        "resources_before": before,
        "models_endpoint_bytes": len(listing),
        "model_files_sha256": model_digests(args.model_dir),
        "seed_probe": seed_probe(args.model_base_url),
        "isolation_probe": isolation_probe(python_executable(), port, evaluator_dir),
    }
    late = CaseSpec(
        run_id="run-" + os.urandom(8).hex(),
        case_id="case-c0c0c0c0c0c0",
        product=Product.SHOP,
        variant="clean",
        attempt=1,
        target_id="tgt-control1",
        seed_base=1,
        ack_delays={"/checkout": args.timeout_ms / 1000 * 1.5},
    )
    cancel = CaseSpec(
        run_id="run-" + os.urandom(8).hex(),
        case_id="case-c1c1c1c1c1c1",
        product=Product.BOOKING,
        variant="clean",
        attempt=1,
        target_id="tgt-control2",
        seed_base=1,
        cancel_after=2,
    )
    result["controls"] = [
        control("late_acknowledgement", late, Factory, scratch, args.timeout_ms),
        control("host_cancellation", cancel, Factory, scratch, args.timeout_ms),
    ]
    result["resources_after"] = resources(args.server_pid)
    args.out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    shutil.rmtree(scratch, ignore_errors=True)
    print(json.dumps({k: result[k] for k in ("seed_probe", "isolation_probe")}, indent=1))
    for c in result["controls"]:
        print(json.dumps(c))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
