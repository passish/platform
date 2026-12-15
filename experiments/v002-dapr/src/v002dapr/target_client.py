"""HTTP adapter for the independent synthetic target service."""

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from enum import StrEnum

TIMEOUT_SECONDS = 5.0


class SubmitOutcome(StrEnum):
    COMMITTED = "committed"
    REJECTED = "rejected"
    FENCED = "fenced"  # refused before commit: a newer holder owns the operation
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Lookup:
    found: bool | None  # None: inconclusive (unavailable, timeout, malformed)
    effect_id: int | None = None
    fenced: bool = False  # the target registered our fencing token before reading


@dataclass(frozen=True)
class SubmitResult:
    outcome: SubmitOutcome
    effect_id: int | None = None
    detail: str = ""


class TargetClient:
    def __init__(self, base_url: str, worker: str) -> None:
        self._base = base_url.rstrip("/")
        self._worker = worker

    def _url(self, product: str, query: dict[str, str] | None = None) -> str:
        url = f"{self._base}/{urllib.parse.quote(product)}/effects"
        return f"{url}?{urllib.parse.urlencode(query)}" if query else url

    def submit(
        self, product: str, operation_key: str, payload: dict[str, object], fence: int | None = None
    ) -> SubmitResult:
        body = json.dumps({"operation_key": operation_key, **payload}).encode()
        headers = {"Content-Type": "application/json", "X-Worker": self._worker}
        if fence is not None:
            headers["X-Fence"] = str(fence)
        request = urllib.request.Request(
            self._url(product), data=body, method="POST", headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                data = json.load(response)
                return SubmitResult(SubmitOutcome.COMMITTED, int(data["effect_id"]))
        except urllib.error.HTTPError as error:
            # Only an explicit pre-commit rejection is authoritative absence.
            if error.code == 503 and error.headers.get("X-Outcome") == "rejected":
                return SubmitResult(SubmitOutcome.REJECTED, detail="target rejected")
            if error.code == 409 and error.headers.get("X-Outcome") == "fenced":
                return SubmitResult(SubmitOutcome.FENCED, detail="stale fencing token")
            return SubmitResult(SubmitOutcome.UNKNOWN, detail=f"http {error.code}")
        except (OSError, ValueError, KeyError) as error:
            return SubmitResult(SubmitOutcome.UNKNOWN, detail=type(error).__name__)

    def lookup(self, product: str, operation_key: str, fence: int | None = None) -> Lookup:
        """Look an operation up; never infer absence from an error or timeout."""
        headers = {"X-Worker": self._worker}
        if fence is not None:
            headers["X-Fence"] = str(fence)
        request = urllib.request.Request(
            self._url(product, {"operation_key": operation_key}), headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                data = json.load(response)
            ids = [int(i) for i in data["effect_ids"]]
        except (OSError, ValueError, KeyError, TypeError):
            return Lookup(None)
        return Lookup(bool(ids), ids[0] if ids else None, bool(data.get("fenced")))
