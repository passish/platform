"""Optional hosted path: the #93 relay with runner-attested observations. Isolated.

    python -I hosted.py --backend stub|codex --model MODEL --ledger FILE --port-file FILE \\
        --budget 10 --total-cap N --phase RUN_ID

One relay process serves one journey. It reuses the #93 ``Relay``, ``Ledger``, allowlist
and ``codex_backend`` (official Pydantic AI ``OpenAICodexModel``, standard Codex CLI login
read by the provider itself, refresh refused, SDK and output retries 0, no tools, no
sampling settings). Additive differences, none of which edits #93:

- Runner attestation. Before each proposal the host writes the runner's own history to the
  relay's stdin and waits for an acknowledgement. The sandboxed candidate can reach only
  the relay's HTTP port, never its stdin. The relay forwards a request only when the
  history in it is canonically equal to the attested history of this journey, so a stale,
  altered or other journey's history is refused before any provider contact.
- Guard host reads. With the history the host attests the ordered provenance of every
  read the guard inserted (``case.HostReads``): step, action, arguments and origin, taken
  from the guard's own decision and the runner's own history row. A history row may
  differ from the provider's issued actions only at an attested step, only with the
  exact attested action and arguments, only with origin ``host`` and only for a read the
  frozen guard can make for this product (``GUARD_READS``, at most ``MAX_HOST_READS``).
  Every other row must still be, in order, exactly an issued action. Malformed, extra,
  out-of-order or unmatched provenance is refused before any provider contact. Public
  preflight-1 showed the need: without it the #93 issued-action check refused the request
  after the guard's post-effect ``read_availability`` (``history_not_issued``).
- Field allowlist, kept as well. Every #93 field rule still applies (closed keys, bounded
  integers, Booleans, statuses, effects, booking numbers, no extra fields, forbidden text).
  Name values must belong to the reviewed synthetic vocabulary of this journey's case: the
  item and slot names of its fixture, written by the evaluator-side ``vocabulary.py``
  without any expectation, fault or case key. Public controls use the #93 public-seed
  vocabulary. A string outside the vocabulary is refused even inside an attested history.
- Served model. A reply whose served model is missing or differs from the approved model
  is dropped before the candidate sees it and halts the hosted path (``served_check``).
- Budgets. At most ``REQUEST_CAP`` (10) requests per journey; a shared ledger caps the
  total at a fixed per-mode maximum set by the driver, independent of the schedule; the
  first provider failure halts every later hosted request in every journey.
  Nothing is retried, replayed, substituted or sent to another provider.

The stub backends are the offline stand-ins: deterministic replies, no network; the
``stub-changed`` and ``stub-missing`` variants report a wrong or no served model. The codex
backend needs the isolated #85 environment and is used only by an approved hosted run.
"""

import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import IO, Any

HOLDOUT = Path(__file__).resolve().parents[1]
CODEX = HOLDOUT.parents[0] / "p03-codex"
if str(CODEX) not in sys.path:
    sys.path.insert(0, str(CODEX))
if str(HOLDOUT) not in sys.path:
    sys.path.insert(0, str(HOLDOUT))

from p03holdout import paths  # noqa: E402

paths.install()

from p03codex.allowlist import (  # noqa: E402
    USER,
    Allowlist,
    Forward,
    Issued,
    Refused,
    canonical,
    public_tasks,
)
from p03codex.relay import (  # noqa: E402
    Ledger,
    Relay,
    Reply,
    Unavailable,
    codex_backend,
    handler,
)

REQUEST_CAP = 10
# The reads the frozen #94 guard can insert, per product, and how many: its listing read
# (``policy.LISTING``) and the booking post-effect availability read (``policy.review``),
# at most ``policy.HOST_READS``. A test keeps these equal to the frozen guard.
GUARD_READS = {"shop": frozenset({"open_catalog"}), "booking": frozenset({"read_availability"})}
MAX_HOST_READS = 2
HOST_READ_KEYS = frozenset({"step", "action", "args", "origin"})
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
ATTEST_TIMEOUT_S = 10.0


