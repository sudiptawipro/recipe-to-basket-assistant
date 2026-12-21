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


class RetailerCart(BaseModel):
    retailer: Retailer
    items: list[RetailerCartItem]
    payable_amount: Decimal
    cart_version: str


class IngredientProductResults(BaseModel):
    ingredient_name: str
    missing_quantity: Decimal
    unit: str
    candidates: list[ProductCandidate]


class OrderResult(BaseModel):
    order_id: str
    status: str
    delivery_status: str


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
