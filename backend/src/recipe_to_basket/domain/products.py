import math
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
    image_url: str | None = None


class CartSelection(BaseModel):
    retailer_product_id: str = Field(min_length=1)
    quantity: int = Field(ge=1, le=50)


class RetailerCartItem(BaseModel):
    product: ProductCandidate
    quantity: int = Field(ge=1, le=50)
    line_total: Decimal
    # A plain-words note from the retailer about this one line, such as a stock limit.
    note: str | None = None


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
    # The live cart is set to another delivery address than the one you chose here.
    address_mismatch: bool = False


class IngredientProductResults(BaseModel):
    ingredient_name: str
    missing_quantity: Decimal
    unit: str
    candidates: list[ProductCandidate]
    # The agent's suggestion, shown pre-selected. The person still confirms the products.
    pick_product_id: str | None = None
    pick_quantity: int | None = None
    pick_reason: str | None = None
    # Plain-code best value: the in-stock match that covers the amount for the least spend.
    best_value_product_id: str | None = None
    best_value_quantity: int | None = None
    best_value_note: str | None = None
    # True when the shop returned nothing whose name matches this ingredient.
    not_available: bool = False
    hidden: int = 0  # results dropped because their name did not match
    query: str | None = None  # the search text used, when it differs from the name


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
    """Keep products whose name matches the ingredient, then sort by stock, match, pack fit
    and spend. A product that does not match is dropped, never shown as an option."""
    from recipe_to_basket.domain.matching import main_word, match_score

    head = main_word(ingredient_name) or ingredient_name
    ranked: list[tuple[tuple[object, ...], ProductCandidate]] = []
    for candidate in candidates:
        score = match_score(ingredient_name, f"{candidate.brand or ''} {candidate.display_name}")
        if score == 0:
            continue
        need, pack_in_required_unit = _fit(
            candidate, ingredient_name, required_quantity, required_unit
        )
        compatible = pack_in_required_unit is not None and pack_in_required_unit > 0
        if compatible:
            packs = _packs(need, pack_in_required_unit)
            excess = pack_in_required_unit * packs - need
            spend = candidate.unit_price * packs
        else:
            packs, excess, spend = 1, Decimal("Infinity"), candidate.unit_price
        updated = candidate.model_copy(
            update={
                "recommended_quantity": packs,
                "estimated_total": spend,
                "confidence": score,
                "reason": "Name matches the ingredient"
                if score == 1
                else f"Name matches {head}, a close fit",
            }
        )
        ranked.append(((not candidate.available, -score, not compatible, spend, excess), updated))
    ranked.sort(key=lambda row: row[0])
    return [candidate for _, candidate in ranked[:limit]]


def _packs(need: Decimal, pack: Decimal) -> int:
    """Whole packs that cover the need, within the 1 to 50 a cart line allows."""
    return min(50, max(1, math.ceil(need / pack)))


class BasketLine(BaseModel):
    """One product the agent is considering for one ingredient, and the amount needed."""

    ingredient_name: str
    missing_quantity: Decimal
    unit: str
    product: ProductCandidate


class BasketLineCost(BaseModel):
    ingredient_name: str
    retailer_product_id: str
    packs: int
    line_total: Decimal
    # Said when the pack count is a guess or falls short, so nobody reads it as exact.
    note: str | None = None


class BasketCost(BaseModel):
    lines: list[BasketLineCost]
    total: Decimal


def basket_cost(lines: list[BasketLine]) -> BasketCost:
    """Whole packs needed for each line, what each costs, and the total."""
    costs = []
    for line in lines:
        need, pack = _fit(line.product, line.ingredient_name, line.missing_quantity, line.unit)
        note = None
        if pack is None or pack <= 0:
            packs = 1
            note = f"sold by {line.product.pack_unit}, needed in {line.unit}: 1 pack assumed"
        else:
            packs = _packs(need, pack)
            if pack * packs < need:
                note = f"{packs} packs is the most allowed and does not cover the amount"
        if not line.product.available:
            note = "out of stock" + (f"; {note}" if note else "")
        costs.append(
            BasketLineCost(
                ingredient_name=line.ingredient_name,
                retailer_product_id=line.product.retailer_product_id,
                packs=packs,
                line_total=line.product.unit_price * packs,
                note=note,
            )
        )
    return BasketCost(lines=costs, total=sum((c.line_total for c in costs), Decimal(0)))


def _fit(
    candidate: ProductCandidate, ingredient_name: str, quantity: Decimal, unit: str
) -> tuple[Decimal, Decimal | None]:
    """The need and one pack in the same unit: the recipe's unit, or grams for counted items
    such as onions when the pack is sold by weight. The pack is None when they can't meet."""
    from recipe_to_basket.domain.ingredients import convert
    from recipe_to_basket.domain.matching import approx_grams

    pack = convert(candidate.pack_quantity, candidate.pack_unit, unit)
    if pack is not None:
        return quantity, pack
    grams = approx_grams(ingredient_name, quantity, unit)
    pack_grams = convert(candidate.pack_quantity, candidate.pack_unit, "g")
    if grams is not None and pack_grams is not None:
        return grams, pack_grams
    return quantity, None


def best_value(
    ranked: list[ProductCandidate],
    required_quantity: Decimal,
    required_unit: str,
    ingredient_name: str = "",
) -> tuple[ProductCandidate, str] | None:
    """The in-stock match that covers the amount for the least spend, and why, in words."""
    options = []
    skipped = 0
    for candidate in ranked:
        if not candidate.available:
            continue
        need, pack = _fit(candidate, ingredient_name, required_quantity, required_unit)
        if pack is None or pack <= 0:
            skipped += 1  # sold in a unit we can't compare with the recipe's, e.g. grams vs pieces
            continue
        packs = candidate.recommended_quantity or 1
        options.append((candidate.unit_price * packs, pack * packs - need, candidate))
    if not options or (skipped and len(options) == 1):
        return None  # nothing to compare, so no pack is called best value
    spend, _, choice = min(options, key=lambda row: (row[0], row[1]))
    packs = choice.recommended_quantity or 1
    size = f"{_plain(choice.pack_quantity)} {choice.pack_unit}"
    need = f"{_plain(required_quantity)} {required_unit}"
    if convert_unit_mismatch(choice, required_unit):
        need += " (about the weight of that many)"
    # Say "lowest spend" only when every in-stock pack could be compared.
    claim = (
        "the lowest spend"
        if not skipped
        else f"the lowest spend of the packs sold by {required_unit}"
    )
    return choice, f"{packs} x {size} covers {need} for Rs {_plain(spend)}, {claim}"


def _plain(value: Decimal) -> str:
    text = f"{value.normalize():f}"
    return text


def convert_unit_mismatch(candidate: ProductCandidate, required_unit: str) -> bool:
    from recipe_to_basket.domain.ingredients import convert

    return convert(candidate.pack_quantity, candidate.pack_unit, required_unit) is None