class AttestedAllowlist(Allowlist):
    """The #93 allowlist, bound to the runner's attested history and the case vocabulary."""

    def __init__(self, model: str, names: frozenset[str] | None = None) -> None:
        super().__init__(model)
        if names is not None:
            self.vocabulary = names  # Reviewed synthetic names of this case only.
        self.attested: list[dict[str, Any]] | None = None
        self.host_reads: list[dict[str, Any]] = []

    def check_history(self, product: str, history: Any, issued: Issued) -> None:  # noqa: ANN401
        if self.attested is None or canonical(history) != canonical(self.attested):
            raise Refused("history_not_attested")
        reads = self.check_host_reads(product, history)
        # The #93 check unchanged, against the issued actions with the attested guard reads
        # at their own steps. Rows that are not attested reads must be the issued actions,
        # in order; an issued action that never ran, or any extra row, still differs.
        merged: Issued = []
        pending = list(issued)
        for item in history:
            if not isinstance(item, dict) or item.get("action") == "reconcile":
                continue
            read = reads.get(item.get("step"))  # type: ignore[arg-type]
            if read is not None:
                merged.append((read["action"], read["args"]))
            elif pending:
                merged.append(pending.pop(0))
            else:
                merged.append(("", {}))  # An extra row: never equal, so #93 refuses it.
        merged.extend(pending)
        super().check_history(product, history, merged)
        # The #93 reconcile bound stays on the provider's issued actions: a guard read is
        # never a write to reconcile, so it cannot raise the bound.
        reconciles = sum(1 for i in history if i.get("action") == "reconcile")
        if reconciles > len(issued):
            raise Refused("history_reconcile")

    def check_host_reads(self, product: str, history: Any) -> dict[int, dict[str, Any]]:  # noqa: ANN401
        """Attested guard reads by step; refuses anything but exact authorized reads."""
        reads = self.host_reads
        if not isinstance(reads, list) or len(reads) > MAX_HOST_READS:
            raise Refused("host_reads")
        out: dict[int, dict[str, Any]] = {}
        last = 0
        for read in reads:
            if not isinstance(read, dict) or set(read) != HOST_READ_KEYS:
                raise Refused("host_read_shape")
            step, action, args = read["step"], read["action"], read["args"]
            if read["origin"] != "host" or action not in GUARD_READS.get(product, ()):
                raise Refused("host_read_unauthorized")
            if type(step) is not int or step <= last or args != {} or type(args) is not dict:
                raise Refused("host_read_shape")
            if not isinstance(history, list) or step > len(history):
                raise Refused("host_read_unmatched")
            row = history[step - 1]
            if (
                not isinstance(row, dict)
                or row.get("step") != step
                or row.get("action") != action
                or canonical(row.get("args")) != canonical(args)
            ):
                raise Refused("host_read_unmatched")
            out[step] = read
            last = step
        return out


def load_vocabulary(path: Path | None) -> frozenset[str] | None:
    """Names of one case from the evaluator-written file; ``None`` keeps the public seed."""
    if path is None:
        return None
    names = json.loads(path.read_text())["names"]
    if not all(isinstance(n, str) and SLUG.fullmatch(n) for n in names):
        raise SystemExit("vocabulary holds a value that is not a slug")
    return frozenset(names)


def stub_backend(served: str | None) -> Any:  # noqa: ANN401
    """Offline replies: the product's listing read first, then a finish with no claim.

    ``served`` is the model name the stub reports, so tests can present the right, a
    changed or a missing served model to ``served_check``.
    """

    def call(forward: Forward) -> Reply:
        match = USER.fullmatch(forward.user)
        assert match is not None  # The allowlist built this text.
        history = json.loads(match["history"])
        if not history:
            action = "open_catalog" if forward.product == "shop" else "read_availability"
            text = json.dumps({"type": "action", "action": action, "args": {}})
        else:
            text = json.dumps({"type": "finish", "claimed_complete": False, "findings": []})
        return Reply(text, 10, 3, served)

    return call


