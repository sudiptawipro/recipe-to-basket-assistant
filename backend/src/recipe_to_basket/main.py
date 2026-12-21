import hashlib
import hmac
import logging
import re
import secrets
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from recipe_to_basket.agent.tools import Harness, ToolDeniedError, ToolLimitError, build_registry
from recipe_to_basket.agent.workflow import WorkflowState, transition
from recipe_to_basket.domain.ingredients import (
    MissingIngredient,
    PantryItem,
    calculate_missing,
    canonical_name,
    canonical_unit,
    normalise_ingredient,
)
from recipe_to_basket.domain.products import (
    CartSelection,
    IngredientProductResults,
    OrderResult,
    ProductCandidate,
    Retailer,
    RetailerCart,
    RetailerCartItem,
    rank_product_candidates,
)
from recipe_to_basket.domain.recipes import CreateSessionRequest, Recipe, RecipeSession
from recipe_to_basket.integrations.llm import recipe_provider
from recipe_to_basket.integrations.retailers import retailer_adapter
from recipe_to_basket.integrations.swiggy_mcp import SwiggyError, swiggy_mcp
from recipe_to_basket.persistence.audit import make_tool_audit_sink
from recipe_to_basket.persistence.database import get_db
from recipe_to_basket.persistence.models import PantryItemRow, ProductMatchRow, ShoppingSessionRow
from recipe_to_basket.services.recipe_extraction import extract_recipe, parse_ingredient_text

app = FastAPI(title="Recipe-to-Basket Assistant API", version="0.1.0")
logger = logging.getLogger(__name__)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"chrome-extension://[a-p]{32}",
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Content-Type"],
)
LOCAL_USER_ID = "local-user"
_APPROVAL_HASH_KEY = secrets.token_bytes(32)
MAX_TOOL_CALLS_PER_REQUEST = 8


class SwiggyAddress(BaseModel):
    id: str
    label: str


@app.get("/api/v1/retailers/swiggy/connect", tags=["retailers"])
async def swiggy_connect() -> RedirectResponse:
    try:
        return RedirectResponse(await swiggy_mcp.begin_authorization(), status_code=303)
    except Exception as error:
        logger.warning("Swiggy authorization could not start (%s)", type(error).__name__)
        raise HTTPException(status_code=502, detail="Could not start Swiggy sign-in") from error


@app.get("/api/v1/retailers/swiggy/callback", response_class=HTMLResponse, tags=["retailers"])
async def swiggy_callback(
    code: str | None = None, state: str | None = None, error: str | None = None
) -> str:
    if error:
        return (
            "<h2>Swiggy sign-in was not completed.</h2><p>Close this tab and try Connect again.</p>"
        )
    if not code or not state:
        raise HTTPException(status_code=400, detail="Swiggy callback is missing authorization data")
    try:
        await swiggy_mcp.finish_authorization(code, state)
    except Exception as exception:
        logger.warning("Swiggy authorization failed (%s)", type(exception).__name__)
        raise HTTPException(
            status_code=400, detail="Swiggy sign-in failed; start Connect again"
        ) from exception
    return "<h2>Swiggy connected</h2><p>Return to Recipe to Basket and refresh saved addresses. You can close this tab.</p>"


@app.get("/api/v1/retailers/swiggy/status", tags=["retailers"])
async def swiggy_status() -> dict[str, bool]:
    return {"connected": swiggy_mcp.connected}


@app.get(
    "/api/v1/retailers/swiggy/addresses", response_model=list[SwiggyAddress], tags=["retailers"]
)
async def swiggy_addresses() -> list[SwiggyAddress]:
    try:
        result = await swiggy_mcp.call_tool("get_addresses", {"page": 1, "pageSize": 10})
        return [
            SwiggyAddress(id=item["id"], label=item.get("addressLine", "Saved Swiggy address"))
            for item in result.get("addresses", [])
            if isinstance(item.get("id"), str)
        ]
    except SwiggyError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.exception_handler(ToolDeniedError)
async def tool_denied(_: Request, __: ToolDeniedError) -> JSONResponse:
    return JSONResponse(
        status_code=409, content={"detail": "This step is not available in the current state"}
    )


