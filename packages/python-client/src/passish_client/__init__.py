"""Apache-2.0 client. Never import the platform core."""

from typing import Literal

import httpx


def get_health(client: httpx.Client) -> Literal["ok"]:
    """Use a caller-owned client with base_url, timeout and transport policies."""
    response = client.get("/healthz")
    response.raise_for_status()
    if response.json() != {"status": "ok"}:
        raise ValueError("Invalid health response")
    return "ok"
