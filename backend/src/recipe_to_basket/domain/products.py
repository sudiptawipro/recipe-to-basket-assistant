from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field


class Retailer(StrEnum):
    SWIGGY_INSTAMART = "swiggy_instamart"
    ZEPTO = "zepto"


class ProductCandidate(BaseModel):
    retailer: Retailer
    retailer_product_id: str
    ingredient_name: str
    display_name: str
    brand: str | None = None
    pack_quantity: Decimal = Field(gt=0)
    pack_unit: str
    available: bool
    confidence: Decimal = Field(ge=0, le=1)
    reason: str
    unit_price: Decimal = Field(ge=0)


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
