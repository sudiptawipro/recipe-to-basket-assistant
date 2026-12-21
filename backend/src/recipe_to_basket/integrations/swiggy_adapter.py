"""Swiggy Instamart behind the same retailer adapter contract as the mock.

Retailer-specific MCP shapes stay in this module. The harness and routes only see
domain models (ProductCandidate, RetailerCart).
"""

import re
from decimal import Decimal, InvalidOperation

from recipe_to_basket.domain.products import (
    OrderResult,
    ProductCandidate,
    Retailer,
    RetailerCart,
    RetailerCartItem,
)
from recipe_to_basket.integrations.swiggy_mcp import SwiggyError, SwiggyMCP

_PACK = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*([a-zA-Z]+)")


def _decimal(value: object, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal(default)


def parse_search_products(ingredient_name: str, data: dict) -> list[ProductCandidate]:
    """Map one search_products result to candidates, one per purchasable variation."""
    candidates = []
    for product in data.get("products", []):
        for variation in product.get("variations", []):
            sku_id, spin_id = variation.get("skuId"), variation.get("spinId")
            if not isinstance(sku_id, str) or not isinstance(spin_id, str):
                continue
            match = _PACK.search(str(variation.get("quantityDescription", "1 piece")))
            pack_quantity = _decimal(match.group(1), "1") if match else Decimal(1)
            pack_unit = match.group(2).casefold() if match else "piece"
            price = variation.get("price") or {}
            candidates.append(
                ProductCandidate(
                    retailer=Retailer.SWIGGY_INSTAMART,
                    retailer_product_id=sku_id,
                    retailer_variant_id=spin_id,
                    ingredient_name=ingredient_name,
                    display_name=str(
                        variation.get("displayName")
                        or product.get("displayName")
                        or ingredient_name
                    ),
                    brand=variation.get("brandName") or product.get("brand"),
                    pack_quantity=max(pack_quantity, Decimal("0.001")),
                    pack_unit=pack_unit,
                    available=bool(
                        variation.get("isInStockAndAvailable", product.get("isAvail", False))
                    ),
                    confidence=Decimal("0.95"),
                    reason="Live Swiggy Instamart result",
                    unit_price=max(
                        _decimal(price.get("offerPrice", price.get("mrp", 0))), Decimal(0)
                    ),
                )
            )
    return candidates


class SwiggyInstamartAdapter:
    """Live Swiggy Instamart for one saved delivery address."""

    retailer = Retailer.SWIGGY_INSTAMART

    def __init__(self, client: SwiggyMCP, address_id: str | None) -> None:
        self.client = client
        self.address_id = address_id

    def _address(self) -> str:
        if not self.address_id:
            raise SwiggyError("Choose a saved Swiggy address first")
        return self.address_id

    async def search_many(self, ingredient_names: list[str]) -> dict[str, list[ProductCandidate]]:
        """Search every ingredient in one MCP session."""
        if not ingredient_names:
            return {}
        address = self._address()
        results = await self.client.call_tools(
            [
                ("search_products", {"query": name, "addressId": address})
                for name in ingredient_names
            ],
            timeout=60.0,
        )
        return {
            name: parse_search_products(name, data)
            for name, data in zip(ingredient_names, results, strict=True)
        }

    async def search_products(self, ingredient_name: str) -> list[ProductCandidate]:
        return (await self.search_many([ingredient_name]))[ingredient_name]

    # Cart and checkout are not wired for Swiggy yet; the API refuses them earlier.
    async def create_cart(self, items: list[RetailerCartItem]) -> RetailerCart:
        raise SwiggyError("Live Swiggy cart updates are not enabled yet")

    async def update_cart(self, items: list[RetailerCartItem], approval_id: str) -> RetailerCart:
        raise SwiggyError("Live Swiggy cart updates are not enabled yet")

    async def get_cart(
        self, cart_version: str, fallback: RetailerCart | None = None
    ) -> RetailerCart | None:
        raise SwiggyError("Live Swiggy cart reads are not enabled yet")

    async def checkout(
        self, cart: RetailerCart, approval_id: str, cart_version: str
    ) -> OrderResult:
        raise SwiggyError("Live Swiggy checkout is not enabled yet")

    async def get_order_by_approval(self, approval_id: str) -> OrderResult | None:
        raise SwiggyError("Live Swiggy order status is not enabled yet")
