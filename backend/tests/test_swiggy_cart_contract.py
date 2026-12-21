import asyncio

import pytest

from recipe_to_basket.integrations.swiggy_mcp import SwiggyMCP


def test_swiggy_cart_and_checkout_wrappers_map_official_tool_contract() -> None:
    client = SwiggyMCP()
    calls: list[tuple[str, dict]] = []

    async def fake_call_tool(name: str, arguments: dict) -> dict:
        calls.append((name, arguments))
        return {"success": True}

    client.call_tool = fake_call_tool  # type: ignore[method-assign]
    asyncio.run(client.get_cart())
    asyncio.run(
        client.update_cart("address-1", [{"spinId": "spin-1", "skuId": "sku-1", "quantity": 2}])
    )
    asyncio.run(client.get_payment_options())
    asyncio.run(client.checkout("address-1", "UPI", intentApp="gpay://upi/"))

    assert calls == [
        ("get_cart", {}),
        (
            "update_cart",
            {
                "selectedAddressId": "address-1",
                "items": [{"spinId": "spin-1", "skuId": "sku-1", "quantity": 2}],
            },
        ),
        ("get_payment_options", {}),
        (
            "checkout",
            {"addressId": "address-1", "paymentMethod": "UPI", "intentApp": "gpay://upi/"},
        ),
    ]


def test_swiggy_cart_and_checkout_contract_rejects_missing_address() -> None:
    client = SwiggyMCP()
    with pytest.raises(ValueError):
        asyncio.run(client.update_cart("", [{"skuId": "sku-1", "spinId": "spin-1", "quantity": 1}]))
    with pytest.raises(ValueError):
        asyncio.run(client.checkout("", "Cash"))
