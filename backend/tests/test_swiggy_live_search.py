"""Swiggy OAuth, MCP session reuse and live search, against a fake Swiggy server.

No request leaves the test process: httpx.MockTransport answers every call.
"""

import asyncio
import json
from collections.abc import Generator
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from recipe_to_basket.domain.recipes import Ingredient, Recipe
from recipe_to_basket.integrations.swiggy_adapter import parse_search_products
from recipe_to_basket.integrations.swiggy_mcp import SwiggyMCP
from recipe_to_basket.main import app
from recipe_to_basket.persistence import models  # noqa: F401
from recipe_to_basket.persistence.database import Base, get_db

SEARCH_RESULT = {
    "products": [
        {
            "displayName": "Coconut Milk",
            "brand": "Dabur",
            "isAvail": True,
            "variations": [
                {
                    "skuId": "sku-200",
                    "spinId": "spin-200",
                    "displayName": "Dabur Coconut Milk",
                    "quantityDescription": "200 ml",
                    "isInStockAndAvailable": True,
                    "price": {"mrp": 95, "offerPrice": 85},
                },
                {
                    "skuId": "sku-400",
                    "spinId": "spin-400",
                    "quantityDescription": "400 ml",
                    "isInStockAndAvailable": False,
                    "price": {"mrp": 150},
                },
                {"skuId": None, "spinId": "broken"},
            ],
        }
    ]
}


class FakeSwiggy:
    def __init__(self) -> None:
        self.requests: list[tuple[str, dict]] = []
        self.sse = True

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.requests.append((request.url.path, body))
        if request.url.path == "/auth/register":
            return httpx.Response(201, json={"client_id": "client-123"})
        if request.url.path == "/auth/token":
            return httpx.Response(
                200,
                json={
                    "access_token": "access-new",
                    "refresh_token": "refresh-new",
                    "expires_in": 3600,
                },
            )
        assert request.headers["Authorization"].startswith("Bearer ")
        method = body.get("method")
        if method == "initialize":
            return httpx.Response(
                200,
                headers={"mcp-session-id": "session-1"},
                json={"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}},
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        assert request.headers["Mcp-Session-Id"] == "session-1"
        envelope = {
            "jsonrpc": "2.0",
            "id": body["id"],
            "result": {"structuredContent": {"success": True, "data": SEARCH_RESULT}},
        }
        if self.sse:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text=f"event: message\ndata: {json.dumps(envelope)}\n\n",
            )
        return httpx.Response(200, json=envelope)

    def count(self, method: str) -> int:
        return sum(1 for _, body in self.requests if body.get("method") == method)


def connected_client(fake: FakeSwiggy, expires_in_seconds: float = 3600) -> SwiggyMCP:
    import time

    from recipe_to_basket.integrations.swiggy_mcp import OAuthTokens

    client = SwiggyMCP(transport=httpx.MockTransport(fake))
    client._tokens = OAuthTokens(
        access_token="access-old",
        refresh_token="refresh-old",
        expires_at=time.time() + expires_in_seconds,
        client_id="client-123",
    )
    return client


def test_parse_search_products_keeps_only_purchasable_variations() -> None:
    candidates = parse_search_products("coconut milk", SEARCH_RESULT)
    assert [c.retailer_product_id for c in candidates] == ["sku-200", "sku-400"]
    first, second = candidates
    assert first.retailer_variant_id == "spin-200"
    assert (first.pack_quantity, first.pack_unit, first.unit_price) == (Decimal(200), "ml", 85)
    assert first.available and not second.available
    assert second.unit_price == 150  # falls back to MRP when there is no offer price


def test_one_mcp_session_serves_a_whole_search_batch() -> None:
    fake = FakeSwiggy()
    client = connected_client(fake)
    results = asyncio.run(
        client.call_tools([("search_products", {"query": q}) for q in ("a", "b", "c")])
    )
    assert len(results) == 3
    assert fake.count("initialize") == 1
    assert fake.count("tools/call") == 3


def test_plain_json_responses_are_read_too() -> None:
    fake = FakeSwiggy()
    fake.sse = False
    assert asyncio.run(connected_client(fake).call_tool("search_products", {}))["products"]


def test_refresh_sends_the_public_client_id() -> None:
    fake = FakeSwiggy()
    client = connected_client(fake, expires_in_seconds=10)  # inside the 60 s refresh window
    asyncio.run(client.call_tool("search_products", {}))
    path, body = fake.requests[0]
    assert path == "/auth/token"
    assert body == {
        "grant_type": "refresh_token",
        "refresh_token": "refresh-old",
        "client_id": "client-123",
    }
    assert client._tokens.access_token == "access-new"
    assert client._tokens.client_id == "client-123"


def test_oauth_round_trip_keeps_the_registered_client_id() -> None:
    from urllib.parse import parse_qs, urlsplit

    fake = FakeSwiggy()
    client = SwiggyMCP(transport=httpx.MockTransport(fake))
    url = asyncio.run(client.begin_authorization())
    query = parse_qs(urlsplit(url).query)
    assert query["client_id"] == ["client-123"]
    assert query["code_challenge_method"] == ["S256"]
    asyncio.run(client.finish_authorization("code-1", query["state"][0]))
    assert client.connected
    assert client._tokens.client_id == "client-123"


def test_tool_error_text_reaches_the_user() -> None:
    from recipe_to_basket.integrations.swiggy_mcp import SwiggyError

    client = SwiggyMCP()
    with pytest.raises(SwiggyError, match="Address not serviceable"):
        client._tool_data(
            "search_products",
            {
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": "Address not serviceable"}],
                }
            },
        )


