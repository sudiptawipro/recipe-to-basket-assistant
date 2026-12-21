"""Whole side-panel flow against a real, migrated PostgreSQL database.

The other API tests use in-memory SQLite. This one runs only when TEST_DATABASE_URL points
at a Postgres database that `alembic upgrade head` has already migrated (CI does this with
the same postgres:16 image as compose.yaml). It uses its own session id and removes what it
wrote, so it is safe to point at a local development database.
"""

import os
from collections.abc import Generator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

from recipe_to_basket.domain.recipes import Recipe
from recipe_to_basket.main import app
from recipe_to_basket.persistence.database import get_db
from recipe_to_basket.persistence.models import (
    PantryItemRow,
    ShoppingSessionRow,
    ToolInvocationRow,
)
from recipe_to_basket.services.recipe_extraction import parse_jsonld_recipe

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL.startswith("postgresql"),
    reason="set TEST_DATABASE_URL to a migrated Postgres database to run",
)

RECIPE_PAGE = """<script type="application/ld+json">{"@type":"Recipe","name":"Green curry",
  "recipeYield":"4","recipeIngredient":["400 ml coconut milk","2 tomato","1 tbsp olive oil",
  "1 tsp salt"],"recipeInstructions":[{"@type":"HowToStep","text":"Cook."}]}</script>"""


@pytest.fixture
def pg_client(monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    import recipe_to_basket.main as api

    engine = create_engine(DATABASE_URL)

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as db:
            yield db

    async def fake_extract(url: str) -> Recipe:
        return parse_jsonld_recipe(RECIPE_PAGE, url)

    monkeypatch.setattr(api, "extract_recipe", fake_extract)
    app.dependency_overrides[get_db] = override_db
    created: dict[str, object] = {"sessions": [], "pantry": []}
    with TestClient(app) as client:
        client.created = created  # type: ignore[attr-defined]
        yield client
    app.dependency_overrides.clear()
    with Session(engine) as db:
        db.execute(delete(PantryItemRow).where(PantryItemRow.id.in_(created["pantry"])))
        db.execute(delete(ShoppingSessionRow).where(ShoppingSessionRow.id.in_(created["sessions"])))
        db.commit()
    engine.dispose()


def test_full_flow_on_postgres(pg_client: TestClient) -> None:
    client = pg_client
    marker = f"coconut milk {uuid4().hex[:6]}"  # keeps this run's pantry row apart

    session = client.post(
        "/api/v1/sessions", json={"recipe_url": "https://recipes.example/curry", "servings": 4}
    )
    assert session.status_code == 201
    session_id = session.json()["session_id"]
    client.created["sessions"].append(session_id)  # type: ignore[attr-defined]

    recipe = session.json()["recipe"]
    confirmed = client.post(
        f"/api/v1/sessions/{session_id}/recipe/confirm", json={"recipe": recipe}
    )
    assert confirmed.status_code == 200

    pantry = client.post("/api/v1/pantry", json={"name": marker, "quantity": "50", "unit": "ml"})
    assert pantry.status_code == 201
    client.created["pantry"].append(pantry.json()["id"])  # type: ignore[attr-defined]
    saved = client.put(
        f"/api/v1/pantry/{pantry.json()['id']}",
        json={"name": marker, "quantity": "75", "unit": "ml"},
    )
    assert saved.status_code == 200

    missing = client.post(f"/api/v1/sessions/{session_id}/pantry/check")
    assert missing.status_code == 200
    assert {item["name"] for item in missing.json()} == {
        "coconut milk",
        "tomato",
        "olive oil",
        "salt",
    }

    retailer = client.post(f"/api/v1/sessions/{session_id}/retailer", json={"retailer": "zepto"})
    assert retailer.status_code == 200
    first = client.post(f"/api/v1/sessions/{session_id}/products/search")
    results = client.post(f"/api/v1/sessions/{session_id}/products/search")
    assert first.status_code == results.status_code == 200
    assert results.json() == first.json()
    selections = [
        {"retailer_product_id": item["candidates"][0]["retailer_product_id"], "quantity": 1}
        for item in results.json()
        if item["candidates"]
    ]
    assert len(selections) == 3  # coconut milk, tomato, olive oil; no salt in the mock catalogue

    preview = client.post(
        f"/api/v1/sessions/{session_id}/cart/preview", json={"selections": selections}
    )
    assert preview.status_code == 200
    approved = client.post(
        f"/api/v1/sessions/{session_id}/cart/approve",
        json={"selections": selections, "approved": True},
    )
    assert approved.status_code == 200
    cart = client.get(f"/api/v1/sessions/{session_id}/cart")
    assert cart.status_code == 200

    order = client.post(
        f"/api/v1/sessions/{session_id}/order/approve",
        json={
            "cart_version": cart.json()["cart_version"],
            "payable_amount": cart.json()["payable_amount"],
            "delivery_address": "12 Test Road, Bengaluru",
            "approved": True,
        },
    )
    assert order.status_code == 200
    assert order.json()["status"] == "ORDER_CONFIRMED"
    status = client.get(f"/api/v1/orders/{order.json()['order_id']}")
    assert status.status_code == 200
    assert client.get(f"/api/v1/sessions/{session_id}").json()["state"] == "ORDER_CONFIRMED"

    # Reading the cart after the order is not allowed. The refused tool call is still
    # recorded, although this request never commits: the audit has its own session.
    late = client.get(f"/api/v1/sessions/{session_id}/cart")
    assert late.status_code == 409

    engine = create_engine(DATABASE_URL)
    with Session(engine) as db:
        rows = db.scalars(
            select(ToolInvocationRow)
            .where(ToolInvocationRow.session_id == session_id)
            .order_by(ToolInvocationRow.id)
        ).all()
    engine.dispose()
    assert [(row.tool_name, row.status) for row in rows] == [
        ("calculate_missing_ingredients", "succeeded"),  # pantry check
        ("calculate_missing_ingredients", "succeeded"),  # first search
        ("retailer_search_products", "succeeded"),
        ("calculate_missing_ingredients", "succeeded"),  # repeated search
        ("retailer_search_products", "succeeded"),
        ("retailer_prepare_cart", "succeeded"),  # preview
        ("retailer_prepare_cart", "succeeded"),  # approval re-prices the same selection
        ("retailer_add_to_cart", "succeeded"),
        ("retailer_get_cart", "succeeded"),  # read-back
        ("retailer_get_cart", "succeeded"),  # re-read before checkout
        ("retailer_get_payment_options", "succeeded"),  # the chosen method is still offered
        ("retailer_checkout", "succeeded"),
        ("retailer_get_cart", "failed"),
    ]
    assert rows[-1].error_code == "ToolDeniedError"
    assert all(row.duration_ms >= 0 for row in rows)
