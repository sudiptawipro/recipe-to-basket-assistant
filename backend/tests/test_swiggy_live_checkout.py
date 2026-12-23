"""The live Swiggy cart, payment and checkout flow, end to end against a fake Swiggy.

Every request is answered by httpx.MockTransport inside the test process. Nothing here
can reach Swiggy, change a real cart or place a real order.
"""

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
from recipe_to_basket.main import app
from recipe_to_basket.persistence import models  # noqa: F401
from recipe_to_basket.persistence.database import Base, get_db
from tests.test_swiggy_live_search import SEARCH_RESULT, connected_client

ADDRESS = "address-9"
PICKED = "Asha: Flat 12, Lake View, Example Road, Sampletown 100001"
OLD_LINE = {
    "spinId": "spin-old",
    "skuId": "sku-old",
    "itemName": "Old Chips",
    "quantity": 1,
    "discountedFinalPrice": 20,
    "isInStockAndAvailable": True,
}


class LiveSwiggy:
    """A small stateful stand-in for the Instamart MCP tools this flow uses."""

    def __init__(self, payment: str = "cod") -> None:
        self.items = [dict(OLD_LINE)]
        self.calls: list[tuple[str, dict]] = []
        self.payment = payment
        self.orders: list[dict] = [{"orderId": "older-1", "totalAmount": "₹110", "status": "X"}]
        self.checkout_mode = "ok"  # "ok", "timeout" or "timeout_no_order"
        self.payment_status = {"terminal": False}
        self.cart_address = {"id": ADDRESS, "name": "Home", "area": "Bannerghatta"}
        self.saved = [{"id": ADDRESS, "addressLine": PICKED}]

    def _cart(self) -> dict:
        if not self.items:
            return {"cartAbsent": True}
        total = sum(line["discountedFinalPrice"] * line["quantity"] for line in self.items)
        return {
            "cartId": "cart-1",
            "selectedAddress": self.cart_address["id"],
            "selectedAddressDetails": self.cart_address,
            "items": self.items,
            "billBreakdown": {
                "lineItems": [{"label": "Item total", "value": f"₹{total}"}],
                "toPay": {"label": "To pay", "value": f"₹{total + 25}"},
            },
        }

    def tool(self, name: str, args: dict) -> dict:
        self.calls.append((name, args))
        if name == "search_products":
            return SEARCH_RESULT
        if name == "get_cart":
            return self._cart()
        if name == "get_addresses":
            return {"addresses": self.saved}
        if name == "update_cart":
            assert args["selectedAddressId"] == ADDRESS
            self.items = [
                {
                    "spinId": line["spinId"],
                    "skuId": line["skuId"],
                    "itemName": "Dabur Coconut Milk",
                    "quantity": line["quantity"],
                    "discountedFinalPrice": 85,
                }
                for line in args["items"]
            ]
            return {"removedOutOfStockItems": [], "reducedQuantityItems": []}
        if name == "get_payment_options":
            return {
                "platforms": {
                    "desktop": {"methods": [{"kind": "qr", "id": "qr"}]},
                    "mobile": {
                        "methods": [{"kind": "intent", "id": "gpay", "displayName": "GPay"}]
                    },
                },
                "cod": {"available": True, "id": "Cash", "displayName": "Cash"},
            }
        if name == "get_orders":
            return {"orders": list(self.orders)}
        if name == "checkout":
            assert "confirmDuplicate" not in args
            total = 85 * self.items[0]["quantity"] + 25
            if self.checkout_mode != "timeout_no_order":
                self.orders.append({"orderId": "order-77", "totalAmount": f"₹{total}"})
            if self.checkout_mode.startswith("timeout"):
                raise httpx.ReadTimeout("lost")
            if args["paymentMethod"] == "UPI":
                return {
                    "status": "PENDING_PAYMENT",
                    "orderId": "order-77",
                    "paasId": "paas-1",
                    "transactionId": "txn-1",
                    "bridgeUrl": "https://pay.example/bridge",
                }
            return {"status": "CONFIRMED", "orderId": "order-77"}
        if name == "check_payment_status":
            return self.payment_status
        if name == "confirm_order":
            return {"result": "success", "orderStatus": "CONFIRMED"}
        raise AssertionError(f"unexpected tool {name}")

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        method = body.get("method")
        if method == "initialize":
            return httpx.Response(200, headers={"mcp-session-id": "s"}, json={"result": {}})
        if method == "notifications/initialized":
            return httpx.Response(202)
        params = body["params"]
        data = self.tool(params["name"], params["arguments"])
        return httpx.Response(
            200,
            json={
                "id": body["id"],
                "result": {"structuredContent": {"success": True, "data": data}},
            },
        )

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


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


