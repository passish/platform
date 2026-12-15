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
    UNKNOWN = "unknown"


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

    def submit(self, product: str, operation_key: str, payload: dict[str, object]) -> SubmitResult:
        body = json.dumps({"operation_key": operation_key, **payload}).encode()
        request = urllib.request.Request(
            self._url(product),
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", "X-Worker": self._worker},
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                data = json.load(response)
                return SubmitResult(SubmitOutcome.COMMITTED, int(data["effect_id"]))
        except urllib.error.HTTPError as error:
            # Only an explicit pre-commit rejection is authoritative absence.
            if error.code == 503 and error.headers.get("X-Outcome") == "rejected":
                return SubmitResult(SubmitOutcome.REJECTED, detail="target rejected")
            return SubmitResult(SubmitOutcome.UNKNOWN, detail=f"http {error.code}")
        except (OSError, ValueError, KeyError) as error:
            return SubmitResult(SubmitOutcome.UNKNOWN, detail=type(error).__name__)

    def lookup(self, product: str, operation_key: str) -> tuple[bool | None, int | None]:
        """Return (found, first effect id); found is None when the lookup is inconclusive."""
        request = urllib.request.Request(
            self._url(product, {"operation_key": operation_key}),
            headers={"X-Worker": self._worker},
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                data = json.load(response)
        except (OSError, ValueError):
            return None, None
        ids = [int(i) for i in data.get("effect_ids", [])]
        return (bool(ids), ids[0] if ids else None)
