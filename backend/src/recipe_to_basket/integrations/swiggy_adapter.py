"""Swiggy Instamart behind the same retailer adapter contract as the mock.

Retailer-specific MCP shapes stay in this module. The harness and routes only see
domain models (ProductCandidate, RetailerCart).
"""

import hashlib
import re
from decimal import Decimal, InvalidOperation

import httpx

from recipe_to_basket.domain.products import (
    BillLine,
    OrderResult,
    PaymentOption,
    PaymentStatus,
    PendingPayment,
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


def _image(record: dict) -> str | None:
    """A product picture, when the result carries a plain https address for one."""
    for key in ("imageUrl", "image_url", "image", "thumbnail"):
        value = record.get(key)
        if isinstance(value, str) and value.startswith("https://") and len(value) < 500:
            return value
    images = record.get("images")
    if isinstance(images, list) and images and isinstance(images[0], str):
        return images[0] if images[0].startswith("https://") and len(images[0]) < 500 else None
    return None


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
                    image_url=_image(variation) or _image(product),
                )
            )
    return candidates


class SwiggyInstamartAdapter:
    """Live Swiggy Instamart for one saved delivery address."""

    retailer = Retailer.SWIGGY_INSTAMART

    def __init__(
        self, client: SwiggyMCP, address_id: str | None, memory: dict | None = None
    ) -> None:
        self.client = client
        self.address_id = address_id
        # Survives between requests through the session row: the active orders that
        # existed before checkout, so a later lookup never mistakes an old order for this one.
        self.memory = memory if memory is not None else {}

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

    # ---- cart ---------------------------------------------------------------------------

    async def create_cart(self, items: list[RetailerCartItem]) -> RetailerCart:
        """Preview only: read the live cart and say what the approved update would replace.

        Nothing is changed. The total is estimated from search prices; Swiggy sets the real
        one when the cart is updated.
        """
        live = await self.client.call_tool("get_cart", {})
        wanted = {item.product.retailer_variant_id for item in items}
        replaces = [
            f"{line.get('quantity', 1)} x {line.get('itemName', 'item')}"
            for line in live.get("items", []) or []
            if line.get("spinId") not in wanted
        ]
        total = sum((item.line_total for item in items), Decimal(0))
        return RetailerCart(
            retailer=self.retailer,
            items=items,
            payable_amount=total,
            cart_version=_version("preview", self.address_id, _item_key(items)),
            live=True,
            estimated=True,
            replaces=replaces,
            notices=["Estimated from search prices. Swiggy sets the final total after the update."],
            address_id=self.address_id,
        )

    async def update_cart(self, items: list[RetailerCartItem], approval_id: str) -> RetailerCart:
        """Replace the live cart with exactly the approved items, then read it back."""
        if not approval_id:
            raise ValueError("A cart update needs an approval")
        desired = [
            {
                "spinId": item.product.retailer_variant_id,
                "skuId": item.product.retailer_product_id,
                "quantity": item.quantity,
            }
            for item in items
        ]
        if any(not line["spinId"] for line in desired):
            raise SwiggyError("A selected product has no Swiggy variant id; search again")
        updated, live = await self.client.call_tools(
            [
                ("update_cart", {"selectedAddressId": self._address(), "items": desired}),
                ("get_cart", {}),
            ],
            timeout=45.0,
        )
        notices = []
        for gone in updated.get("removedOutOfStockItems", []) or []:
            name = gone.get("itemName", "An item") if isinstance(gone, dict) else str(gone)
            notices.append(f"{name} was out of stock and removed.")
        # A reduced quantity shows on its own line in the cart, as that item's note.
        cart = self._map_cart(live, extra_notices=notices, fallback_items=items)
        return await self._settle_address(cart, live)

    async def get_cart(
        self, cart_version: str, fallback: RetailerCart | None = None
    ) -> RetailerCart | None:
        """Always the live cart: Swiggy owns it, so a stored snapshot is never trusted."""
        live = await self.client.call_tool("get_cart", {})
        if live.get("cartAbsent"):
            return None
        cart = self._map_cart(live, fallback_items=fallback.items if fallback else [])
        return await self._settle_address(cart, live)

    async def _settle_address(self, cart: RetailerCart, live: dict) -> RetailerCart:
        """The cart's address id differs from the one you picked: is it another address?

        Swiggy's cart can name the same place by another id and in a shorter form. It counts
        as the same only when its id is not one of your other saved addresses and every word of
        its address is in the one you picked. Anything else, or a failed lookup, stays flagged.
        """
        if not cart.address_mismatch:
            return cart
        try:
            data = await self.client.call_tool("get_addresses", {"page": 1, "pageSize": 10})
        except (SwiggyError, httpx.HTTPError):
            return cart
        saved = {
            str(item.get("id")): str(item.get("addressLine") or "")
            for item in data.get("addresses", []) or []
            if isinstance(item, dict)
        }
        picked = saved.get(str(self.address_id), "")
        details = live.get("selectedAddressDetails") or {}
        shown = _address_words(f"{details.get('address') or ''} {details.get('area') or ''}")
        if (
            _cart_address_ids(live) & set(saved)
            or len(shown) < 4  # too little to recognise a place by
            or not shown <= _address_words(picked)
        ):
            return cart
        return cart.model_copy(
            update={
                "address_mismatch": False,
                "address_label": picked,
                "notices": [*cart.notices, SHORT_ADDRESS_NOTE],
            }
        )

    def _map_cart(
        self,
        live: dict,
        extra_notices: list[str] | None = None,
        fallback_items: list[RetailerCartItem] | None = None,
    ) -> RetailerCart:
        known = {item.product.retailer_variant_id: item.product for item in (fallback_items or [])}
        asked = {item.product.retailer_variant_id: item.quantity for item in (fallback_items or [])}
        earlier = {item.product.retailer_variant_id: item.note for item in (fallback_items or [])}
        items = []
        for line in live.get("items", []) or []:
            spin_id, sku_id = line.get("spinId"), line.get("skuId")
            if not isinstance(spin_id, str) or not isinstance(sku_id, str):
                continue
            quantity = max(1, min(50, int(line.get("quantity") or 1)))
            price = _decimal(line.get("discountedFinalPrice", line.get("mrp", 0)))
            base = known.get(spin_id)
            available = bool(line.get("isInStockAndAvailable", True))
            product = ProductCandidate(
                retailer=self.retailer,
                retailer_product_id=sku_id,
                retailer_variant_id=spin_id,
                ingredient_name=base.ingredient_name if base else str(line.get("itemName", "")),
                display_name=str(line.get("itemName") or (base.display_name if base else sku_id)),
                brand=base.brand if base else None,
                pack_quantity=base.pack_quantity if base else Decimal(1),
                pack_unit=base.pack_unit if base else str(line.get("itemVariant") or "pack"),
                available=available,
                confidence=Decimal(1),
                reason="In your Swiggy cart",
                unit_price=max(price, Decimal(0)),
            )
            # A note from the update (such as a reduced quantity) stays on later read-backs.
            note = _line_note(line, quantity, asked.get(spin_id), available) or earlier.get(spin_id)
            items.append(
                RetailerCartItem(
                    product=product, quantity=quantity, line_total=price * quantity, note=note
                )
            )
        breakdown = live.get("billBreakdown") or {}
        to_pay = breakdown.get("toPay") or {}
        payable = _money(to_pay.get("value")) or _money(live.get("cartTotalAmount")) or Decimal(0)
        # Swiggy's own lines up to its total; the total itself is shown once, as To pay.
        bill_lines = [
            BillLine(label=str(row.get("label", "")), value=str(row.get("value", "")))
            for row in breakdown.get("lineItems", []) or []
            if isinstance(row, dict)
        ]
        notices = list(extra_notices or [])
        for line in live.get("unserviceableItems", []) or []:
            notices.append(f"{line.get('itemName', 'An item')} can't be delivered to this address.")
        for key in ("addressWarning",):
            if live.get(key):
                notices.append(str(live[key]))
        warning = live.get("cartWarning") or {}
        if warning.get("message"):
            notices.append(str(warning["message"]))
        details = live.get("selectedAddressDetails") or {}
        selected = live.get("selectedAddress")
        if isinstance(selected, dict):
            selected = selected.get("id") or selected.get("addressId")
        cart_ids = _cart_address_ids(live)
        address_id = (str(selected) if selected else None) or details.get("id") or self.address_id
        mismatch = bool(self.address_id and cart_ids and str(self.address_id) not in cart_ids)
        label = ", ".join(
            str(part)
            for part in (details.get("name"), details.get("address"), details.get("area"))
            if part
        )
        return RetailerCart(
            retailer=self.retailer,
            items=items,
            payable_amount=payable,
            # The version changes whenever the live cart, its total or its address changes,
            # which invalidates an earlier approval.
            cart_version=_version(live.get("cartId"), address_id, _live_key(live), str(payable)),
            live=True,
            bill_lines=bill_lines,
            notices=_unique(notices),
            address_id=address_id,
            address_label=label or None,
            address_mismatch=mismatch,
        )

    # ---- payment and checkout --------------------------------------------------------------

    async def get_payment_options(self) -> list[PaymentOption]:
        data = await self.client.call_tool("get_payment_options", {})
        options: list[PaymentOption] = []
        platforms = data.get("platforms") or {}
        for method in (platforms.get("desktop") or {}).get("methods", []) or []:
            if method.get("enabled") is False or method.get("kind") != "qr":
                continue
            options.append(
                PaymentOption(
                    key="upi_qr",
                    label="UPI: scan a QR code with your phone",
                    method="UPI",
                    qr=True,
                    note="Opens a payment page with a QR code. Best on a laptop.",
                )
            )
            break
        for method in (platforms.get("mobile") or {}).get("methods", []) or []:
            app_id = method.get("id")
            if method.get("enabled") is False or method.get("kind") != "intent" or not app_id:
                continue
            options.append(
                PaymentOption(
                    key=f"upi:{app_id}",
                    label=f"UPI: {method.get('displayName') or app_id}",
                    method="UPI",
                    intent_app=str(app_id),
                    note="Opens the UPI app; works best on a phone.",
                )
            )
        cod = data.get("cod") or {}
        if cod.get("available"):
            cod_method = cod.get("id") if cod.get("id") in {"Cash", "COD"} else "COD"
            options.append(
                PaymentOption(
                    key="cod",
                    label=str(cod.get("displayName") or "Cash on delivery"),
                    method=cod_method,
                )
            )
        money = data.get("swiggyMoney") or {}
        if money.get("available"):
            options.append(
                PaymentOption(
                    key="swiggypay",
                    label=str(money.get("displayName") or "Swiggy Money"),
                    method="SwiggyPay",
                    note="Debits your Swiggy Money balance at once.",
                )
            )
        return options

    async def checkout(
        self, cart: RetailerCart, approval_id: str, cart_version: str, payment: PaymentOption
    ) -> OrderResult:
        if not approval_id or cart.cart_version != cart_version:
            raise ValueError("Checkout approval does not match the cart")
        options: dict[str, object] = {}
        if payment.intent_app:
            options["intentApp"] = payment.intent_app
        if payment.qr:
            options["generateUPIQR"] = True
        await self.note_open_orders()
        # Never sets confirmDuplicate: a duplicate warning goes back to the user instead.
        data = await self.client.call_tools(
            [
                (
                    "checkout",
                    {"addressId": self._address(), "paymentMethod": payment.method, **options},
                )
            ],
            timeout=60.0,
        )
        return _order_result(data[0])

    async def note_open_orders(self) -> int:
        """Record the active Instamart orders once, so a later new one can be told apart.

        Kept from the first call: if you hand the cart to the Swiggy app and then come back,
        an order you placed there in between still counts as new.
        """
        if "orders_before" not in self.memory:
            before = await self.client.call_tool(
                "get_orders", {"count": 10, "orderType": "INSTAMART", "activeOnly": True}
            )
            self.memory["orders_before"] = [
                str(order.get("orderId")) for order in before.get("orders", []) or []
            ]
        return len(self.memory["orders_before"])

    async def find_new_order(self, cart: RetailerCart) -> OrderResult | None:
        """Read-only: an active Instamart order placed in the Swiggy app after the hand-off.

        Prefers one whose total matches the verified cart. A new order with another total
        (you changed the cart or the tip in the app) is returned with a note saying so.
        """
        before = self.memory.get("orders_before")
        if before is None:
            return None
        data = await self.client.call_tool(
            "get_orders", {"count": 10, "orderType": "INSTAMART", "activeOnly": True}
        )
        fresh = [
            order
            for order in data.get("orders", []) or []
            if str(order.get("orderId")) not in before
        ]
        if not fresh:
            return None
        exact = [
            order
            for order in fresh
            if (total := _money(order.get("totalAmount"))) is not None
            and abs(total - cart.payable_amount) < 1
        ]
        order = (exact or fresh)[0]
        total = _money(order.get("totalAmount"))
        note = None
        if not exact:
            note = (
                f"A new Swiggy order appeared with a total of ₹{total}, not the "
                f"₹{cart.payable_amount} you verified here. If you changed the cart in the app, "
                "this is probably it."
            )
        return OrderResult(
            order_id=str(order.get("orderId")),
            status=str(order.get("status") or order.get("currentStatus") or "PLACED"),
            delivery_status=str(order.get("currentStatus") or "PLACED"),
            message=note or order.get("statusMessage"),
        )

    async def get_order_by_approval(
        self, approval_id: str, cart: RetailerCart | None = None
    ) -> OrderResult | None:
        """After an ambiguous checkout: look for the active Instamart order it made.

        Swiggy gives no idempotency key, so this looks for an active order that did not exist
        before checkout and whose total matches the approved cart's. No match means unknown,
        never "safe to retry".
        """
        before = self.memory.get("orders_before")
        if cart is None or before is None:
            return None
        data = await self.client.call_tool(
            "get_orders", {"count": 10, "orderType": "INSTAMART", "activeOnly": True}
        )
        for order in data.get("orders", []) or []:
            total = _money(order.get("totalAmount"))
            if str(order.get("orderId")) in before:
                continue
            if total is not None and abs(total - cart.payable_amount) < 1:
                return OrderResult(
                    order_id=str(order.get("orderId")),
                    status=str(order.get("status") or order.get("currentStatus") or "PLACED"),
                    delivery_status=str(order.get("currentStatus") or "PLACED"),
                    message=order.get("statusMessage"),
                )
        return None

    async def check_payment(self, order_id: str, payment_ref: dict) -> PaymentStatus:
        paas_id = payment_ref.get("paas_id")
        if not paas_id:
            raise SwiggyError("This order has no UPI payment to check")
        data = await self.client.call_tool(
            "check_payment_status", {"paasId": paas_id, "orderId": order_id}
        )
        status = PaymentStatus(
            terminal=bool(data.get("terminal")),
            success=bool(data.get("isTerminalSuccess")),
            failure=bool(data.get("isTerminalFailure")),
            confirmed=bool(data.get("confirmed")),
            order_status=data.get("orderStatus") or data.get("status"),
            message=data.get("message"),
        )
        if status.success and not status.confirmed:
            # Swiggy says: confirm only after a terminal success that wasn't auto-confirmed.
            arguments = {"orderId": order_id, "paasId": paas_id}
            if payment_ref.get("transaction_id"):
                arguments["transactionId"] = payment_ref["transaction_id"]
            confirmed = await self.client.call_tool("confirm_order", arguments)
            status = status.model_copy(
                update={
                    "confirmed": confirmed.get("result") == "success",
                    "order_status": confirmed.get("orderStatus") or status.order_status,
                }
            )
        return status


