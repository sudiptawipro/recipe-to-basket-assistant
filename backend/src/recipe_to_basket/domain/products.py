import math
import re
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field


class Retailer(StrEnum):
    SWIGGY_INSTAMART = "swiggy_instamart"
    ZEPTO = "zepto"


class ProductCandidate(BaseModel):
    retailer: Retailer
    retailer_product_id: str
    retailer_variant_id: str | None = None
    ingredient_name: str
    display_name: str
    brand: str | None = None
    pack_quantity: Decimal = Field(gt=0)
    pack_unit: str
    available: bool
    confidence: Decimal = Field(ge=0, le=1)
    reason: str
    unit_price: Decimal = Field(ge=0)
    recommended_quantity: int | None = Field(default=None, ge=1, le=50)
    estimated_total: Decimal | None = Field(default=None, ge=0)


class CartSelection(BaseModel):
    retailer_product_id: str = Field(min_length=1)
    quantity: int = Field(ge=1, le=50)


class RetailerCartItem(BaseModel):
    product: ProductCandidate
    quantity: int = Field(ge=1, le=50)
    line_total: Decimal


class BillLine(BaseModel):
    label: str
    value: str


class RetailerCart(BaseModel):
    retailer: Retailer
    items: list[RetailerCartItem]
    payable_amount: Decimal
    cart_version: str
    # Live retailers only. Empty for the mock.
    live: bool = False
    estimated: bool = False  # True when the total comes from search prices, before the update
    bill_lines: list[BillLine] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
    replaces: list[str] = Field(default_factory=list)  # items in the live cart that would go
    address_id: str | None = None
    address_label: str | None = None


class IngredientProductResults(BaseModel):
    ingredient_name: str
    missing_quantity: Decimal
    unit: str
    candidates: list[ProductCandidate]
    # The agent's suggestion, shown pre-selected. The person still confirms the products.
    pick_product_id: str | None = None
    pick_quantity: int | None = None
    pick_reason: str | None = None


class PaymentOption(BaseModel):
    """One way to pay that the retailer offers for the current cart."""

    key: str  # stable id the user's approval is bound to
    label: str
    method: str  # the retailer's payment group, e.g. UPI, COD, SwiggyPay
    intent_app: str | None = None
    qr: bool = False
    note: str | None = None


class PendingPayment(BaseModel):
    paas_id: str
    transaction_id: str | None = None
    upi_intent_url: str | None = None
    bridge_url: str | None = None
    is_qr: bool = False
    poll_interval_seconds: int = 5
    max_poll_seconds: int = 300


class OrderResult(BaseModel):
    order_id: str
    status: str
    delivery_status: str
    payment: PendingPayment | None = None
    message: str | None = None


class PaymentStatus(BaseModel):
    terminal: bool
    success: bool
    failure: bool
    confirmed: bool
    order_status: str | None = None
    message: str | None = None


def rank_product_candidates(
    candidates: list[ProductCandidate],
    ingredient_name: str,
    required_quantity: Decimal,
    required_unit: str,
    limit: int = 5,
) -> list[ProductCandidate]:
    """Sort live or mock variants by match, availability, pack fit, and estimated spend."""
    from recipe_to_basket.domain.ingredients import convert

    tokens = set(re.findall(r"[a-z0-9]+", ingredient_name.casefold()))
    ranked: list[tuple[tuple[object, ...], ProductCandidate]] = []
    for candidate in candidates:
        name_tokens = set(re.findall(r"[a-z0-9]+", candidate.display_name.casefold()))
        overlap = len(tokens & name_tokens) / max(len(tokens), 1)
        pack_in_required_unit = convert(candidate.pack_quantity, candidate.pack_unit, required_unit)
        compatible = pack_in_required_unit is not None and pack_in_required_unit > 0
        if compatible:
            packs = min(50, max(1, math.ceil(required_quantity / pack_in_required_unit)))
            excess = pack_in_required_unit * packs - required_quantity
            spend = candidate.unit_price * packs
        else:
            packs, excess, spend = 1, Decimal("Infinity"), candidate.unit_price
        updated = candidate.model_copy(
            update={"recommended_quantity": packs, "estimated_total": spend}
        )
        ranked.append(((not candidate.available, -overlap, not compatible, excess, spend), updated))
    ranked.sort(key=lambda row: row[0])
    return [candidate for _, candidate in ranked[:limit]]
