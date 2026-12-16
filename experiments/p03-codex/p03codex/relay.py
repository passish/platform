"""Trusted provider relay: the only process of the #93 pilot that reaches a hosted model.

    python -I -m p03codex.relay --backend codex --model MODEL --port-file F \\
        --ledger LEDGER --budget N [--total-cap 20]

It serves one loopback endpoint shaped like ``/v1/chat/completions`` for the unchanged
#85 candidate (``direct`` strategy, prompt B). The candidate stays sandboxed with network
denied except this port. Per request the relay:

1. refuses anything the strict allowlist (``allowlist.py``) does not rebuild byte for byte,
   including any history step that is not a proposal this relay returned for the case;
2. refuses when its own budget or the ledger's total cap is spent, or after the first
   provider failure (no retry, no fallback, no other provider);
3. sends the two fixed texts through the official Pydantic AI ``OpenAICodexModel`` with
   no tools, no output retries, SDK retries 0 and only the standard Codex CLI login, which
   the provider reads itself. This module never opens, prints or passes that login;
4. returns the reply text and token usage, and appends one sanitized line to the ledger:
   index, outcome category, latency, token counts and the served model name. No message
   text, reply text, headers, identifiers or error bodies are written.

One request is served at a time (``HTTPServer`` is single-threaded). One relay process
serves one phase, that is one case, so its record of issued proposals is per case.
"""

import os

for _name, _value in {
    "PYDANTIC_AI_NO_VERSION_CHECK": "1",
    "DO_NOT_TRACK": "1",
    "OTEL_SDK_DISABLED": "true",
    "OTEL_TRACES_EXPORTER": "none",
    "OTEL_METRICS_EXPORTER": "none",
    "OTEL_LOGS_EXPORTER": "none",
    "LOGFIRE_SEND_TO_LOGFIRE": "false",
}.items():
    os.environ[_name] = _value

import argparse  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from collections.abc import Callable  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from http.server import BaseHTTPRequestHandler, HTTPServer  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any, override  # noqa: E402

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p03codex.allowlist import Allowlist, Forward, Issued, Refused  # noqa: E402

LEDGER_SCHEMA = "p03-codex-ledger/1"
TOTAL_CAP = 20
REQUEST_TIMEOUT_S = 55.0

# No SDK or HTTP client logging at any level: nothing can echo a header or a body.
logging.disable(logging.CRITICAL)


@dataclass(frozen=True)
class Reply:
    text: str
    input_tokens: int | None
    output_tokens: int | None
    model_name: str | None


class Unavailable(Exception):  # noqa: N818 - a provider state, not a program error
    """The provider could not serve a request. ``category`` is fixed text only."""

    def __init__(self, category: str) -> None:
        super().__init__(category)
        self.category = category


type Backend = Callable[[Forward], Reply]


# --- Backends ---


def stub_backend(script: list[str]) -> Backend:
    """Offline stand-in: returns scripted replies in order; an empty script is unavailable."""

    def call(forward: Forward) -> Reply:
        del forward
        if not script:
            raise Unavailable("stub_exhausted")
        return Reply(script.pop(0), 10, 3, "stub")

    return call


def classify(error: BaseException) -> str:
    """A fixed category for a provider failure: class and HTTP status only, never a body."""
    from pydantic_ai.exceptions import ModelHTTPError, UnexpectedModelBehavior, UserError  # noqa: PLC0415
    from pydantic_ai.providers.openai_codex import CredentialsRefreshError  # noqa: PLC0415

    if isinstance(error, CredentialsRefreshError):
        return "login_refresh_needed"
    if isinstance(error, ModelHTTPError):
        return f"http_{int(error.status_code)}"
    if isinstance(error, UserError):
        return "provider_unavailable"
    if isinstance(error, UnexpectedModelBehavior):
        return "unexpected_model_behavior"
    name = type(error).__name__.lower()
    if "timeout" in name:
        return "timeout"
    if "connect" in name or "network" in name:
        return "transport"
    return "error_" + type(error).__name__


def codex_provider(**test_only: Any) -> Any:  # noqa: ANN401
    """The official provider on the standard Codex CLI login, with token refresh refused.

    The provider reads the CLI login itself and keeps any refreshed set in memory only;
    refresh tokens are single-use, so a refresh here would leave the CLI's stored login
    stale. Refusing it keeps the user's login untouched: an expired session then fails as
    ``login_refresh_needed`` and the pilot stops instead of signing in again.

    ``test_only`` (fake credentials and a mock transport) is used by the offline library
    test; the pilot passes nothing, so the provider loads the CLI login on its own.
    """
    from pydantic_ai.providers.openai_codex import (  # noqa: PLC0415
        CredentialsRefreshError,
        OpenAICodexProvider,
    )

    class ReadOnlyLoginProvider(OpenAICodexProvider):
        async def _refresh_grant(self, credentials: Any, http_client: Any) -> Any:  # noqa: ANN401
            del credentials, http_client
            raise CredentialsRefreshError("refresh refused by the pilot", "openai-codex")

    return ReadOnlyLoginProvider(**test_only)