SHORT_ADDRESS_NOTE = (
    "Swiggy's cart shows a shorter form of this address. Paying here sends the order to the full "
    "address above. If you finish in the Swiggy app, check the address there."
)


def _cart_address_ids(live: dict) -> set[str]:
    selected = live.get("selectedAddress")
    if isinstance(selected, dict):
        selected = selected.get("id") or selected.get("addressId")
    details = live.get("selectedAddressDetails") or {}
    return {str(x) for x in (selected, details.get("id")) if x not in (None, "")}


def _address_words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))


def _unique(notices: list[str]) -> list[str]:
    """Drop repeats, including ones that differ only in the apostrophe Swiggy used."""
    seen: set[str] = set()
    out = []
    for notice in notices:
        key = notice.replace("\u2019", "'").strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(notice.replace("\u2019", "'"))
    return out


def _line_note(line: dict, quantity: int, asked: int | None, available: bool) -> str | None:
    """Swiggy's per-line messages in plain words, only when they change this order.

    Swiggy attaches a stock or per-order limit message to many lines even when the
    quantity is well inside it; those are dropped.
    """
    if not available:
        return "Out of stock on Swiggy right now; it won't be in the order."
    message = str(line.get("maxQuantityMessage") or "")
    limit = re.search(r"\d+", message)
    if asked and quantity < asked:
        return (
            f"You picked {asked}; Swiggy could add only {quantity}, so the cart holds {quantity}."
        )
    if limit and quantity >= int(limit.group()):
        return f"Swiggy allows at most {limit.group()} of this per order."
    return None