def _to_verified_cart(client: TestClient, fake: LiveSwiggy, monkeypatch, sid: str) -> dict:
    import recipe_to_basket.main as api
    from recipe_to_basket.persistence.models import ShoppingSessionRow

    monkeypatch.setattr(api, "swiggy_mcp", connected_client(fake))  # type: ignore[arg-type]
    recipe = Recipe(
        title="Curry",
        servings=2,
        ingredients=[Ingredient(name="coconut milk", quantity=Decimal(400), unit="ml")],
        instructions=["Cook"],
    )
    with next(app.dependency_overrides[get_db]()) as db:
        db.add(
            ShoppingSessionRow(
                id=sid, state="INGREDIENTS_CONFIRMED", recipe=recipe.model_dump(mode="json")
            )
        )
        db.commit()
    client.post(f"/api/v1/sessions/{sid}/pantry/check")
    client.post(f"/api/v1/sessions/{sid}/retailer", json={"retailer": "swiggy_instamart"})
    search = client.post(f"/api/v1/sessions/{sid}/products/search", json={"address_id": ADDRESS})
    assert search.status_code == 200, search.text
    selections = [{"retailer_product_id": "sku-200", "quantity": 2}]
    preview = client.post(f"/api/v1/sessions/{sid}/cart/preview", json={"selections": selections})
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["live"] and body["estimated"]
    assert body["replaces"] == ["1 x Old Chips"]  # the old item is shown before any change
    assert "update_cart" not in fake.names()  # a preview changes nothing
    cart = client.post(
        f"/api/v1/sessions/{sid}/cart/approve", json={"selections": selections, "approved": True}
    )
    assert cart.status_code == 200, cart.text
    assert Decimal(cart.json()["payable_amount"]) == Decimal(195)  # Swiggy's own total
    if fake.cart_address["id"] == ADDRESS:
        assert cart.json()["address_label"] == "Home, Bannerghatta"
    verified = client.get(f"/api/v1/sessions/{sid}/cart")
    assert verified.status_code == 200, verified.text
    return verified.json()


def _approval(verified: dict, payment: str) -> dict:
    return {
        "cart_version": verified["cart_version"],
        "payable_amount": verified["payable_amount"],
        "delivery_address": "Home, Bannerghatta",
        "payment_method": payment,
        "approved": True,
    }