def codex_backend(model_name: str, provider: Any = None) -> Backend:  # noqa: ANN401
    """One ``OpenAICodexModel`` request per proposal: no tools, text output, no retries."""
    from pydantic_ai import Agent  # noqa: PLC0415
    from pydantic_ai.models.openai_codex import OpenAICodexModel  # noqa: PLC0415
    from pydantic_ai.usage import UsageLimits  # noqa: PLC0415

    model = OpenAICodexModel(model_name, provider=provider or codex_provider())
    agent = Agent(model, output_type=str, retries=0)
    # Only these settings are sent. The #85 sampling settings (temperature, top_p, top_k,
    # seed, max_tokens) are not forwarded: the Codex profile drops max_tokens, temperature
    # and top_p, and the Responses API has no seed or top_k field.
    settings = {"max_retries": 0, "timeout": REQUEST_TIMEOUT_S}

    def call(forward: Forward) -> Reply:
        try:
            run = agent.run_sync(
                forward.user,
                instructions=forward.instructions,
                model_settings=settings,  # type: ignore[arg-type]
                usage_limits=UsageLimits(request_limit=1),
            )
        except Exception as error:  # noqa: BLE001 - every failure becomes a fixed category
            raise Unavailable(classify(error)) from None
        usage = run.usage
        served = None
        for message in reversed(run.all_messages()):
            served = getattr(message, "model_name", None)
            if served:
                break
        return Reply(run.output, usage.input_tokens, usage.output_tokens, served)

    return call


# --- Ledger and relay state ---


@dataclass
class Ledger:
    """Append-only sanitized record of every hosted attempt, shared by all relay phases."""

    path: Path
    total_cap: int = TOTAL_CAP

    def lines(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(x) for x in self.path.read_text().splitlines() if x]

    def attempts(self) -> int:
        return sum(1 for x in self.lines() if x.get("attempted"))

    def halted(self) -> bool:
        return any(x.get("halt") for x in self.lines())

    def append(self, entry: dict[str, Any]) -> None:
        with self.path.open("a") as out:
            out.write(json.dumps({"schema": LEDGER_SCHEMA, **entry}, sort_keys=True) + "\n")


@dataclass
class Relay:
    allowlist: Allowlist
    backend: Backend
    ledger: Ledger
    budget: int
    phase: str
    used: int = 0
    halted: bool = field(default=False)
    issued: Issued = field(default_factory=list)

    def handle(self, raw: bytes) -> tuple[int, dict[str, Any]]:
        started = time.monotonic()
        entry: dict[str, Any] = {"phase": self.phase, "attempted": False}
        try:
            forward = self.allowlist.check(raw, self.issued)
        except Refused as refusal:
            self.ledger.append(entry | {"outcome": "refused_" + refusal.category})
            return 400, {"error": "refused"}
        entry |= {"product": forward.product, "forward_sha256": forward.digest()}
        if self.halted or self.ledger.halted():
            self.ledger.append(entry | {"outcome": "halted"})
            return 503, {"error": "halted"}
        if self.used >= self.budget or self.ledger.attempts() >= self.ledger.total_cap:
            self.ledger.append(entry | {"outcome": "budget_exhausted"})
            return 503, {"error": "budget"}
        self.used += 1
        entry["attempted"] = True
        try:
            reply = self.backend(forward)
        except Unavailable as error:
            # No retry and no fallback: the first provider failure stops hosted attempts.
            self.halted = True
            latency = round((time.monotonic() - started) * 1000)
            self.ledger.append(
                entry | {"outcome": error.category, "halt": True, "latency_ms": latency}
            )
            return 503, {"error": "unavailable"}
        self.record_issued(forward.product, reply.text)
        self.ledger.append(
            entry
            | {
                "outcome": "ok",
                "latency_ms": round((time.monotonic() - started) * 1000),
                "input_tokens": reply.input_tokens,
                "output_tokens": reply.output_tokens,
                "served_model": reply.model_name,
                "reply_chars": len(reply.text),
            }
        )
        return 200, {
            "choices": [{"message": {"role": "assistant", "content": reply.text}}],
            "usage": {
                "prompt_tokens": reply.input_tokens,
                "completion_tokens": reply.output_tokens,
            },
        }

    def record_issued(self, product: str, text: str) -> None:
        """Remember an action the candidate will accept, as the runner will record it."""
        candidate = self.allowlist.candidate
        task = self.allowlist.tasks[product]
        output = candidate.validate_output(task, candidate.parse_json_object(text))
        if output is not None and "action" in output:
            self.issued.append((output["action"], output["args"]))


def handler(relay: Relay) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/v1/chat/completions":
                self.answer(404, {"error": "path"})
                return
            try:
                length = int(self.headers.get("content-length", "0"))
            except ValueError:
                length = -1
            if not 0 < length <= 64 * 1024:
                relay.ledger.append(
                    {"phase": relay.phase, "attempted": False, "outcome": "refused_length"}
                )
                self.answer(400, {"error": "refused"})
                return
            status, body = relay.handle(self.rfile.read(length))
            self.answer(status, body)

        def answer(self, status: int, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        @override
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            del format, args

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=["codex", "stub"], required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--port-file", type=Path, required=True)
    parser.add_argument("--budget", type=int, required=True)
    parser.add_argument("--total-cap", type=int, default=TOTAL_CAP)
    parser.add_argument("--phase", default="pilot")
    parser.add_argument("--stub-script", type=Path, default=None)
    args = parser.parse_args(argv)
    if not 0 < args.budget <= args.total_cap <= TOTAL_CAP:
        parser.error("budget must be positive and within the total cap of 20")
    if args.backend == "stub":
        script = json.loads(args.stub_script.read_text()) if args.stub_script else []
        backend = stub_backend(list(script))
    else:
        backend = codex_backend(args.model)
    relay = Relay(
        Allowlist(args.model), backend, Ledger(args.ledger, args.total_cap), args.budget, args.phase
    )
    server = HTTPServer(("127.0.0.1", 0), handler(relay))
    args.port_file.write_text(str(server.server_address[1]))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
