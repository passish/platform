import asyncio

import httpx
import pytest
from passish_api.main import create_app
from passish_client import get_health


async def asgi_get(path: str) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://testserver"
    ) as client:
        return await client.get(path)


def test_http_liveness_and_openapi_contract():
    async def verify():
        response = await asgi_get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert (await asgi_get("/missing")).status_code == 404
        contract = (await asgi_get("/openapi.json")).json()
        assert contract["paths"]["/healthz"]["get"]["operationId"] == "getHealth"
        assert "/missions" not in contract["paths"]

    asyncio.run(verify())


def test_python_client_against_actual_api_adapter():
    def bridge(request):
        response = asyncio.run(asgi_get(request.url.path))
        return httpx.Response(
            response.status_code, content=response.content, headers=response.headers
        )

    with httpx.Client(
        base_url="http://testserver",
        transport=httpx.MockTransport(bridge),
    ) as client:
        assert get_health(client) == "ok"


@pytest.mark.parametrize("body", [None, {}, {"status": "failed"}])
def test_python_client_rejects_malformed_success(body):
    with (
        httpx.Client(
            base_url="https://example.invalid",
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)),
        ) as client,
        pytest.raises(ValueError),
    ):
        get_health(client)


def test_python_client_preserves_transport_failure():
    with (
        httpx.Client(
            base_url="https://example.invalid",
            transport=httpx.MockTransport(lambda request: httpx.Response(503)),
        ) as client,
        pytest.raises(httpx.HTTPStatusError),
    ):
        get_health(client)