@app.exception_handler(ToolLimitError)
async def tool_limit(_: Request, __: ToolLimitError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": "Tool-call limit reached"})


def _harness(db: Session, session: ShoppingSessionRow) -> Harness:
    """One bounded, audited harness per request.

    Every tool runs only in the workflow states its spec allows, whatever the route does.
    The adapter is looked up per request so tests can swap it.
    """
    adapter = (
        retailer_adapter(Retailer(session.selected_retailer)) if session.selected_retailer else None
    )
    return Harness(
        build_registry(adapter),
        max_calls=MAX_TOOL_CALLS_PER_REQUEST,
        audit_sink=make_tool_audit_sink(db, session.id),
    )


def _pantry(db: Session) -> list[PantryItem]:
    rows = db.scalars(select(PantryItemRow).where(PantryItemRow.user_id == LOCAL_USER_ID)).all()
    return [
        PantryItem(name=row.canonical_name, quantity=row.quantity, unit=row.unit) for row in rows
    ]


async def _missing_via_harness(
    harness: Harness, session: ShoppingSessionRow, db: Session, assume_none: bool = False
) -> list[MissingIngredient]:
    result = await harness.call(
        "calculate_missing_ingredients",
        {
            "ingredients": Recipe.model_validate(session.recipe).ingredients,
            "pantry": _pantry(db),
            "assume_none": assume_none,
        },
        WorkflowState(session.state),
    )
    return result.items


class HealthResponse(BaseModel):
    status: str


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    return HealthResponse(status="ok")


@app.post("/api/v1/sessions", response_model=RecipeSession, status_code=201, tags=["sessions"])
async def create_session(
    request: CreateSessionRequest, db: Session = Depends(get_db)
) -> RecipeSession:
    try:
        if request.dish:
            provider = recipe_provider()
            recipe = await provider.create_recipe(request.dish, request.servings)
        else:
            recipe = await extract_recipe(str(request.recipe_url))
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail="Could not produce a valid recipe") from error
    except Exception as error:
        # Log the reason so local runs can be debugged; provider errors carry no API key.
        logger.error(
            "Recipe provider or source failed (%s: %s)", type(error).__name__, str(error)[:300]
        )
        raise HTTPException(status_code=502, detail="Recipe provider or source failed") from error
    initial_state = transition(
        transition(WorkflowState.REQUEST_RECEIVED, WorkflowState.RECIPE_READY),
        WorkflowState.INGREDIENTS_AWAITING_CONFIRMATION,
    )
    row = ShoppingSessionRow(
        id=str(uuid4()),
        user_id=LOCAL_USER_ID,
        state=initial_state.value,
        recipe=recipe.model_dump(mode="json"),
    )
    db.add(row)
    db.commit()
    return RecipeSession(session_id=row.id, state=row.state, recipe=recipe)


