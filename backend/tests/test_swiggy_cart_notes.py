"""Swiggy's cart messages, shown on the line they belong to and only when they matter."""

from decimal import Decimal

from recipe_to_basket.domain.products import ProductCandidate, Retailer, RetailerCartItem
from recipe_to_basket.integrations.swiggy_adapter import SwiggyInstamartAdapter


def _asked(spin: str, quantity: int) -> RetailerCartItem:
    product = ProductCandidate(
        retailer=Retailer.SWIGGY_INSTAMART,
        retailer_product_id=f"sku-{spin}",
        retailer_variant_id=spin,
        ingredient_name="x",
        display_name=spin,
        pack_quantity=Decimal(1),
        pack_unit="pack",
        available=True,
        confidence=Decimal(1),
        reason="",
        unit_price=Decimal(10),
    )
    return RetailerCartItem(product=product, quantity=quantity, line_total=Decimal(10) * quantity)


def _line(spin: str, quantity: int, message: str | None = None) -> dict:
    line = {
        "spinId": spin,
        "skuId": f"sku-{spin}",
        "itemName": spin,
        "quantity": quantity,
        "discountedFinalPrice": 10,
        "isInStockAndAvailable": True,
    }
    if message:
        line["maxQuantityMessage"] = message
    return line


def _cart(lines: list[dict], selected: object = "home") -> dict:
    return {
        "cartId": "c",
        "selectedAddress": selected,
        "selectedAddressDetails": {"id": "home", "name": "Home"},
        "items": lines,
        "billBreakdown": {
            "lineItems": [{"label": "Item Total", "value": "₹30"}],
            "toPay": {"label": "To Pay", "value": "₹42"},
        },
    }


def test_generic_limit_messages_are_dropped_and_real_ones_sit_on_their_line() -> None:
    adapter = SwiggyInstamartAdapter(None, "home")  # type: ignore[arg-type]
    cart = adapter._map_cart(
        _cart(
            [
                _line("a", 2, "That's all we have in stock at the moment!"),
                _line("b", 1, "Only 6 unit(s) of this item can be added per order."),
                _line("c", 1, "That\u2019s all we have in stock at the moment!"),
                _line("d", 6, "Only 6 unit(s) of this item can be added per order."),
                _line("e", 1, "That's all we have in stock at the moment!"),
            ]
        ),
        fallback_items=[
            _asked("a", 2),
            _asked("b", 1),
            _asked("c", 1),
            _asked("d", 6),
            _asked("e", 3),
        ],
    )
    notes = {item.product.retailer_variant_id: item.note for item in cart.items}
    assert notes["a"] is None and notes["b"] is None and notes["c"] is None
    assert notes["d"] == "Swiggy allows at most 6 of this per order."
    assert notes["e"] == "You picked 3; Swiggy could add only 1, so the cart holds 1."
    assert cart.notices == []
    assert [line.label for line in cart.bill_lines] == ["Item Total"]  # To pay shows once
    assert cart.payable_amount == Decimal(42)
    assert cart.address_mismatch is False
    # The note survives the next read-back, which starts from this cart.
    again = adapter._map_cart(_cart([_line("e", 1)]), fallback_items=cart.items)
    assert again.items[0].note == "You picked 3; Swiggy could add only 1, so the cart holds 1."


def test_another_delivery_address_in_the_cart_is_flagged() -> None:
    adapter = SwiggyInstamartAdapter(None, "work")  # type: ignore[arg-type]
    assert adapter._map_cart(_cart([_line("a", 1)])).address_mismatch is True
    same = SwiggyInstamartAdapter(None, "home")  # type: ignore[arg-type]
    assert same._map_cart(_cart([_line("a", 1)], selected={"id": "home"})).address_mismatch is False
