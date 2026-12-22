import json
from collections.abc import Generator
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from recipe_to_basket.domain.recipes import Ingredient, Recipe
from recipe_to_basket.main import app
from recipe_to_basket.persistence import models  # noqa: F401
from recipe_to_basket.persistence.database import Base, get_db


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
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
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_pantry_crud_and_missing_calculation(client: TestClient) -> None:
    item = client.post("/api/v1/pantry", json={"name": "Water", "quantity": "200", "unit": "ml"})
    assert item.status_code == 201
    assert item.json()["name"] == "water"
    response = client.get("/api/v1/pantry")
    assert response.json()[0]["quantity"] == "200.000"
    updated = client.put(
        f"/api/v1/pantry/{item.json()['id']}",
        json={"name": "water", "quantity": "300", "unit": "ml"},
    )
    assert updated.status_code == 200
    assert client.delete(f"/api/v1/pantry/{item.json()['id']}").status_code == 204


def test_extension_origin_can_call_api() -> None:
    origin = "chrome-extension://" + "a" * 32
    with TestClient(app) as test_client:
        response = test_client.options(
            "/api/v1/sessions",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin


def test_health_endpoint() -> None:
    with TestClient(app) as test_client:
        response = test_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_missing_ingredients_route_uses_session_recipe(client: TestClient) -> None:
    from recipe_to_basket.persistence.models import ShoppingSessionRow

    recipe = Recipe(
        title="Soup",
        servings=2,
        ingredients=[Ingredient(name="water", quantity=Decimal(500), unit="ml")],
        instructions=["Boil"],
    )
    with next(app.dependency_overrides[get_db]()) as db:
        db.add(
            ShoppingSessionRow(
                id="session-1", state="INGREDIENTS_CONFIRMED", recipe=recipe.model_dump(mode="json")
            )
        )
        db.commit()
    # A saved staple is never subtracted on its own: pantries change from day to day.
    client.post("/api/v1/pantry", json={"name": "water", "quantity": "200", "unit": "ml"})
    result = client.get("/api/v1/sessions/session-1/ingredients/missing")
    assert result.status_code == 200
    assert result.json()[0]["missing_quantity"] == "500"


def test_pantry_check_uses_only_todays_answers_and_remembers_staples(client: TestClient) -> None:
    from recipe_to_basket.persistence.models import ShoppingSessionRow

    recipe = Recipe(
        title="Soup",
        servings=2,
        ingredients=[
            Ingredient(name="water", quantity=Decimal(500), unit="ml"),
            Ingredient(name="salt", quantity=Decimal(1), unit="tsp"),
            Ingredient(name="tomato", quantity=Decimal(3), unit="piece"),
        ],
        instructions=["Boil"],
    )
    with next(app.dependency_overrides[get_db]()) as db:
        for sid in ("staples-1", "staples-2"):
            db.add(
                ShoppingSessionRow(
                    id=sid, state="INGREDIENTS_CONFIRMED", recipe=recipe.model_dump(mode="json")
                )
            )
        db.commit()
    checked = client.post(
        "/api/v1/sessions/staples-1/pantry/check",
        json={"have": [{"name": "Water", "quantity": "200", "unit": "ml"}, {"name": "salt"}]},
    )
    by_name = {item["name"]: item for item in checked.json()}
    assert by_name["water"]["missing_quantity"] == "300"
    assert by_name["salt"]["enough"] is True and by_name["salt"]["missing_quantity"] == "0"
    assert by_name["tomato"]["missing_quantity"] == "3"
    staples = {item["name"]: item for item in client.get("/api/v1/pantry").json()}
    assert set(staples) == {"water", "salt"}
    assert staples["salt"]["quantity"] is None and staples["salt"]["last_confirmed"]
    # The next recipe asks again: remembered names alone subtract nothing.
    second = client.post("/api/v1/sessions/staples-2/pantry/check").json()
    assert {item["name"]: item["missing_quantity"] for item in second}["water"] == "500"


def test_session_can_be_edited_and_confirmed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import recipe_to_basket.main as api

    class FakeProvider:
        async def create_recipe(self, prompt: str, servings: int) -> Recipe:
            return Recipe(
                title="Soup",
                servings=servings,
                ingredients=[Ingredient(name="water", source_text="500 ml water")],
                instructions=["Boil"],
            )

    monkeypatch.setattr(api, "recipe_provider", lambda: FakeProvider())
    response = client.post("/api/v1/sessions", json={"dish": "tomato soup", "servings": 2})
    assert response.status_code == 201
    session_id = response.json()["session_id"]
    recipe = response.json()["recipe"]
    recipe["ingredients"][0]["source_text"] = "600 ml water"
    confirmed = client.post(
        f"/api/v1/sessions/{session_id}/recipe/confirm", json={"recipe": recipe}
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["state"] == "INGREDIENTS_CONFIRMED"
    assert confirmed.json()["recipe"]["ingredients"][0]["quantity"] == "600"
    assert (
        client.get(f"/api/v1/sessions/{session_id}").json()["recipe"]["ingredients"][0]["quantity"]
        == "600"
    )


def test_mock_product_search_uses_one_selected_retailer(client: TestClient) -> None:
    from recipe_to_basket.persistence.models import ShoppingSessionRow

    recipe = Recipe(
        title="Curry",
        servings=2,
        ingredients=[Ingredient(name="coconut milk", quantity=Decimal(400), unit="ml")],
        instructions=["Cook"],
    )
    with next(app.dependency_overrides[get_db]()) as db:
        db.add(
            ShoppingSessionRow(
                id="products-1",
                state="INGREDIENTS_CONFIRMED",
                recipe=recipe.model_dump(mode="json"),
            )
        )
        db.commit()
    assert client.post("/api/v1/sessions/products-1/pantry/check").status_code == 200
    selected = client.post("/api/v1/sessions/products-1/retailer", json={"retailer": "zepto"})
    assert selected.json()["state"] == "RETAILER_SELECTED"
    results = client.post("/api/v1/sessions/products-1/products/search", json={})
    assert results.status_code == 200
    assert len(results.json()[0]["candidates"]) == 2
    assert results.json()[0]["candidates"][0]["pack_unit"] == "ml"
    changed = client.post(
        "/api/v1/sessions/products-1/retailer", json={"retailer": "swiggy_instamart"}
    )
    assert changed.status_code == 409


def test_swiggy_catalogue_requires_account_connection(client: TestClient) -> None:
    from recipe_to_basket.persistence.models import ShoppingSessionRow

    recipe = Recipe(
        title="Curry",
        servings=2,
        ingredients=[Ingredient(name="coconut milk", quantity=Decimal(400), unit="ml")],
        instructions=["Cook"],
    )
    with next(app.dependency_overrides[get_db]()) as db:
        db.add(
            ShoppingSessionRow(
                id="swiggy-search-1",
                state="INGREDIENTS_CONFIRMED",
                recipe=recipe.model_dump(mode="json"),
            )
        )
        db.commit()
    client.post("/api/v1/sessions/swiggy-search-1/pantry/check")
    client.post("/api/v1/sessions/swiggy-search-1/retailer", json={"retailer": "swiggy_instamart"})
    response = client.post(
        "/api/v1/sessions/swiggy-search-1/products/search", json={"address_id": "address-test"}
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "Connect your Swiggy account before searching"


def test_tool_audit_sink_persists_only_safe_metadata(client: TestClient) -> None:
    from recipe_to_basket.agent.tools import ToolAuditEvent
    from recipe_to_basket.persistence.audit import make_tool_audit_sink
    from recipe_to_basket.persistence.models import ToolInvocationRow

    with next(app.dependency_overrides[get_db]()) as db:
        make_tool_audit_sink(db, "audit-session")(
            ToolAuditEvent(tool_name="scale_recipe", status="succeeded", duration_ms=12)
        )
        row = db.query(ToolInvocationRow).one()
        assert row.session_id == "audit-session"
        assert row.tool_name == "scale_recipe"
        assert row.status == "succeeded"
        assert row.error_code is None


def test_cart_and_checkout_require_separate_fresh_approvals(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from recipe_to_basket.persistence.models import ShoppingSessionRow

    recipe = Recipe(
        title="Curry",
        servings=2,
        ingredients=[Ingredient(name="coconut milk", quantity=Decimal(400), unit="ml")],
        instructions=["Cook"],
    )
    with next(app.dependency_overrides[get_db]()) as db:
        db.add(
            ShoppingSessionRow(
                id="approval-1",
                state="INGREDIENTS_CONFIRMED",
                recipe=recipe.model_dump(mode="json"),
            )
        )
        db.commit()
    client.post("/api/v1/sessions/approval-1/pantry/check")
    client.post("/api/v1/sessions/approval-1/retailer", json={"retailer": "zepto"})
    candidates = client.post("/api/v1/sessions/approval-1/products/search").json()[0]["candidates"]
    product_id = candidates[0]["retailer_product_id"]
    selections = [{"retailer_product_id": product_id, "quantity": 2}]
    preview = client.post(
        "/api/v1/sessions/approval-1/cart/preview", json={"selections": selections}
    )
    assert preview.status_code == 200
    assert Decimal(preview.json()["payable_amount"]) == Decimal(candidates[0]["unit_price"]) * 2
    assert (
        client.get("/api/v1/sessions/approval-1").json()["state"]
        == "PRODUCTS_AWAITING_CONFIRMATION"
    )
    import asyncio

    from recipe_to_basket.domain.products import Retailer
    from recipe_to_basket.integrations.retailers import retailer_adapter

    assert (
        asyncio.run(retailer_adapter(Retailer.ZEPTO).get_cart(preview.json()["cart_version"]))
        is None
    )

    cart = client.post(
        "/api/v1/sessions/approval-1/cart/approve",
        json={"selections": selections, "approved": True},
    )
    assert cart.status_code == 200
    verified = client.get("/api/v1/sessions/approval-1/cart").json()
    assert verified["cart_version"] == cart.json()["cart_version"]

    import recipe_to_basket.main as api

    original_adapter = api.retailer_adapter

    class AmbiguousAdapter:
        def __init__(self, retailer: object) -> None:
            self.delegate = original_adapter(retailer)

        async def get_cart(self, cart_version: str, fallback=None):
            return await self.delegate.get_cart(cart_version, fallback)

        async def get_payment_options(self):
            return await self.delegate.get_payment_options()

        async def checkout(self, current_cart, approval_id: str, cart_version: str, payment):
            await self.delegate.checkout(current_cart, approval_id, cart_version, payment)
            raise TimeoutError("simulated lost response")

        async def get_order_by_approval(self, approval_id: str, cart=None):
            return await self.delegate.get_order_by_approval(approval_id, cart)

    monkeypatch.setattr(api, "retailer_adapter", lambda retailer: AmbiguousAdapter(retailer))

    base = {
        "cart_version": verified["cart_version"],
        "delivery_address": "12 Test Road, Bengaluru",
        "payment_method": "upi_handoff_mock",
        "approved": True,
    }
    stale = client.post(
        "/api/v1/sessions/approval-1/order/approve", json={**base, "payable_amount": "999.00"}
    )
    assert stale.status_code == 409
    order = client.post(
        "/api/v1/sessions/approval-1/order/approve",
        json={**base, "payable_amount": verified["payable_amount"]},
    )
    assert order.status_code == 200
    assert order.json()["delivery_status"] == "PLACED"
    assert order.json()["status"] == "ORDER_CONFIRMED"
    duplicate = client.post(
        "/api/v1/sessions/approval-1/order/approve",
        json={**base, "payable_amount": verified["payable_amount"]},
    )
    assert duplicate.json()["order_id"] == order.json()["order_id"]


def test_product_search_can_be_repeated_before_cart_approval(client: TestClient) -> None:
    from recipe_to_basket.persistence.models import ProductMatchRow, ShoppingSessionRow

    recipe = Recipe(
        title="Curry",
        servings=2,
        ingredients=[Ingredient(name="coconut milk", quantity=Decimal(400), unit="ml")],
        instructions=["Cook"],
    )
    with next(app.dependency_overrides[get_db]()) as db:
        db.add(
            ShoppingSessionRow(
                id="repeat-1", state="INGREDIENTS_CONFIRMED", recipe=recipe.model_dump(mode="json")
            )
        )
        db.commit()
    client.post("/api/v1/sessions/repeat-1/pantry/check")
    client.post("/api/v1/sessions/repeat-1/retailer", json={"retailer": "zepto"})
    first = client.post("/api/v1/sessions/repeat-1/products/search")
    again = client.post("/api/v1/sessions/repeat-1/products/search")
    assert first.status_code == again.status_code == 200
    assert again.json() == first.json()
    with next(app.dependency_overrides[get_db]()) as db:
        assert db.query(ProductMatchRow).filter_by(session_id="repeat-1").count() == 2


def test_recipe_url_session_with_bare_counts_is_searchable(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import recipe_to_basket.main as api
    from recipe_to_basket.services.recipe_extraction import parse_jsonld_recipe

    html = """<script type="application/ld+json">{"@type":"Recipe","name":"Salad",
      "recipeIngredient":["2 tomato","1 tbsp olive oil"],"recipeInstructions":["Mix."]}</script>"""

    async def fake_extract(url: str) -> Recipe:
        return parse_jsonld_recipe(html, url)

    monkeypatch.setattr(api, "extract_recipe", fake_extract)
    created = client.post(
        "/api/v1/sessions", json={"recipe_url": "https://recipes.example/salad", "servings": 2}
    )
    assert created.status_code == 201
    session_id = created.json()["session_id"]
    recipe = created.json()["recipe"]
    confirmed = client.post(
        f"/api/v1/sessions/{session_id}/recipe/confirm", json={"recipe": recipe}
    )
    assert confirmed.json()["recipe"]["ingredients"][0]["unit"] == "piece"
    missing = client.post(f"/api/v1/sessions/{session_id}/pantry/check").json()
    assert [item["uncertain"] for item in missing] == [False, False]
    none_available = client.post(
        f"/api/v1/sessions/{session_id}/pantry/check", json={"assume_none": True}
    )
    assert none_available.status_code == 200
    assert all(item["pantry_quantity_used"] == "0" for item in none_available.json())
    client.post(f"/api/v1/sessions/{session_id}/retailer", json={"retailer": "zepto"})
    results = client.post(f"/api/v1/sessions/{session_id}/products/search").json()
    assert {item["ingredient_name"] for item in results} == {"tomato", "olive oil"}


def test_api_steps_run_through_the_audited_harness(client: TestClient) -> None:
    from recipe_to_basket.persistence.models import ShoppingSessionRow, ToolInvocationRow

    recipe = Recipe(
        title="Curry",
        servings=2,
        ingredients=[Ingredient(name="coconut milk", quantity=Decimal(400), unit="ml")],
        instructions=["Cook"],
    )
    with next(app.dependency_overrides[get_db]()) as db:
        db.add(
            ShoppingSessionRow(
                id="audit-1", state="INGREDIENTS_CONFIRMED", recipe=recipe.model_dump(mode="json")
            )
        )
        db.commit()
    client.post("/api/v1/sessions/audit-1/pantry/check")
    client.post("/api/v1/sessions/audit-1/retailer", json={"retailer": "zepto"})
    client.post("/api/v1/sessions/audit-1/products/search")
    with next(app.dependency_overrides[get_db]()) as db:
        names = [
            row.tool_name
            for row in db.query(ToolInvocationRow)
            .filter_by(session_id="audit-1")
            .order_by(ToolInvocationRow.id)
        ]
    assert names == [
        "calculate_missing_ingredients",
        "calculate_missing_ingredients",
        "retailer_search_products",
    ]


def test_harness_refuses_retailer_tools_outside_their_stage() -> None:
    import asyncio

    from recipe_to_basket.agent.tools import ToolDeniedError, build_registry
    from recipe_to_basket.agent.workflow import WorkflowState
    from recipe_to_basket.domain.products import Retailer
    from recipe_to_basket.integrations.retailers import retailer_adapter

    registry = build_registry(retailer_adapter(Retailer.ZEPTO))
    assert "retailer_checkout" not in registry.allowed_names(WorkflowState.CART_VERIFIED)
    assert registry.allowed_names(WorkflowState.ORDER_SUBMITTED) == {
        "retailer_get_cart",
        "retailer_checkout",
        "retailer_get_order_status",
        "retailer_check_payment",
    }
    assert "retailer_add_to_cart" not in registry.allowed_names(
        WorkflowState.PRODUCTS_AWAITING_CONFIRMATION
    )
    with pytest.raises(ToolDeniedError):
        asyncio.run(
            registry.invoke(
                "retailer_add_to_cart",
                {"items": [], "approval_id": "x"},
                WorkflowState.PRODUCTS_AWAITING_CONFIRMATION,
            )
        )


CLIPPED_JSONLD = json.dumps(
    {
        "@type": "Recipe",
        "name": "Easy chicken curry",
        "recipeYield": "4",
        "recipeIngredient": ["1 onion, thinly sliced", "3 garlic cloves, crushed", "1 tsp salt"],
        "recipeInstructions": ["Fry the onion.", "Add the garlic."],
        "image": "https://img.example/curry.jpg",
    }
)


def test_clipped_page_and_changing_an_earlier_step(client: TestClient) -> None:
    created = client.post(
        "/api/v1/sessions",
        json={"clipped": {"url": "https://recipes.example/curry", "jsonld": [CLIPPED_JSONLD]}},
    )
    assert created.status_code == 201, created.text
    sid = created.json()["session_id"]
    recipe = created.json()["recipe"]
    assert [item["name"] for item in recipe["ingredients"]] == ["onion", "garlic", "salt"]
    assert recipe["image_url"] == "https://img.example/curry.jpg"
    # Nothing to go back to yet.
    assert client.post(f"/api/v1/sessions/{sid}/rewind", json={"to": "recipe"}).status_code == 409
    client.post(f"/api/v1/sessions/{sid}/recipe/confirm", json={"recipe": recipe})
    client.post(f"/api/v1/sessions/{sid}/pantry/check", json={"have": [{"name": "salt"}]})
    back = client.post(f"/api/v1/sessions/{sid}/rewind", json={"to": "recipe"})
    assert back.status_code == 200
    assert back.json()["state"] == "INGREDIENTS_AWAITING_CONFIRMATION"
    # The pantry answers went with it, so the recipe can be confirmed and checked again.
    assert (
        client.post(f"/api/v1/sessions/{sid}/recipe/confirm", json={"recipe": recipe}).status_code
        == 200
    )
    again = client.post(f"/api/v1/sessions/{sid}/pantry/check").json()
    assert {item["name"]: item["enough"] for item in again}["salt"] is False


def test_a_clip_needs_exactly_one_source(client: TestClient) -> None:
    both = client.post(
        "/api/v1/sessions",
        json={"dish": "dal tadka", "clipped": {"url": "https://recipes.example/x", "jsonld": []}},
    )
    assert both.status_code == 422