@app.get("/api/v1/sessions/{session_id}", response_model=RecipeSession, tags=["sessions"])
async def get_session(session_id: str, db: Session = Depends(get_db)) -> RecipeSession:
    row = db.get(ShoppingSessionRow, session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return RecipeSession(
        session_id=row.id, state=row.state, recipe=Recipe.model_validate(row.recipe)
    )


class ConfirmRecipeRequest(BaseModel):
    recipe: Recipe


@app.post(
    "/api/v1/sessions/{session_id}/recipe/confirm", response_model=RecipeSession, tags=["sessions"]
)
async def confirm_recipe(
    session_id: str, request: ConfirmRecipeRequest, db: Session = Depends(get_db)
) -> RecipeSession:
    row = db.get(ShoppingSessionRow, session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Session not found")

    def confirmed_ingredient(item):
        if not item.source_text:
            return normalise_ingredient(item)
        parsed = parse_ingredient_text(item.source_text)
        if parsed.quantity is None and item.quantity is not None:
            parsed = item.model_copy(update={"name": item.name})
        return normalise_ingredient(parsed)

    confirmed_recipe = request.recipe.model_copy(
        update={"ingredients": [confirmed_ingredient(item) for item in request.recipe.ingredients]}
    )
    try:
        row.state = transition(WorkflowState(row.state), WorkflowState.INGREDIENTS_CONFIRMED).value
    except (ValueError, KeyError) as error:
        raise HTTPException(
            status_code=409, detail="Recipe cannot be confirmed in the current workflow state"
        ) from error
    row.recipe = confirmed_recipe.model_dump(mode="json")
    db.commit()
    return RecipeSession(session_id=row.id, state=row.state, recipe=confirmed_recipe)


class PantryItemRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    quantity: Decimal = Field(ge=0)
    unit: str | None = Field(default=None, max_length=32)


class PantryItemResponse(PantryItemRequest):
    id: int


@app.get("/api/v1/pantry", response_model=list[PantryItemResponse], tags=["pantry"])
def get_pantry(db: Session = Depends(get_db)) -> list[PantryItemResponse]:
    rows = db.scalars(
        select(PantryItemRow)
        .where(PantryItemRow.user_id == LOCAL_USER_ID)
        .order_by(PantryItemRow.canonical_name)
    ).all()
    return [
        PantryItemResponse(id=row.id, name=row.canonical_name, quantity=row.quantity, unit=row.unit)
        for row in rows
    ]


@app.post("/api/v1/pantry", response_model=PantryItemResponse, status_code=201, tags=["pantry"])
def add_pantry_item(
    request: PantryItemRequest, db: Session = Depends(get_db)
) -> PantryItemResponse:
    row = PantryItemRow(
        user_id=LOCAL_USER_ID,
        canonical_name=canonical_name(request.name),
        quantity=request.quantity,
        unit=canonical_unit(request.unit),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return PantryItemResponse(
        id=row.id, name=row.canonical_name, quantity=row.quantity, unit=row.unit
    )


@app.put("/api/v1/pantry/{item_id}", response_model=PantryItemResponse, tags=["pantry"])
def update_pantry_item(
    item_id: int, request: PantryItemRequest, db: Session = Depends(get_db)
) -> PantryItemResponse:
    row = db.scalar(
        select(PantryItemRow).where(
            PantryItemRow.id == item_id, PantryItemRow.user_id == LOCAL_USER_ID
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Pantry item not found")
    row.canonical_name, row.quantity, row.unit = (
        canonical_name(request.name),
        request.quantity,
        canonical_unit(request.unit),
    )
    db.commit()
    return PantryItemResponse(
        id=row.id, name=row.canonical_name, quantity=row.quantity, unit=row.unit
    )


@app.delete("/api/v1/pantry/{item_id}", status_code=204, tags=["pantry"])
def delete_pantry_item(item_id: int, db: Session = Depends(get_db)) -> None:
    row = db.scalar(
        select(PantryItemRow).where(
            PantryItemRow.id == item_id, PantryItemRow.user_id == LOCAL_USER_ID
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Pantry item not found")
    db.delete(row)
    db.commit()


@app.get("/api/v1/sessions/{session_id}/ingredients/missing", tags=["pantry"])
def missing_ingredients(session_id: str, db: Session = Depends(get_db)) -> list[dict]:
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    rows = db.scalars(select(PantryItemRow).where(PantryItemRow.user_id == LOCAL_USER_ID)).all()
    pantry = [
        PantryItem(name=row.canonical_name, quantity=row.quantity, unit=row.unit) for row in rows
    ]
    return [
        item.model_dump(mode="json")
        for item in calculate_missing(Recipe.model_validate(session.recipe).ingredients, pantry)
    ]


class PantryCheckRequest(BaseModel):
    assume_none: bool = False


@app.post("/api/v1/sessions/{session_id}/pantry/check", tags=["pantry"])
async def check_pantry(
    session_id: str,
    request: PantryCheckRequest = PantryCheckRequest(),
    db: Session = Depends(get_db),
) -> list[dict]:
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.state == WorkflowState.INGREDIENTS_CONFIRMED.value:
        session.state = transition(
            WorkflowState.INGREDIENTS_CONFIRMED, WorkflowState.PANTRY_CHECKED
        ).value
    elif session.state != WorkflowState.PANTRY_CHECKED.value:
        raise HTTPException(
            status_code=409, detail="Pantry check is not available in the current state"
        )
    missing = await _missing_via_harness(
        _harness(db, session), session, db, assume_none=request.assume_none
    )
    db.commit()
    return [item.model_dump(mode="json") for item in missing]


class SelectRetailerRequest(BaseModel):
    retailer: Retailer


@app.post("/api/v1/sessions/{session_id}/retailer", tags=["retailer"])
def select_retailer(
    session_id: str, request: SelectRetailerRequest, db: Session = Depends(get_db)
) -> dict[str, str]:
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.selected_retailer:
        if session.selected_retailer != request.retailer.value:
            raise HTTPException(status_code=409, detail="A session can use only one retailer")
        return {"retailer": session.selected_retailer, "state": session.state}
    try:
        session.state = transition(
            WorkflowState(session.state), WorkflowState.RETAILER_SELECTED
        ).value
    except (ValueError, KeyError) as error:
        raise HTTPException(
            status_code=409, detail="Select a retailer after checking the pantry"
        ) from error
    session.selected_retailer = request.retailer.value
    db.commit()
    return {"retailer": session.selected_retailer, "state": session.state}


class ProductSearchRequest(BaseModel):
    address_id: str | None = Field(default=None, min_length=1, max_length=160)


@app.post(
    "/api/v1/sessions/{session_id}/products/search",
    response_model=list[IngredientProductResults],
    tags=["products"],
)
async def search_products(
    session_id: str,
    request: ProductSearchRequest = ProductSearchRequest(),
    db: Session = Depends(get_db),
) -> list[IngredientProductResults]:
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    searchable_states = {
        WorkflowState.RETAILER_SELECTED.value,
        WorkflowState.PRODUCTS_AWAITING_CONFIRMATION.value,
    }
    if session.state not in searchable_states or not session.selected_retailer:
        raise HTTPException(status_code=409, detail="Choose one retailer after checking the pantry")
    # A repeated search replaces earlier candidates; no cart has been touched yet.
    db.execute(delete(ProductMatchRow).where(ProductMatchRow.session_id == session_id))
    harness = _harness(db, session)
    missing = await _missing_via_harness(harness, session, db)
    searchable = [
        {"ingredient_name": item.name, "missing_quantity": item.missing_quantity, "unit": item.unit}
        for item in missing
        if not item.uncertain
        and item.missing_quantity is not None
        and item.missing_quantity > 0
        and item.unit
    ]
    if session.selected_retailer == Retailer.SWIGGY_INSTAMART.value:
        if not swiggy_mcp.connected:
            raise HTTPException(
                status_code=409, detail="Connect your Swiggy account before searching"
            )
        if not request.address_id:
            raise HTTPException(
                status_code=422, detail="Choose a saved Swiggy address before searching"
            )
        session.retailer_address_id = request.address_id
        if len(searchable) > 20:
            raise HTTPException(
                status_code=422, detail="Search is limited to 20 missing ingredients at a time"
            )
        results = []
        try:
            for item in searchable:
                raw = await swiggy_mcp.call_tool(
                    "search_products",
                    {"query": item["ingredient_name"], "addressId": request.address_id},
                )
                candidates = []
                for product in raw.get("products", []):
                    for variation in product.get("variations", []):
                        sku_id, spin_id = variation.get("skuId"), variation.get("spinId")
                        if not isinstance(sku_id, str) or not isinstance(spin_id, str):
                            continue
                        quantity_description = str(variation.get("quantityDescription", "1 piece"))
                        amount_match = re.search(
                            r"([0-9]+(?:\.[0-9]+)?)\s*([a-zA-Z]+)", quantity_description
                        )
                        pack_quantity = (
                            Decimal(amount_match.group(1)) if amount_match else Decimal(1)
                        )
                        pack_unit = amount_match.group(2).casefold() if amount_match else "piece"
                        price = variation.get("price", {})
                        candidates.append(
                            ProductCandidate(
                                retailer=Retailer.SWIGGY_INSTAMART,
                                retailer_product_id=sku_id,
                                retailer_variant_id=spin_id,
                                ingredient_name=item["ingredient_name"],
                                display_name=str(
                                    variation.get("displayName")
                                    or product.get("displayName")
                                    or item["ingredient_name"]
                                ),
                                brand=variation.get("brandName") or product.get("brand"),
                                pack_quantity=max(pack_quantity, Decimal("0.001")),
                                pack_unit=pack_unit,
                                available=bool(
                                    variation.get(
                                        "isInStockAndAvailable", product.get("isAvail", False)
                                    )
                                ),
                                confidence=Decimal("0.95"),
                                reason="Live Swiggy Instamart result",
                                unit_price=Decimal(
                                    str(price.get("offerPrice", price.get("mrp", 0)))
                                ),
                            )
                        )
                results.append(
                    IngredientProductResults(
                        ingredient_name=item["ingredient_name"],
                        missing_quantity=item["missing_quantity"],
                        unit=item["unit"],
                        candidates=rank_product_candidates(
                            candidates,
                            item["ingredient_name"],
                            item["missing_quantity"],
                            item["unit"],
                        ),
                    )
                )
        except SwiggyError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
    else:
        found = await harness.call(
            "retailer_search_products", {"items": searchable}, WorkflowState(session.state)
        )
        results = [
            item.model_copy(
                update={
                    "candidates": rank_product_candidates(
                        item.candidates, item.ingredient_name, item.missing_quantity, item.unit
                    )
                }
            )
            for item in found.results
        ]
    for item in results:
        for candidate in item.candidates:
            db.add(
                ProductMatchRow(
                    session_id=session_id,
                    ingredient_name=item.ingredient_name,
                    candidate=candidate.model_dump(mode="json"),
                )
            )
    if session.state == WorkflowState.RETAILER_SELECTED.value:
        session.state = transition(
            WorkflowState.RETAILER_SELECTED, WorkflowState.PRODUCTS_AWAITING_CONFIRMATION
        ).value
    db.commit()
    return results


class CartApprovalRequest(BaseModel):
    selections: list[CartSelection] = Field(min_length=1, max_length=100)
    approved: Literal[True]


class CartSelectionsRequest(BaseModel):
    selections: list[CartSelection] = Field(min_length=1, max_length=100)


class OrderApprovalRequest(BaseModel):
    cart_version: str = Field(min_length=1, max_length=64)
    payable_amount: Decimal = Field(ge=0)
    delivery_address: str = Field(min_length=8, max_length=500)
    payment_method: Literal["cash_on_delivery_mock", "upi_handoff_mock"] = "cash_on_delivery_mock"
    approved: Literal[True]


class OrderResponse(BaseModel):
    order_id: str
    status: str
    retailer: Retailer
    delivery_status: str


def _order_approval_hash(request: OrderApprovalRequest) -> str:
    message = (
        f"{request.cart_version}|{request.payable_amount}|{request.delivery_address.strip()}|"
        f"{request.payment_method}"
    ).encode()
    return hmac.new(_APPROVAL_HASH_KEY, message, hashlib.sha256).hexdigest()


def _cart_approval_id(session_id: str, cart_version: str) -> str:
    return hashlib.sha256(f"cart|{session_id}|{cart_version}".encode()).hexdigest()


async def _build_cart(
    session: ShoppingSessionRow, selections: list[CartSelection], db: Session, harness: Harness
) -> RetailerCart:
    if not session.selected_retailer:
        raise HTTPException(status_code=409, detail="Select a retailer before cart review")
    ids = [selection.retailer_product_id for selection in selections]
    if len(ids) != len(set(ids)):
        raise HTTPException(
            status_code=422, detail="Each product can appear only once; use quantity for pack count"
        )
    rows = db.scalars(
        select(ProductMatchRow).where(
            ProductMatchRow.session_id == session.id,
            ProductMatchRow.candidate["retailer_product_id"].as_string().in_(ids),
        )
    ).all()
    candidates = {
        row.candidate["retailer_product_id"]: ProductCandidate.model_validate(row.candidate)
        for row in rows
    }
    if len(candidates) != len(ids):
        raise HTTPException(
            status_code=422, detail="A selected product was not returned for this session"
        )
    items = []
    for selection in selections:
        candidate = candidates[selection.retailer_product_id]
        if not candidate.available or candidate.retailer.value != session.selected_retailer:
            raise HTTPException(
                status_code=409,
                detail="A selected product is unavailable or belongs to another retailer",
            )
        items.append(
            RetailerCartItem(
                product=candidate,
                quantity=selection.quantity,
                line_total=candidate.unit_price * selection.quantity,
            )
        )
    return await harness.call(
        "retailer_prepare_cart", {"items": items}, WorkflowState(session.state)
    )


def _require_mock_cart_only(session: ShoppingSessionRow) -> None:
    if session.selected_retailer == Retailer.SWIGGY_INSTAMART.value:
        raise HTTPException(
            status_code=409,
            detail="Live Swiggy cart updates are not enabled yet. No retailer cart was changed.",
        )


async def _read_cart(
    harness: Harness,
    session: ShoppingSessionRow,
    cart_version: str,
    fallback: RetailerCart | None = None,
) -> RetailerCart | None:
    lookup = await harness.call(
        "retailer_get_cart",
        {"cart_version": cart_version, "fallback": fallback},
        WorkflowState(session.state),
    )
    return lookup.cart


async def _order_status(
    harness: Harness, session: ShoppingSessionRow, approval_id: str
) -> OrderResult | None:
    lookup = await harness.call(
        "retailer_get_order_status", {"approval_id": approval_id}, WorkflowState(session.state)
    )
    return lookup.order


@app.post("/api/v1/sessions/{session_id}/cart/preview", response_model=RetailerCart, tags=["cart"])
async def preview_cart(
    session_id: str, request: CartSelectionsRequest, db: Session = Depends(get_db)
) -> RetailerCart:
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _require_mock_cart_only(session)
    if session.state != WorkflowState.PRODUCTS_AWAITING_CONFIRMATION.value:
        raise HTTPException(status_code=409, detail="Product choices are not ready for cart review")
    cart = await _build_cart(session, request.selections, db, _harness(db, session))
    db.commit()  # keeps the SQLite audit row; nothing else changed
    return cart


@app.post("/api/v1/sessions/{session_id}/cart/approve", response_model=RetailerCart, tags=["cart"])
async def approve_cart(
    session_id: str, request: CartApprovalRequest, db: Session = Depends(get_db)
) -> RetailerCart:
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _require_mock_cart_only(session)
    harness = _harness(db, session)
    if session.state == WorkflowState.PRODUCTS_CONFIRMED.value:
        if not session.selected_retailer or not session.cart_version:
            raise HTTPException(
                status_code=409, detail="Approved cart update is missing its recovery reference"
            )
        recovered = await _read_cart(harness, session, session.cart_version)
        if recovered is None:
            raise HTTPException(
                status_code=503,
                detail="Cart update result is ambiguous; read back the cart before retrying",
            )
        session.cart_snapshot = recovered.model_dump(mode="json")
        session.state = transition(
            WorkflowState.PRODUCTS_CONFIRMED, WorkflowState.CART_UPDATED
        ).value
        db.commit()
        return recovered
    if session.state != WorkflowState.PRODUCTS_AWAITING_CONFIRMATION.value:
        raise HTTPException(status_code=409, detail="Cart changes require a current product review")
    cart = await _build_cart(session, request.selections, db, harness)
    session.state = transition(
        WorkflowState.PRODUCTS_AWAITING_CONFIRMATION, WorkflowState.PRODUCTS_CONFIRMED
    ).value
    session.cart_snapshot = cart.model_dump(mode="json")
    session.cart_version = cart.cart_version
    db.commit()
    try:
        cart = await harness.call(
            "retailer_add_to_cart",
            {"items": cart.items, "approval_id": _cart_approval_id(session_id, cart.cart_version)},
            WorkflowState(session.state),
        )
    except TimeoutError:
        recovered = await _read_cart(harness, session, cart.cart_version)
        if recovered is None:
            raise HTTPException(
                status_code=503,
                detail="Cart update result is ambiguous; no duplicate update was sent",
            )
        cart = recovered
    session.cart_snapshot = cart.model_dump(mode="json")
    session.state = transition(WorkflowState.PRODUCTS_CONFIRMED, WorkflowState.CART_UPDATED).value
    db.commit()
    return cart


@app.get("/api/v1/sessions/{session_id}/cart", response_model=RetailerCart, tags=["cart"])
async def get_cart(session_id: str, db: Session = Depends(get_db)) -> RetailerCart:
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _require_mock_cart_only(session)
    if not session.selected_retailer or not session.cart_version:
        raise HTTPException(status_code=409, detail="No cart is ready for verification")
    stored_cart = (
        RetailerCart.model_validate(session.cart_snapshot) if session.cart_snapshot else None
    )
    current = await _read_cart(_harness(db, session), session, session.cart_version, stored_cart)
    if current is None:
        raise HTTPException(status_code=502, detail="Retailer cart could not be read back")
    if (
        current.cart_version != session.cart_version
        or current.payable_amount
        != RetailerCart.model_validate(session.cart_snapshot).payable_amount
    ):
        session.cart_snapshot = current.model_dump(mode="json")
        session.cart_version = current.cart_version
        session.state = WorkflowState.CART_UPDATED.value
        session.approval_hash = None
        db.commit()
        raise HTTPException(
            status_code=409, detail="Cart changed; review the new cart before approval"
        )
    if session.state == WorkflowState.CART_UPDATED.value:
        session.state = transition(WorkflowState.CART_UPDATED, WorkflowState.CART_VERIFIED).value
        db.commit()
    elif session.state != WorkflowState.CART_VERIFIED.value:
        raise HTTPException(status_code=409, detail="No cart is ready for verification")
    else:
        db.commit()  # keeps the SQLite audit row; nothing else changed
    return current


@app.post(
    "/api/v1/sessions/{session_id}/order/approve", response_model=OrderResponse, tags=["orders"]
)
async def approve_order(
    session_id: str, request: OrderApprovalRequest, db: Session = Depends(get_db)
) -> OrderResponse:
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _require_mock_cart_only(session)
    if not session.selected_retailer or not session.cart_version or not session.cart_snapshot:
        raise HTTPException(status_code=409, detail="No verified cart is available")
    harness = _harness(db, session)
    if session.state == WorkflowState.ORDER_SUBMITTED.value and session.approval_hash:
        recovered = await _order_status(harness, session, session.approval_hash)
        if recovered is None:
            raise HTTPException(
                status_code=503,
                detail="Order status is still ambiguous; no checkout retry was sent",
            )
        session.order_id, session.order_status = recovered.order_id, recovered.status
        session.state = transition(
            WorkflowState.ORDER_SUBMITTED, WorkflowState.ORDER_CONFIRMED
        ).value
        db.commit()
        return OrderResponse(
            order_id=recovered.order_id,
            status=recovered.status,
            retailer=Retailer(session.selected_retailer),
            delivery_status=recovered.delivery_status,
        )
    if session.order_id:
        return OrderResponse(
            order_id=session.order_id,
            status=session.order_status or "UNKNOWN",
            retailer=Retailer(session.selected_retailer),
            delivery_status="PLACED",
        )
    cart = await _read_cart(
        harness, session, session.cart_version, RetailerCart.model_validate(session.cart_snapshot)
    )
    if cart is None:
        raise HTTPException(
            status_code=502, detail="Retailer cart could not be read before checkout"
        )
    if (
        cart.cart_version != session.cart_version
        or cart.payable_amount != RetailerCart.model_validate(session.cart_snapshot).payable_amount
    ):
        session.cart_snapshot = cart.model_dump(mode="json")
        session.cart_version = cart.cart_version
        session.state = WorkflowState.CART_UPDATED.value
        session.approval_hash = None
        db.commit()
        raise HTTPException(
            status_code=409, detail="Cart changed; review and approve the current cart again"
        )
    if (
        session.cart_version != request.cart_version
        or cart.payable_amount != request.payable_amount
    ):
        raise HTTPException(
            status_code=409, detail="Cart changed; review it and approve the current amount again"
        )
    if session.state != WorkflowState.CART_VERIFIED.value:
        raise HTTPException(
            status_code=409, detail="Read back and verify the cart before checkout approval"
        )
    approval_hash = _order_approval_hash(request)
    session.approval_hash = approval_hash
    session.state = transition(
        WorkflowState.CART_VERIFIED, WorkflowState.AWAITING_ORDER_APPROVAL
    ).value
    session.state = transition(
        WorkflowState.AWAITING_ORDER_APPROVAL, WorkflowState.ORDER_SUBMITTED
    ).value
    db.commit()
    try:
        order_result = await harness.call(
            "retailer_checkout",
            {"cart": cart, "approval_id": approval_hash, "cart_version": request.cart_version},
            WorkflowState(session.state),
        )
    except TimeoutError:
        order_result = await _order_status(harness, session, approval_hash)
        if order_result is None:
            raise HTTPException(
                status_code=503,
                detail="Order status is ambiguous; status will be checked before any retry",
            )
    session.order_id = order_result.order_id
    session.order_status = order_result.status
    session.state = transition(WorkflowState.ORDER_SUBMITTED, WorkflowState.ORDER_CONFIRMED).value
    db.commit()
    return OrderResponse(
        order_id=session.order_id,
        status=session.order_status,
        retailer=Retailer(session.selected_retailer),
        delivery_status=order_result.delivery_status,
    )


@app.get("/api/v1/orders/{order_id}", response_model=OrderResponse, tags=["orders"])
def get_order_status(order_id: str, db: Session = Depends(get_db)) -> OrderResponse:
    session = db.scalar(select(ShoppingSessionRow).where(ShoppingSessionRow.order_id == order_id))
    if session is None or not session.selected_retailer:
        raise HTTPException(status_code=404, detail="Order not found")
    return OrderResponse(
        order_id=order_id,
        status=session.order_status or "UNKNOWN",
        retailer=Retailer(session.selected_retailer),
        delivery_status="PLACED",
    )