@pytest.fixture
def api_client() -> Generator[TestClient, None, None]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def test_live_swiggy_search_runs_through_the_audited_harness(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import recipe_to_basket.main as api
    from recipe_to_basket.persistence.models import ShoppingSessionRow, ToolInvocationRow

    fake = FakeSwiggy()
    monkeypatch.setattr(api, "swiggy_mcp", connected_client(fake))
    recipe = Recipe(
        title="Curry",
        servings=2,
        ingredients=[
            Ingredient(name="coconut milk", quantity=Decimal(400), unit="ml"),
            Ingredient(name="lime", quantity=Decimal(2), unit="piece"),
        ],
        instructions=["Cook"],
    )
    with next(app.dependency_overrides[get_db]()) as db:
        db.add(
            ShoppingSessionRow(
                id="live-1", state="INGREDIENTS_CONFIRMED", recipe=recipe.model_dump(mode="json")
            )
        )
        db.commit()
    api_client.post("/api/v1/sessions/live-1/pantry/check")
    api_client.post("/api/v1/sessions/live-1/retailer", json={"retailer": "swiggy_instamart"})
    response = api_client.post(
        "/api/v1/sessions/live-1/products/search", json={"address_id": "address-9"}
    )
    assert response.status_code == 200
    groups = response.json()
    assert [g["ingredient_name"] for g in groups] == ["coconut milk", "lime"]
    assert groups[0]["candidates"][0]["retailer_product_id"] == "sku-200"  # in stock ranks first
    assert fake.count("initialize") == 1  # both ingredients in one session
    calls = [
        body["params"]["arguments"]
        for _, body in fake.requests
        if body.get("method") == "tools/call"
    ]
    assert calls == [
        {"query": "coconut milk", "addressId": "address-9"},
        {"query": "lime", "addressId": "address-9"},
    ]
    with next(app.dependency_overrides[get_db]()) as db:
        names = [
            row.tool_name
            for row in db.query(ToolInvocationRow)
            .filter_by(session_id="live-1")
            .order_by(ToolInvocationRow.id)
        ]
        assert db.get(ShoppingSessionRow, "live-1").retailer_address_id == "address-9"
    assert names[-1] == "retailer_search_products"
