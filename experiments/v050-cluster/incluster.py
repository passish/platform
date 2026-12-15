"""Source of the in-cluster synthetic target and Job worker for the #50 cluster trial.

Both run on the staged official Python image with the standard library only. The target
keeps its own records as JSON lines on an emptyDir volume under a file lock; nothing in
the platform reads them. The worker is what ``KubernetesJobEngine`` runs per attempt: it
looks the stable operation key up and submits at most once, then reports a v1 result in
its termination message. It cannot record the platform's submission intent, because no
worker transport exists (reported to #50).
"""

TARGET = r'''
import fcntl, json, os, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

DATA = "/data"


def locked(fn):
    with open(DATA + "/lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            return fn()
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def rows(name):
    path = f"{DATA}/{name}.jsonl"
    if not os.path.exists(path):
        return []
    with open(path) as handle:
        return [json.loads(line) for line in handle if line.strip()]


def append(name, row):
    with open(f"{DATA}/{name}.jsonl", "a") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def mine(row, req):
    return all(row[k] == req[k] for k in ("organization_id", "product_id", "operation_key"))


def scoped(req):
    return {k: req[k] for k in ("organization_id", "product_id", "operation_key")}


def found(req):
    return any(mine(e, req) for e in rows("effects"))


def submit(req):
    def body():
        scope = scoped(req)
        task = req["operation_key"].rsplit(":", 1)[-1]
        append("submissions", {**scope, "task": task, "generation": req["generation"]})
        fencing = req["product_kind"] == "shop"
        if fencing:
            fences = [f for f in rows("fences") if mine(f, req)]
            if fences and max(f["through"] for f in fences) >= req["generation"]:
                return {"committed": False, "reason": "fenced"}
            if found(req):
                return {"committed": False, "reason": "duplicate"}
        # The release's records, computed outside the cluster from the reference model.
        with open("/app/records.json") as handle:
            kind, detail = json.load(handle)[("shop:" if fencing else "booking:") + task]
        effect = {"kind": kind, "generation": req["generation"], "detail": detail}
        append("effects", {**scope, **effect})
        return {"committed": True}
    return locked(body)


def reconcile(req):
    def body():
        fenced = None
        if req["product_kind"] == "shop":
            append("fences", scoped(req) | {"through": req["generation"]})
            fenced = req["generation"]
        present = found(req)
        seen = {"generation": req["generation"], "found": present, "fenced_through": fenced}
        append("lookups", scoped(req) | seen)
        return {"found": present, "fenced_through": fenced}
    return locked(body)


def armed(req):
    """One-shot pause rule ``<phase>:<task>``; the matching attempt records its pause."""

    def body():
        path = DATA + "/armed"
        task = req["operation_key"].rsplit(":", 1)[-1]
        if os.path.exists(path) and open(path).read().strip() == req["phase"] + ":" + task:
            os.remove(path)
            keys = ("operation_key", "generation", "phase")
            append("pauses", {k: req[k] for k in keys})
            return {"pause": True}
        return {"pause": False}
    return locked(body)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, value, code=200):
        data = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/health":
            return self.reply({"ok": True})
        if url.path == "/lookup":
            req = {k: v[0] for k, v in parse_qs(url.query).items()}
            return self.reply({"found": locked(lambda: found(req))})
        if url.path == "/resumed":
            return self.reply({"resumed": os.path.exists(DATA + "/resume")})
        self.reply({"error": "unknown"}, 404)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        routes = {"/submit": submit, "/armed": armed}
        if self.path in routes:
            return self.reply(routes[self.path](req))
        self.reply({"error": "unknown"}, 404)


if __name__ == "__main__":
    command = sys.argv[1]
    if command == "serve":
        ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
    elif command == "reconcile":
        print(json.dumps(reconcile(json.loads(sys.argv[2]))))
    elif command == "arm":
        locked(lambda: open(DATA + "/armed", "w").write(sys.argv[2]))
        print("{}")
    elif command == "resume":
        locked(lambda: open(DATA + "/resume", "w").write("1"))
        print("{}")
    elif command == "dump":
        names = ("submissions", "effects", "lookups", "fences", "pauses")
        print(json.dumps({n: rows(n) for n in names}))
'''

WORKER = r"""
import json, os, time, urllib.parse, urllib.request

attempt = json.loads(os.environ["PASSISH_ATTEMPT"])
kinds = KINDS
base = TARGET_URL


def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    request = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())


req = {
    "organization_id": attempt["organization_id"],
    "product_id": attempt["product_id"],
    "operation_key": attempt["operation_key"],
    "generation": attempt["generation"],
    "product_kind": kinds[attempt["product_id"]],
}
keys = ("organization_id", "product_id", "operation_key")
query = urllib.parse.urlencode({k: req[k] for k in keys})
outcome, detail = "succeeded", "attached"
try:
    if not call("GET", "/lookup?" + query)["found"]:
        if call("POST", "/armed", {**req, "phase": "before"})["pause"]:
            # Paused between lookup and submit; resumes only when the trial says so.
            for _ in range(450):
                if call("GET", "/resumed")["resumed"]:
                    break
                time.sleep(2)
        answer = call("POST", "/submit", req)
        if answer["committed"]:
            outcome, detail = "succeeded", "submitted"
        else:
            outcome, detail = "effect_unknown", answer["reason"]
        if answer["committed"] and call("POST", "/armed", {**req, "phase": "after"})["pause"]:
            time.sleep(900)  # Paused after the commit: the trial deletes this pod here.
except Exception as error:
    outcome, detail = "effect_unknown", type(error).__name__
result = {
    "schema_version": 1,
    "instance_id": attempt["instance_id"],
    "operation_key": attempt["operation_key"],
    "generation": attempt["generation"],
    "outcome": outcome,
    "detail": detail,
}
with open("/dev/termination-log", "w") as handle:
    handle.write(json.dumps(result))
"""

PROBE = r"""
import sys, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1] + "/health", timeout=4) as response:
        print("reachable" if response.status == 200 else "error")
except Exception as error:
    print("unreachable:" + type(error).__name__)
"""