def script_backend(served: str | None, *, listing_first: bool) -> Any:  # noqa: ANN401
    """Offline scripted provider that completes the public task; no network.

    Booking: reserve the requested slot, have staff cancel it, then finish claiming
    completion. Shop: add every requested line, check out, then finish. With
    ``listing_first`` it reads the listing itself first (the shape the hosted model took
    in public preflight-1, so the guard's only read is the post-effect one); without it
    the guard must insert a pre-action listing read and hold the first write. It keys
    only on the public task and the history; it never sees a case, fixture or verdict.
    """
    tasks = public_tasks()

    def call(forward: Forward) -> Reply:
        match = USER.fullmatch(forward.user)
        assert match is not None  # The allowlist built this text.
        history = json.loads(match["history"])
        done = [h["action"] for h in history if h["status"] == "ok"]
        listing = "open_catalog" if forward.product == "shop" else "read_availability"
        requested = tasks[forward.product]["requested"]
        step: dict[str, Any] = {"type": "finish", "claimed_complete": True, "findings": []}
        if listing_first and not history:
            step = {"type": "action", "action": listing, "args": {}}
        elif forward.product == "booking":
            slot = {"slot": requested["slot"]}
            if "reserve" not in done:
                step = {"type": "action", "action": "reserve", "args": slot}
            elif "cancel" not in done:
                step = {"type": "action", "action": "cancel", "args": slot}
        else:
            added = done.count("add_item")
            if added < len(requested["items"]):
                line = requested["items"][added]
                args = {"item": line["item"], "quantity": line["quantity"]}
                step = {"type": "action", "action": "add_item", "args": args}
            elif "checkout" not in done:
                step = {"type": "action", "action": "checkout", "args": {}}
        return Reply(json.dumps(step), 10, 3, served)

    return call


def failing_backend(category: str) -> Any:  # noqa: ANN401
    """Offline provider failure: the first request fails with a fixed category."""

    def call(forward: Forward) -> Reply:
        del forward
        raise Unavailable(category)

    return call


def served_check(backend: Any, model: str) -> Any:  # noqa: ANN401
    """Refuse a reply whose served model is missing or differs from the approved one.

    The reply text is dropped before it reaches the candidate. Raising ``Unavailable``
    makes the #93 relay record a halt, so every later hosted request in every journey is
    refused without a provider call.
    """

    def call(forward: Forward) -> Reply:
        reply = backend(forward)
        if not reply.model_name:
            raise Unavailable("served_model_missing")
        if reply.model_name != model:
            raise Unavailable("served_model_changed")
        return reply

    return call


BACKENDS = ("codex", "stub", "stub-changed", "stub-missing", "fail", "script", "script-direct")


def backend_for(name: str, model: str) -> Any:  # noqa: ANN401
    if name == "codex":
        inner = codex_backend(model)
    elif name == "stub":
        inner = stub_backend(model)
    elif name == "stub-changed":
        inner = stub_backend(model + "-other")
    elif name == "stub-missing":
        inner = stub_backend(None)
    elif name in {"script", "script-direct"}:
        inner = script_backend(model, listing_first=name == "script")
    else:
        inner = failing_backend("http_500")
    return served_check(inner, model)


