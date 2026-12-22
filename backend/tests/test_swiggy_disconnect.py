"""Signing out of Swiggy: tokens are dropped at once; revocation only where Swiggy offers it."""

import asyncio
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from recipe_to_basket.integrations.swiggy_mcp import BASE_URL, OAuthTokens, SwiggyMCP
from recipe_to_basket.main import app


def _client(handler) -> SwiggyMCP:
    client = SwiggyMCP(transport=httpx.MockTransport(handler))
    client._tokens = OAuthTokens(
        access_token="a", refresh_token="r", expires_at=time.time() + 3600, client_id="c"
    )
    return client


def test_disconnect_revokes_where_swiggy_lists_a_revocation_endpoint() -> None:
    posted: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("oauth-authorization-server"):
            return httpx.Response(200, json={"revocation_endpoint": f"{BASE_URL}/auth/revoke"})
        posted.append(dict(httpx.QueryParams(request.content.decode())))
        return httpx.Response(200)

    client = _client(handler)
    assert asyncio.run(client.disconnect()) is True
    assert not client.connected
    assert {p["token_type_hint"] for p in posted} == {"refresh_token", "access_token"}


def test_disconnect_still_signs_out_when_swiggy_offers_no_revocation() -> None:
    client = _client(lambda request: httpx.Response(404))
    assert asyncio.run(client.disconnect()) is False
    assert not client.connected
    broken = _client(lambda request: (_ for _ in ()).throw(httpx.ConnectError("down")))
    assert asyncio.run(broken.disconnect()) is False and not broken.connected


def test_disconnect_route(monkeypatch: pytest.MonkeyPatch) -> None:
    import recipe_to_basket.main as api

    client = _client(lambda request: httpx.Response(404))
    monkeypatch.setattr(api, "swiggy_mcp", client)
    with TestClient(app) as http:
        assert http.get("/api/v1/retailers/swiggy/status").json() == {"connected": True}
        out = http.post("/api/v1/retailers/swiggy/disconnect")
        assert out.status_code == 200
        assert out.json()["connected"] is False and out.json()["revoked"] is False
        assert "no longer holds your sign-in" in out.json()["message"]
        assert http.get("/api/v1/retailers/swiggy/status").json() == {"connected": False}