def test_live_cod_order_runs_through_the_audited_harness(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from recipe_to_basket.persistence.models import ToolInvocationRow

    fake = LiveSwiggy()
    verified = _to_verified_cart(api_client, fake, monkeypatch, "cod-1")
    update = next(args for name, args in fake.calls if name == "update_cart")
    assert update["items"] == [{"spinId": "spin-200", "skuId": "sku-200", "quantity": 2}]

    options = api_client.get("/api/v1/sessions/cod-1/payment-options").json()
    assert [o["key"] for o in options] == ["upi_qr", "upi:gpay", "cod"]

    unknown = api_client.post(
        "/api/v1/sessions/cod-1/order/approve", json=_approval(verified, "card")
    )
    assert unknown.status_code == 409  # only methods Swiggy offers right now
    assert "checkout" not in fake.names()

    order = api_client.post("/api/v1/sessions/cod-1/order/approve", json=_approval(verified, "cod"))
    assert order.status_code == 200, order.text
    assert order.json()["order_id"] == "order-77"
    assert order.json()["status"] == "ORDER_CONFIRMED"
    checkout = next(args for name, args in fake.calls if name == "checkout")
    assert checkout == {"addressId": ADDRESS, "paymentMethod": "Cash"}
    assert fake.names().count("checkout") == 1

    again = api_client.post("/api/v1/sessions/cod-1/order/approve", json=_approval(verified, "cod"))
    assert again.json()["order_id"] == "order-77"
    assert fake.names().count("checkout") == 1  # never sent twice

    with next(app.dependency_overrides[get_db]()) as db:
        audited = {
            row.tool_name for row in db.query(ToolInvocationRow).filter_by(session_id="cod-1")
        }
    assert {
        "retailer_search_products",
        "retailer_prepare_cart",
        "retailer_add_to_cart",
        "retailer_get_cart",
        "retailer_get_payment_options",
        "retailer_checkout",
    } <= audited


def test_a_cart_changed_in_the_swiggy_app_needs_a_new_review(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = LiveSwiggy()
    verified = _to_verified_cart(api_client, fake, monkeypatch, "changed-1")
    fake.items[0]["quantity"] = 3  # changed on the phone after verification
    order = api_client.post(
        "/api/v1/sessions/changed-1/order/approve", json=_approval(verified, "cod")
    )
    assert order.status_code == 409
    assert "checkout" not in fake.names()
    assert api_client.get("/api/v1/sessions/changed-1").json()["state"] == "CART_UPDATED"


def test_upi_payment_stays_pending_until_swiggy_confirms(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = LiveSwiggy()
    verified = _to_verified_cart(api_client, fake, monkeypatch, "upi-1")
    order = api_client.post(
        "/api/v1/sessions/upi-1/order/approve", json=_approval(verified, "upi_qr")
    )
    assert order.status_code == 200, order.text
    body = order.json()
    assert body["status"] == "PENDING_PAYMENT"
    assert body["payment"]["bridge_url"] == "https://pay.example/bridge"
    assert next(a for n, a in fake.calls if n == "checkout")["generateUPIQR"] is True
    assert api_client.get("/api/v1/sessions/upi-1").json()["state"] == "ORDER_SUBMITTED"

    blocked = api_client.post(
        "/api/v1/sessions/upi-1/order/approve", json=_approval(verified, "upi_qr")
    )
    assert blocked.status_code == 409  # no second checkout while a payment is open

    waiting = api_client.post("/api/v1/sessions/upi-1/payment/status").json()
    assert waiting["status"] == "PENDING_PAYMENT" and not waiting["terminal"]

    fake.payment_status = {"terminal": True, "isTerminalSuccess": True, "confirmed": False}
    paid = api_client.post("/api/v1/sessions/upi-1/payment/status").json()
    assert paid["status"] == "ORDER_CONFIRMED" and paid["terminal"]
    confirm = next(a for n, a in fake.calls if n == "confirm_order")
    assert confirm == {"orderId": "order-77", "paasId": "paas-1", "transactionId": "txn-1"}
    assert api_client.get("/api/v1/sessions/upi-1").json()["state"] == "ORDER_CONFIRMED"


def test_failed_upi_payment_ends_the_session(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = LiveSwiggy()
    verified = _to_verified_cart(api_client, fake, monkeypatch, "upi-2")
    api_client.post("/api/v1/sessions/upi-2/order/approve", json=_approval(verified, "upi:gpay"))
    fake.payment_status = {"terminal": True, "isTerminalFailure": True}
    failed = api_client.post("/api/v1/sessions/upi-2/payment/status").json()
    assert failed["status"] == "PAYMENT_FAILED"
    assert "confirm_order" not in fake.names()
    assert api_client.get("/api/v1/sessions/upi-2").json()["state"] == "FAILED"


def test_lost_checkout_reply_is_looked_up_not_resent(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = LiveSwiggy()
    verified = _to_verified_cart(api_client, fake, monkeypatch, "lost-1")
    fake.checkout_mode = "timeout"
    order = api_client.post(
        "/api/v1/sessions/lost-1/order/approve", json=_approval(verified, "cod")
    )
    assert order.status_code == 200, order.text
    assert order.json()["order_id"] == "order-77"  # the new order, not the older one
    assert fake.names().count("checkout") == 1


def test_unknown_checkout_outcome_never_retries(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = LiveSwiggy()
    fake.orders = [{"orderId": "older-1", "totalAmount": "₹195"}]  # same total, placed earlier
    verified = _to_verified_cart(api_client, fake, monkeypatch, "lost-2")
    fake.checkout_mode = "timeout_no_order"
    first = api_client.post(
        "/api/v1/sessions/lost-2/order/approve", json=_approval(verified, "cod")
    )
    assert first.status_code == 503
    second = api_client.post(
        "/api/v1/sessions/lost-2/order/approve", json=_approval(verified, "cod")
    )
    assert second.status_code == 503  # still unknown: looked up again, never resent
    assert fake.names().count("checkout") == 1
    assert api_client.get("/api/v1/sessions/lost-2").json()["state"] == "ORDER_SUBMITTED"


def test_finishing_in_the_swiggy_app_never_checks_out(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = LiveSwiggy()
    early = api_client.post("/api/v1/sessions/app-1/handoff")
    assert early.status_code == 404
    verified = _to_verified_cart(api_client, fake, monkeypatch, "app-1")

    handed = api_client.post("/api/v1/sessions/app-1/handoff")
    assert handed.status_code == 200, handed.text
    assert handed.json()["cart"]["cart_version"] == verified["cart_version"]
    assert "places nothing" in handed.json()["message"]
    assert api_client.get("/api/v1/sessions/app-1").json()["state"] == "AWAITING_APP_ORDER"
    assert fake.names().count("get_orders") == 1  # notes the open orders, read-only

    nothing = api_client.post("/api/v1/sessions/app-1/handoff/check")
    assert nothing.status_code == 200
    assert nothing.json()["found"] is False

    # You place it in the Swiggy app; Swiggy shows a new active order with the same total.
    fake.orders.append({"orderId": "app-order-5", "totalAmount": "₹195", "status": "PLACED"})
    found = api_client.post("/api/v1/sessions/app-1/handoff/check")
    assert found.status_code == 200, found.text
    assert found.json()["found"] is True
    assert found.json()["order"]["order_id"] == "app-order-5"
    session = api_client.get("/api/v1/sessions/app-1").json()
    assert session["state"] == "ORDER_CONFIRMED"

    again = api_client.post("/api/v1/sessions/app-1/order/approve", json=_approval(verified, "cod"))
    assert again.json()["order_id"] == "app-order-5"
    assert "checkout" not in fake.names()
    assert "update_cart" in fake.names() and fake.names().count("update_cart") == 1


def test_paying_here_after_a_handoff_stops_when_the_app_order_exists(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = LiveSwiggy()
    verified = _to_verified_cart(api_client, fake, monkeypatch, "app-2")
    assert api_client.post("/api/v1/sessions/app-2/handoff").status_code == 200
    fake.orders.append({"orderId": "app-order-6", "totalAmount": "₹195"})

    order = api_client.post("/api/v1/sessions/app-2/order/approve", json=_approval(verified, "cod"))
    assert order.status_code == 409
    assert "already placed this order in the Swiggy app" in order.json()["detail"]
    assert "checkout" not in fake.names()
    assert api_client.get("/api/v1/sessions/app-2").json()["state"] == "ORDER_CONFIRMED"


def test_paying_here_after_a_handoff_still_works_when_nothing_was_ordered(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = LiveSwiggy()
    verified = _to_verified_cart(api_client, fake, monkeypatch, "app-3")
    assert api_client.post("/api/v1/sessions/app-3/handoff").status_code == 200
    order = api_client.post("/api/v1/sessions/app-3/order/approve", json=_approval(verified, "cod"))
    assert order.status_code == 200, order.text
    assert order.json()["order_id"] == "order-77"
    assert fake.names().count("checkout") == 1


def test_an_app_order_with_another_total_is_shown_with_a_note(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = LiveSwiggy()
    _to_verified_cart(api_client, fake, monkeypatch, "app-4")
    assert api_client.post("/api/v1/sessions/app-4/handoff").status_code == 200
    fake.orders.append({"orderId": "app-order-7", "totalAmount": "₹230"})
    found = api_client.post("/api/v1/sessions/app-4/handoff/check").json()
    assert found["found"] is True
    assert found["order"]["order_id"] == "app-order-7"
    assert "not the ₹195" in found["order"]["message"]


def test_a_cart_changed_in_the_app_before_the_handoff_needs_a_new_review(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = LiveSwiggy()
    _to_verified_cart(api_client, fake, monkeypatch, "app-5")
    fake.items[0]["quantity"] = 3
    handed = api_client.post("/api/v1/sessions/app-5/handoff")
    assert handed.status_code == 409
    assert api_client.get("/api/v1/sessions/app-5").json()["state"] == "CART_UPDATED"
    check = api_client.post("/api/v1/sessions/app-5/handoff/check")
    assert check.status_code == 409


def test_going_back_after_the_app_order_is_refused(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = LiveSwiggy()
    _to_verified_cart(api_client, fake, monkeypatch, "app-6")
    assert api_client.post("/api/v1/sessions/app-6/handoff").status_code == 200
    fake.orders.append({"orderId": "app-order-8", "totalAmount": "₹195"})
    back = api_client.post("/api/v1/sessions/app-6/rewind", json={"to": "products"})
    assert back.status_code == 409
    assert "already placed this order in the Swiggy app" in back.json()["detail"]
    assert api_client.get("/api/v1/sessions/app-6").json()["state"] == "ORDER_CONFIRMED"


SHORT_FORM = {
    "id": "cart-side-id",
    "name": "Asha",
    "address": "Example Road, Sampletown 100001",
    "area": "Lake View",
}


def test_the_same_address_under_another_id_does_not_block_the_order(
    api_client: TestClient, monkeypatch
) -> None:
    fake = LiveSwiggy()
    fake.cart_address = SHORT_FORM
    cart = _to_verified_cart(api_client, fake, monkeypatch, "same-place")
    assert cart["address_mismatch"] is False
    assert cart["address_label"] == PICKED  # the full address, which checkout is sent
    assert any("shorter form" in notice for notice in cart["notices"])
    assert api_client.post("/api/v1/sessions/same-place/handoff").status_code == 200


@pytest.mark.parametrize(
    ("cart_address", "also_saved"),
    [
        (SHORT_FORM, True),  # the id of another saved address, however alike it reads
        ({**SHORT_FORM, "address": "Flat 14, Example Road, Sampletown 100001"}, False),
        ({"id": "cart-side-id", "name": "Asha", "area": "Lake View"}, False),  # too vague
    ],
)
def test_another_address_blocks_both_ways_to_order(
    api_client: TestClient, monkeypatch, cart_address: dict, also_saved: bool
) -> None:
    fake = LiveSwiggy()
    fake.cart_address = cart_address
    if also_saved:
        fake.saved.append({"id": cart_address["id"], "addressLine": "Example Road"})
    cart = _to_verified_cart(api_client, fake, monkeypatch, "elsewhere")
    assert cart["address_mismatch"] is True
    order = api_client.post(
        "/api/v1/sessions/elsewhere/order/approve",
        json={
            "cart_version": cart["cart_version"],
            "payable_amount": cart["payable_amount"],
            "delivery_address": PICKED,
            "payment_method": "COD:Cash",
            "approved": True,
        },
    )
    handoff = api_client.post("/api/v1/sessions/elsewhere/handoff")
    assert (order.status_code, handoff.status_code) == (409, 409)
    assert "another delivery address" in order.json()["detail"]
    assert "checkout" not in fake.names()