def _money(value: object) -> Decimal | None:
    """'₹1,234.50' or 1234.5 -> Decimal('1234.50'); None when there's no number."""
    if value is None:
        return None
    cleaned = re.sub(r"[^0-9.]", "", str(value))
    if not cleaned:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _item_key(items: list[RetailerCartItem]) -> str:
    return "|".join(sorted(f"{item.product.retailer_variant_id}:{item.quantity}" for item in items))


def _live_key(live: dict) -> str:
    return "|".join(
        sorted(
            f"{line.get('spinId')}:{line.get('quantity')}" for line in live.get("items", []) or []
        )
    )


def _version(*parts: object) -> str:
    return hashlib.sha256("|".join(str(part) for part in parts).encode()).hexdigest()[:16]


def _order_result(data: dict) -> OrderResult:
    if isinstance(data.get("orders"), list):
        orders = data["orders"]
        ids = ",".join(str(order.get("orderId")) for order in orders if order.get("orderId"))
        ok = bool(data.get("allSucceeded"))
        return OrderResult(
            order_id=ids[:80] or "unknown",
            status="ORDER_CONFIRMED" if ok else "PARTIAL",
            delivery_status="PLACED" if ok else "CHECK_SWIGGY",
            message=None
            if ok
            else f"{data.get('successCount', 0)} of {data.get('orderCount', len(orders))} orders placed",
        )
    status = str(data.get("status") or "PLACED")
    payment = None
    if status == "PENDING_PAYMENT":
        payment = PendingPayment(
            paas_id=str(data.get("paasId") or ""),
            transaction_id=data.get("transactionId"),
            upi_intent_url=data.get("upiIntentUrl"),
            bridge_url=data.get("bridgeUrl"),
            is_qr=bool(data.get("isQrFlow")),
            poll_interval_seconds=int(
                data.get("pollingIntervalSeconds") or data.get("pollIntervalSeconds") or 5
            ),
            max_poll_seconds=int(
                data.get("maxPollingTimeSeconds") or data.get("maxPollSeconds") or 300
            ),
        )
    return OrderResult(
        order_id=str(data.get("orderId") or "unknown"),
        status="ORDER_CONFIRMED" if status not in {"PENDING_PAYMENT", "FAILED"} else status,
        delivery_status="AWAITING_PAYMENT" if payment else "PLACED",
        payment=payment,
    )