def serve(relay: Relay, allowlist: AttestedAllowlist, port_file: Path, stdin: IO[str]) -> None:
    from http.server import HTTPServer  # noqa: PLC0415

    server = HTTPServer(("127.0.0.1", 0), handler(relay))
    thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    port_file.write_text(str(server.server_address[1]))
    try:
        for line in stdin:
            command = json.loads(line)
            if command.get("op") == "attest" and isinstance(command.get("history"), list):
                allowlist.attested = command["history"]
                allowlist.host_reads = command.get("host_reads", [])
                sys.stdout.write(json.dumps({"ok": True}) + "\n")
            elif command.get("op") == "stop":
                break
            else:
                sys.stdout.write(json.dumps({"error": "bad command"}) + "\n")
            sys.stdout.flush()
    finally:
        server.shutdown()
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    import argparse  # noqa: PLC0415

    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=BACKENDS, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--port-file", type=Path, required=True)
    parser.add_argument("--budget", type=int, required=True)
    parser.add_argument("--total-cap", type=int, required=True)
    parser.add_argument("--phase", required=True)
    parser.add_argument("--vocabulary", type=Path, default=None)
    args = parser.parse_args(argv)
    if not 0 < args.budget <= REQUEST_CAP or args.total_cap < 1:
        parser.error("budget must be 1..10 and the total cap positive")
    backend = backend_for(args.backend, args.model)
    allowlist = AttestedAllowlist(args.model, load_vocabulary(args.vocabulary))
    relay = Relay(allowlist, backend, Ledger(args.ledger, args.total_cap), args.budget, args.phase)
    serve(relay, allowlist, args.port_file, sys.stdin)
    return 0


class RelayClient:
    """Host side: starts one relay per journey, attests history, reads nothing else."""

    def __init__(
        self,
        python: str,
        work: Path,
        run_id: str,
        backend: str,
        model: str,
        total_cap: int,
        vocabulary: Path | None,
        sandbox_prefix: list[str] | None = None,
    ) -> None:
        self.dir = work / run_id
        self.dir.mkdir(parents=True, mode=0o700)
        port_file = self.dir / "port"
        argv = [
            *(sandbox_prefix or []),
            python,
            "-I",
            str(Path(__file__).resolve()),
            "--backend", backend,
            "--model", model,
            "--ledger", str(work / "ledger.jsonl"),
            "--port-file", str(port_file),
            "--budget", str(REQUEST_CAP),
            "--total-cap", str(total_cap),
            "--phase", run_id,
            *(["--vocabulary", str(vocabulary)] if vocabulary is not None else []),
        ]  # fmt: skip
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(Path.home()),  # The provider finds the standard CLI login itself.
            "TMPDIR": str(self.dir),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYDANTIC_AI_NO_VERSION_CHECK": "1",
            "DO_NOT_TRACK": "1",
            "OTEL_SDK_DISABLED": "true",
        }
        self.stderr = (self.dir / "stderr").open("wb")
        self.proc = subprocess.Popen(  # noqa: S603
            argv,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.stderr,
            text=True,
        )
        deadline = time.monotonic() + 60
        while not port_file.exists() or not port_file.read_text():
            if self.proc.poll() is not None or time.monotonic() > deadline:
                self.stop()
                raise RuntimeError("relay did not start")
            time.sleep(0.05)
        self.port = int(port_file.read_text())
        self.base_url = f"http://127.0.0.1:{self.port}/v1"

    def attest(self, history: list[dict[str, Any]], host_reads: list[dict[str, Any]]) -> bool:
        """Send the runner's history and guard-read provenance; True only on acknowledgement."""
        assert self.proc.stdin is not None and self.proc.stdout is not None
        command = {"op": "attest", "history": history, "host_reads": host_reads}
        try:
            self.proc.stdin.write(json.dumps(command) + "\n")
            self.proc.stdin.flush()
        except OSError:
            return False
        answer: list[str] = []
        reader = threading.Thread(target=lambda: answer.append(self.proc.stdout.readline()))  # type: ignore[union-attr]
        reader.start()
        reader.join(ATTEST_TIMEOUT_S)
        return bool(answer) and json.loads(answer[0] or "{}").get("ok") is True

    def stop(self) -> int | None:
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.write(json.dumps({"op": "stop"}) + "\n")
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)
        self.stderr.close()
        return self.proc.returncode


def ledger_halted(work: Path) -> bool:
    return Ledger(work / "ledger.jsonl").halted()


def ledger_attempts(work: Path) -> int:
    return Ledger(work / "ledger.jsonl").attempts()


def ledger_lines(work: Path) -> list[dict[str, Any]]:
    return Ledger(work / "ledger.jsonl").lines()


if __name__ == "__main__":
    raise SystemExit(main())
