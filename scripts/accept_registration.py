"""Disposable native acceptance stack; never connects to an ambient database.

Run with the frozen environment and pinned Bun on PATH. Supply PostgreSQL's bin
directory explicitly. While --hold is active, use the printed local browser URL;
write 'finish' to the private control file to verify restart and clean up.
"""

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import psycopg

ROOT = Path(__file__).resolve().parents[1]


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def run(command, **kwargs):
    return subprocess.run(command, check=True, capture_output=True, text=True, **kwargs).stdout


def wait_ready(url):
    for _ in range(100):
        try:
            if httpx.get(url, timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise RuntimeError("Owned local service did not become ready")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--hold", action="store_true")
    parser.add_argument(
        "--checks", action="store_true", help="Run make check using the owned test server"
    )
    args = parser.parse_args()
    report = {"source_sha": run(["git", "rev-parse", "HEAD"]).strip(), "checks": []}
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    processes = []
    pg_ctl = str(args.postgres_bin / "pg_ctl")
    with tempfile.TemporaryDirectory(prefix="psh17-") as temporary:
        directory = Path(temporary)
        data = directory / "data"
        db_port, api_port, web_port = port(), port(), port()
        report["versions"] = {
            "python": sys.version.split()[0],
            "postgres": run([str(args.postgres_bin / "postgres"), "--version"]).strip(),
            "bun": run(["bun", "--version"]).strip(),
            "node": run(["node", "--version"]).strip(),
        }
        assert report["versions"]["bun"] == "1.4.5", "Use repository-pinned Bun"
        assert report["versions"]["node"] == "v26.15.0", "Use repository-pinned Node"
        admin = f"postgresql://acceptance_admin@127.0.0.1:{db_port}/postgres"
        database = f"postgresql://passish_migrator@127.0.0.1:{db_port}/acceptance"
        runtime = f"postgresql://passish@127.0.0.1:{db_port}/acceptance"
        tokens = {name: secrets.token_urlsafe(32) for name in ("owner", "outsider", "reader")}
        identities = {
            token: {
                "principal_id": f"synthetic-{name}",
                "can_create_organizations": name != "reader",
            }
            for name, token in tokens.items()
        }
        (directory / "tokens.json").write_text(json.dumps(tokens))
        (directory / "tokens.json").chmod(0o600)
        env = {
            **os.environ,
            "PASSISH_ENVIRONMENT": "local",
            "PASSISH_DATABASE_URL": runtime,
            "PASSISH_LOCAL_IDENTITIES": json.dumps(identities),
        }
        api_url = f"http://127.0.0.1:{api_port}"
        web_url = f"http://127.0.0.1:{web_port}"

        def start_api():
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "passish_api.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(api_port),
                    "--no-access-log",
                ],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            processes.append(process)
            wait_ready(api_url + "/readyz")
            return process

        def rest(method, path, body=None, actor="owner", expected=200):
            response = httpx.request(
                method,
                api_url + "/api/v1" + path,
                json=body,
                headers={
                    "Authorization": "Bearer " + tokens[actor],
                    "X-Request-ID": "synthetic-acceptance",
                },
                timeout=5,
            )
            assert response.status_code == expected, (method, path, response.status_code)
            return response.json()

        def mcp(tool, arguments=None, actor="owner", failed=False):
            response = httpx.post(
                api_url + "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments or {}},
                },
                headers={
                    "Authorization": "Bearer " + tokens[actor],
                    "X-Request-ID": "synthetic-acceptance",
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": "2025-11-25",
                },
                timeout=5,
            )
            assert response.status_code == 200
            result = response.json()["result"]
            assert result.get("isError", False) == failed
            assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
            return result["structuredContent"]

        try:
            run(
                [
                    str(args.postgres_bin / "initdb"),
                    "-D",
                    str(data),
                    "--auth=trust",
                    "--username=acceptance_admin",
                ]
            )
            run(
                [
                    pg_ctl,
                    "-D",
                    str(data),
                    "-l",
                    str(directory / "postgres.log"),
                    "-o",
                    f"-h 127.0.0.1 -p {db_port} -k {directory}",
                    "-w",
                    "start",
                ]
            )
            with psycopg.connect(admin, autocommit=True) as conn:
                conn.execute(
                    "CREATE ROLE passish_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE"
                )
                conn.execute("CREATE ROLE passish LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE")
                conn.execute("CREATE DATABASE acceptance OWNER passish_migrator")
            run(
                [sys.executable, "-m", "passish_api.migrate"],
                env={**os.environ, "PASSISH_DATABASE_URL": database},
            )
            api = start_api()
            assert httpx.get(api_url + "/healthz").json() == {"status": "ok"}
            org = rest(
                "POST",
                "/organizations",
                {"key": "reference", "display_name": "Synthetic Reference"},
                expected=201,
            )
            foreign = rest(
                "POST",
                "/organizations",
                {"key": "other", "display_name": "Synthetic Other"},
                actor="outsider",
                expected=201,
            )
            with psycopg.connect(database) as conn:
                conn.execute(
                    "INSERT INTO memberships VALUES (%s,'synthetic-reader','reader')",
                    (org["organization_id"],),
                )
            root = f"/organizations/{org['organization_id']}/products"
            records = []
            for key, name, component in [
                ("shop", "Synthetic Shop", "storefront"),
                ("booking", "Synthetic Booking", "scheduling"),
            ]:
                product = rest("POST", root, {"key": key, "display_name": name}, expected=201)
                identity = {
                    "organization_id": org["organization_id"],
                    "product_id": product["product_id"],
                }
                path = root + "/" + product["product_id"]
                assert rest("GET", path) == mcp("get_product", identity)
                for kind, child_key in [("system", component), ("environment", "test")]:
                    child = mcp(
                        "register_" + kind,
                        {**identity, "key": child_key, "display_name": name + " " + kind},
                    )
                    assert rest("GET", path + "/" + kind + "s") == mcp(
                        "list_" + kind + "s", identity
                    )
                    rename = {
                        "display_name": name + " " + kind + " updated",
                        "expected_revision": 1,
                    }
                    changed = rest("PATCH", path + "/" + kind + "s/" + child[kind + "_id"], rename)
                    assert changed["revision"] == 2
                    assert rest(
                        "PATCH",
                        path + "/" + kind + "s/" + child[kind + "_id"],
                        rename,
                        expected=409,
                    ) == mcp(
                        "rename_" + kind,
                        {**identity, kind + "_id": child[kind + "_id"], **rename},
                        failed=True,
                    )
                for display in [name, "Changed duplicate payload"]:
                    assert rest(
                        "POST", root, {"key": key, "display_name": display}, expected=409
                    ) == mcp(
                        "register_product",
                        {
                            "organization_id": org["organization_id"],
                            "key": key,
                            "display_name": display,
                        },
                        failed=True,
                    )
                for actor, status in [("reader", 403), ("outsider", 404)]:
                    assert rest(
                        "PATCH",
                        path,
                        {"display_name": "Denied", "expected_revision": 1},
                        actor=actor,
                        expected=status,
                    ) == mcp(
                        "rename_product",
                        {**identity, "display_name": "Denied", "expected_revision": 1},
                        actor=actor,
                        failed=True,
                    )
                for suffix, tool in [
                    ("", "get_product"),
                    ("/systems", "list_systems"),
                    ("/environments", "list_environments"),
                    ("/history", "list_registry_history"),
                ]:
                    assert rest("GET", path + suffix, actor="outsider", expected=404) == mcp(
                        tool, identity, actor="outsider", failed=True
                    )
                history = rest("GET", path + "/history")
                assert history == mcp("list_registry_history", identity)
                assert len(history["items"]) == 5
                assert all(
                    event["product_id"] == product["product_id"] for event in history["items"]
                )
                records.append(product)
            assert rest("GET", "/session") == mcp("get_session")
            assert rest("GET", root) == mcp(
                "list_products", {"organization_id": org["organization_id"]}
            )
            for case in ("shop-a", "shop-b", "booking-a", "booking-b"):
                observation = json.loads(run([sys.executable, "-m", "evaluation", case]))
                assert observation
            report["checks"].append(
                "two reference products, children, scoped histories, "
                "duplicate/stale/denied requests and REST/MCP parity"
            )
            report["checks"].append(
                "reference-v1 shop/booking clean and seeded observation commands"
            )
            report["organization"] = org
            report["foreign_organization"] = foreign
            report["products"] = records
            (directory / "session.json").write_text(
                json.dumps(
                    {
                        "api_url": api_url,
                        "web_url": web_url,
                        "organization": org,
                        "products": records,
                        "tokens_file": str(directory / "tokens.json"),
                    }
                )
            )
            (directory / "session.json").chmod(0o600)
            if args.checks:
                print(
                    run(
                        ["make", "check"],
                        cwd=ROOT,
                        env={**os.environ, "PASSISH_TEST_ADMIN_URL": admin},
                    ),
                    flush=True,
                )
                report["checks"].append("make check with owned real PostgreSQL server")
            if args.hold:
                web = subprocess.Popen(
                    [
                        "bun",
                        "run",
                        "--cwd",
                        "apps/web",
                        "dev",
                        "--port",
                        str(web_port),
                        "--strictPort",
                    ],
                    cwd=ROOT,
                    env={**os.environ, "PASSISH_API_PROXY": api_url},
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                processes.append(web)
                wait_ready(web_url)
                print(
                    json.dumps(
                        {
                            "private_directory": str(directory),
                            "web_url": web_url,
                            "api_url": api_url,
                        }
                    ),
                    flush=True,
                )
                while not (directory / "finish").exists():
                    if api.poll() is not None or web.poll() is not None:
                        raise RuntimeError("Owned stack process exited before acceptance finished")
                    time.sleep(0.2)
            before = {
                p["product_id"]: {
                    suffix: rest("GET", root + "/" + p["product_id"] + suffix)
                    for suffix in ("", "/systems", "/environments", "/history")
                }
                for p in records
            }
            api.terminate()
            api.wait(timeout=10)
            run(
                [
                    pg_ctl,
                    "-D",
                    str(data),
                    "-l",
                    str(directory / "postgres.log"),
                    "-m",
                    "fast",
                    "-w",
                    "restart",
                ]
            )
            start_api()
            after = {
                p["product_id"]: {
                    suffix: rest("GET", root + "/" + p["product_id"] + suffix)
                    for suffix in ("", "/systems", "/environments", "/history")
                }
                for p in records
            }
            assert before == after
            report["checks"].append(
                "API process and PostgreSQL fast restart preserve exact records and ordered history"
            )
            report["final_snapshot"] = after
            report["passed"] = True
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)
            if (data / "postmaster.pid").exists():
                run([pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"])
            report["cleanup"] = "owned processes stopped; private data directory removed on exit"
            args.evidence.write_text(json.dumps(report, indent=2) + "\n")
    assert not directory.exists()
    print("Acceptance completed; owned native stack removed", flush=True)


if __name__ == "__main__":
    main()
