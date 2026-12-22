from decimal import Decimal
from hashlib import sha256
from typing import Protocol

from recipe_to_basket.domain.products import (
    OrderResult,
    PaymentOption,
    PaymentStatus,
    ProductCandidate,
    Retailer,
    RetailerCart,
    RetailerCartItem,
)


class RetailerAdapter(Protocol):
    retailer: Retailer

    async def search_products(self, ingredient_name: str) -> list[ProductCandidate]: ...

    async def create_cart(self, items: list[RetailerCartItem]) -> RetailerCart: ...

    async def update_cart(
        self, items: list[RetailerCartItem], approval_id: str
    ) -> RetailerCart: ...

    async def get_cart(
        self, cart_version: str, fallback: RetailerCart | None = None
    ) -> RetailerCart | None: ...

    async def get_payment_options(self) -> list[PaymentOption]: ...

    async def checkout(
        self, cart: RetailerCart, approval_id: str, cart_version: str, payment: PaymentOption
    ) -> OrderResult: ...

    async def get_order_by_approval(
        self, approval_id: str, cart: RetailerCart | None = None
    ) -> OrderResult | None: ...

    async def check_payment(self, order_id: str, payment_ref: dict) -> PaymentStatus: ...

    # Finishing in the retailer's own app: note the open orders now, find the new one later.
    async def note_open_orders(self) -> int: ...

    async def find_new_order(self, cart: RetailerCart) -> OrderResult | None: ...


class MockRetailerAdapter:
    """Local fixtures only. This adapter never connects to a retailer account."""

    def __init__(self, retailer: Retailer) -> None:
        self.retailer = retailer
        self._carts: dict[str, RetailerCart] = {}
        self._orders_by_approval: dict[str, OrderResult] = {}

    async def search_products(self, ingredient_name: str) -> list[ProductCandidate]:
        records = {
            Retailer.SWIGGY_INSTAMART: [
                (
                    "coconut milk",
                    "sw-coconut-200",
                    "Dabur Hommade Coconut Milk",
                    "Dabur",
                    200,
                    "ml",
                    "Exact ingredient and unit",
                    "82.00",
                ),
                (
                    "coconut milk",
                    "sw-coconut-400",
                    "MTR Coconut Milk",
                    "MTR",
                    400,
                    "ml",
                    "Exact ingredient, larger pack",
                    "139.00",
                ),
                (
                    "tomato",
                    "sw-tomato-500",
                    "Fresh Tomato",
                    None,
                    500,
                    "g",
                    "Fresh produce",
                    "44.00",
                ),
                (
                    "olive oil",
                    "sw-olive-500",
                    "Figaro Olive Oil",
                    "Figaro",
                    500,
                    "ml",
                    "Olive oil; volume pack",
                    "540.00",
                ),
            ],
            Retailer.ZEPTO: [
                (
                    "coconut milk",
                    "ze-coconut-200",
                    "Coco Real Coconut Milk",
                    "Coco Real",
                    200,
                    "ml",
                    "Exact ingredient and unit",
                    "92.00",
                ),
                (
                    "coconut milk",
                    "ze-coconut-400",
                    "Jus Amazin Coconut Milk",
                    "Jus Amazin",
                    400,
                    "ml",
                    "Exact ingredient, larger pack",
                    "159.00",
                ),
                (
                    "tomato",
                    "ze-tomato-500",
                    "Local Tomatoes",
                    None,
                    500,
                    "g",
                    "Fresh produce",
                    "48.00",
                ),
                (
                    "olive oil",
                    "ze-olive-500",
                    "Borges Extra Virgin Olive Oil",
                    "Borges",
                    500,
                    "ml",
                    "Olive oil; volume pack",
                    "565.00",
                ),
            ],
        }
        term = ingredient_name.casefold().strip()
        candidates = []
        for name, product_id, display, brand, quantity, unit, reason, price in records[
            self.retailer
        ]:
            if term not in name and name not in term:
                continue
            candidates.append(
                ProductCandidate(
                    retailer=self.retailer,
                    retailer_product_id=product_id,
                    ingredient_name=ingredient_name,
                    display_name=display,
                    brand=brand,
                    pack_quantity=quantity,
                    pack_unit=unit,
                    available=True,
                    confidence="0.98" if term == name else "0.75",
                    reason=reason,
                    unit_price=Decimal(price),
                )
            )
        return candidates

    async def create_cart(self, items: list[RetailerCartItem]) -> RetailerCart:
        total = sum((item.line_total for item in items), Decimal(0))
        material = "|".join(f"{item.product.retailer_product_id}:{item.quantity}" for item in items)
        version = sha256(f"{self.retailer.value}:{material}".encode()).hexdigest()[:16]
        return RetailerCart(
            retailer=self.retailer, items=items, payable_amount=total, cart_version=version
        )

    async def update_cart(self, items: list[RetailerCartItem], approval_id: str) -> RetailerCart:
        if not approval_id:
            raise ValueError("Mock cart update requires an approval ID")
        cart = await self.create_cart(items)
        self._carts[cart.cart_version] = cart
        return cart

    async def get_cart(
        self, cart_version: str, fallback: RetailerCart | None = None
    ) -> RetailerCart | None:
        return self._carts.get(cart_version) or (
            fallback if fallback and fallback.cart_version == cart_version else None
        )

    async def get_payment_options(self) -> list[PaymentOption]:
        return [
            PaymentOption(
                key="cash_on_delivery_mock",
                label="Cash on delivery (simulated)",
                method="COD",
            ),
            PaymentOption(
                key="upi_handoff_mock",
                label="UPI handoff (simulated; no payment request)",
                method="UPI",
            ),
        ]

    async def checkout(
        self, cart: RetailerCart, approval_id: str, cart_version: str, payment: PaymentOption
    ) -> OrderResult:
        if cart.cart_version != cart_version or not approval_id:
            raise ValueError("Mock checkout approval does not match the cart")
        if approval_id in self._orders_by_approval:
            return self._orders_by_approval[approval_id]
        order_id = f"mock-order-{sha256(approval_id.encode()).hexdigest()[:12]}"
        result = OrderResult(order_id=order_id, status="ORDER_CONFIRMED", delivery_status="PLACED")
        self._orders_by_approval[approval_id] = result
        return result

    async def get_order_by_approval(
        self, approval_id: str, cart: RetailerCart | None = None
    ) -> OrderResult | None:
        return self._orders_by_approval.get(approval_id)

    async def note_open_orders(self) -> int:
        return 0

    async def find_new_order(self, cart: RetailerCart) -> OrderResult | None:
        # There is no mock retailer app to finish in, so no order ever appears there.
        return None

    async def check_payment(self, order_id: str, payment_ref: dict) -> PaymentStatus:
        return PaymentStatus(
            terminal=True,
            success=True,
            failure=False,
            confirmed=True,
            order_status="ORDER_CONFIRMED",
        )


_adapters = {retailer: MockRetailerAdapter(retailer) for retailer in Retailer}


def retailer_adapter(retailer: Retailer) -> RetailerAdapter:
    return _adapters[retailer]
