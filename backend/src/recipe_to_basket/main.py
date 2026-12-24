import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from urllib.parse import parse_qs
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, event, func, select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session, object_session
from starlette.concurrency import run_in_threadpool

from recipe_to_basket.agent import events
from recipe_to_basket.agent.tools import (
    Harness,
    PantryView,
    SearchItem,
    SessionView,
    ToolDeniedError,
    ToolLimitError,
    build_registry,
)
from recipe_to_basket.agent.workflow import WorkflowState, rewind, transition
from recipe_to_basket.domain.ingredients import (
    MissingIngredient,
    PantryItem,
    calculate_missing,
    canonical_name,
    canonical_unit,
    normalise_ingredient,
)
from recipe_to_basket.domain.matching import match_score, simpler_query
from recipe_to_basket.domain.products import (
    BasketCost,
    CartSelection,
    IngredientProductResults,
    OrderResult,
    PaymentOption,
    PendingPayment,
    ProductCandidate,
    Retailer,
    RetailerCart,
    RetailerCartItem,
    best_value,
    rank_product_candidates,
)
from recipe_to_basket.domain.recipes import ClippedPage, CreateSessionRequest, Recipe, RecipeSession
from recipe_to_basket.integrations.llm import agent_planner, recipe_provider
from recipe_to_basket.integrations.retailers import retailer_adapter
from recipe_to_basket.integrations.swiggy_adapter import SwiggyInstamartAdapter
from recipe_to_basket.integrations.swiggy_mcp import SwiggyError, swiggy_mcp
from recipe_to_basket.persistence.audit import make_tool_audit_sink
from recipe_to_basket.persistence.database import engine, get_db
from recipe_to_basket.persistence.llm_log import write_llm_log
from recipe_to_basket.persistence.models import (
    AgentRunRow,
    ApprovalEventRow,
    PantryItemRow,
    ProductMatchRow,
    ShoppingSessionRow,
)
from recipe_to_basket.persistence.runs import store_run, stored_events
from recipe_to_basket.persistence.schema import (
    MIGRATE_HINT,
    is_missing_schema_error,
    schema_status,
)
from recipe_to_basket.services.recipe_extraction import (
    extract_recipe,
    parse_ingredient_text,
    parse_jsonld_blocks,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    current, head = schema_status(engine)
    if head and current != head:
        logger.warning(
            "Database is at migration %s but this code needs %s. %s", current, head, MIGRATE_HINT
        )
    yield


app = FastAPI(title="Recipe-to-Basket Assistant API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"chrome-extension://[a-p]{32}",
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Content-Type"],
)
# ---- runs: one user action, recorded for the live internals view ---------------------------

_RUN_LABELS = [
    ("POST", r"^/api/v1/sessions$", "Create recipe"),
    ("POST", r"/recipe/confirm$", "Confirm ingredients"),
    ("POST", r"/pantry/check$", "Check pantry"),
    ("GET", r"/ingredients/missing$", "Work out what to buy"),
    ("POST", r"/retailer$", "Choose retailer"),
    ("POST", r"/products/search$", "Find products"),
    ("POST", r"/cart/preview$", "Preview cart"),
    ("POST", r"/cart/approve$", "Update cart"),
    ("GET", r"/sessions/[^/]+/cart$", "Verify cart"),
    ("GET", r"/payment-options$", "Load payment options"),
    ("POST", r"/order/approve$", "Place order"),
    ("POST", r"/payment/status$", "Check payment"),
    ("POST", r"/rewind$", "Change an earlier step"),
    ("POST", r"/handoff$", "Finish in the Swiggy app"),
    ("POST", r"/handoff/check$", "Look for the app order"),
    ("POST", r"/retailers/swiggy/disconnect$", "Disconnect Swiggy"),
]
_SESSION_IN_PATH = re.compile(r"^/api/v1/sessions/([^/]+)")


def _run_label(method: str, path: str) -> tuple[str | None, str | None]:
    for verb, pattern, label in _RUN_LABELS:
        if method == verb and re.search(pattern, path):
            match = _SESSION_IN_PATH.match(path)
            return label, match.group(1) if match else None
    return None, None


class RunMiddleware:
    """Turns each user action into a run: its events stream live and are stored at the end."""

    def __init__(self, app) -> None:
        self.inner = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.inner(scope, receive, send)
            return
        label, session_id = _run_label(scope["method"], scope["path"])
        if label is not None and session_id is None:
            # An action outside a session (such as signing out of Swiggy) can name the
            # session you're looking at, so Under the hood shows it there.
            asked = parse_qs(scope.get("query_string", b"").decode()).get("session_id", [None])[0]
            session_id = asked if asked and re.fullmatch(r"[\w-]{1,64}", asked) else None
        if label is None:
            await self.inner(scope, receive, send)
            return
        recorder = events.Recorder(label, session_id)
        token = events.start(recorder)
        started = time.perf_counter()
        recorder.emit(
            "run_start", "user", label, detail={"request": f"{scope['method']} {scope['path']}"}
        )
        status_code = 500

        async def watch(message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        try:
            await self.inner(scope, receive, watch)
        finally:
            outcome = (
                "succeeded" if status_code < 300 else "refused" if status_code < 500 else "failed"
            )
            recorder.emit(
                "run_end",
                "api",
                label,
                status=outcome,
                duration_ms=round((time.perf_counter() - started) * 1000),
                detail={
                    "http_status": status_code,
                    "tool_calls": recorder.tool_calls,
                    "model_calls": recorder.model_calls,
                },
            )
            events.stop(token)
            await run_in_threadpool(store_run, recorder, outcome)
            await run_in_threadpool(write_llm_log, recorder)


app.add_middleware(RunMiddleware)


@event.listens_for(Session, "after_attach")
def _remember_bind(db: Session, instance) -> None:
    run = events.current()
    if run is None:
        return
    if run.bind is None:
        run.bind = db.get_bind()
    if isinstance(instance, ShoppingSessionRow) and instance.id:
        run.adopt_session(instance.id)


@event.listens_for(ShoppingSessionRow.state, "set")
def _state_changed(target: ShoppingSessionRow, value, oldvalue, initiator) -> None:
    run = events.current()
    if run is None or value == oldvalue:
        return
    if target.id:
        run.adopt_session(target.id)
    db = object_session(target)
    if db is not None and run.bind is None:
        run.bind = db.get_bind()
    previous = oldvalue if isinstance(oldvalue, str) else None
    run.emit(
        "state_change",
        "api",
        f"{previous or 'new'} to {value}",
        state=value,
        detail={"from": previous, "to": value},
    )


def _record_approval(
    db: Session, session_id: str, action: str, version: str | None, detail: dict
) -> None:
    """Store an approval at a gate, bound to the version the user saw, and show it live."""
    run = events.current()
    db.add(
        ApprovalEventRow(
            session_id=session_id,
            run_id=run.run_id if run else None,
            action=action,
            version=version,
        )
    )
    events.emit(
        "approval", "user", action, status="approved", detail={"version": version, **detail}
    )


LOCAL_USER_ID = "local-user"
_APPROVAL_HASH_KEY = secrets.token_bytes(32)
MAX_TOOL_CALLS_PER_REQUEST = 8
# Finding products lets the agent read the pantry and work out what to buy before it searches,
# so that one request gets a larger budget. Retries count against it too.
MAX_TOOL_CALLS_AGENT_SEARCH = 12
AGENT_MAX_STEPS = 8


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
    return "<h2>Swiggy connected</h2><p>Return to Dish to Doorstep and refresh saved addresses. You can close this tab.</p>"


@app.get("/api/v1/retailers/swiggy/status", tags=["retailers"])
async def swiggy_status() -> dict[str, bool]:
    return {"connected": swiggy_mcp.connected}


class DisconnectResponse(BaseModel):
    connected: bool
    revoked: bool
    message: str


@app.post(
    "/api/v1/retailers/swiggy/disconnect", response_model=DisconnectResponse, tags=["retailers"]
)
async def swiggy_disconnect() -> DisconnectResponse:
    """Sign out of Swiggy on this backend. Nothing in your Swiggy cart or orders changes."""
    was_connected = swiggy_mcp.connected
    revoked = await swiggy_mcp.disconnect()
    events.emit(
        "approval",
        "user",
        "disconnected_retailer",
        status="approved",
        detail={"retailer": "swiggy_instamart", "revoked": revoked},
    )
    if not was_connected:
        message = "Swiggy was not connected."
    elif revoked:
        message = "Signed out of Swiggy, and Swiggy cancelled this app's access."
    else:
        message = (
            "Signed out of Swiggy: this app no longer holds your sign-in. To remove the app "
            "from your Swiggy account too, use Swiggy's own settings."
        )
    return DisconnectResponse(connected=False, revoked=revoked, message=message)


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


@app.exception_handler(SwiggyError)
async def swiggy_failed(_: Request, error: SwiggyError) -> JSONResponse:
    return JSONResponse(status_code=502, content={"detail": str(error)})


@app.exception_handler(TimeoutError)
async def tool_timed_out(_: Request, error: TimeoutError) -> JSONResponse:
    return JSONResponse(status_code=504, content={"detail": str(error) or "A tool timed out"})


@app.exception_handler(ToolLimitError)
async def tool_limit(_: Request, __: ToolLimitError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": "Tool-call limit reached"})


def _session_view(db: Session, session: ShoppingSessionRow) -> SessionView:
    """What the session's read-only tools may read, so the agent can call them by name."""
    staples = db.scalars(
        select(PantryItemRow.canonical_name)
        .where(PantryItemRow.user_id == LOCAL_USER_ID)
        .order_by(PantryItemRow.canonical_name)
    ).all()
    return SessionView(
        recipe=Recipe.model_validate(session.recipe) if session.recipe else None,
        pantry=_pantry(session),
        staples=list(staples),
    )


def _harness(
    db: Session,
    session: ShoppingSessionRow,
    memory: dict | None = None,
    max_calls: int | None = None,
) -> Harness:
    """One bounded, audited harness per request.

    Every tool runs only in the workflow states its spec allows, whatever the route does.
    The adapter is looked up per request so tests can swap it.
    """
    adapter = None
    if session.selected_retailer == Retailer.SWIGGY_INSTAMART.value:
        adapter = SwiggyInstamartAdapter(swiggy_mcp, session.retailer_address_id, memory)
    elif session.selected_retailer:
        adapter = retailer_adapter(Retailer(session.selected_retailer))
    return Harness(
        build_registry(adapter, _session_view(db, session)),
        max_calls=max_calls or MAX_TOOL_CALLS_PER_REQUEST,
        audit_sink=make_tool_audit_sink(db, session.id),
    )


def _pantry(session: ShoppingSessionRow) -> list[PantryItem]:
    """What you said you have for this recipe, today. Saved staples are never subtracted on
    their own, because a pantry changes from day to day."""
    return [PantryItem.model_validate(item) for item in session.pantry or []]


async def _missing_via_harness(
    harness: Harness, session: ShoppingSessionRow, db: Session, assume_none: bool = False
) -> list[MissingIngredient]:
    result = await harness.call(
        "calculate_missing_ingredients",
        {
            "ingredients": Recipe.model_validate(session.recipe).ingredients,
            "pantry": _pantry(session),
            "assume_none": assume_none,
        },
        WorkflowState(session.state),
    )
    return result.items


class HealthResponse(BaseModel):
    status: str
    database: str | None = None


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    current, head = schema_status(engine)
    if head and current and current != head:
        return HealthResponse(
            status="database behind",
            database=f"Database is at migration {current}, the code needs {head}. {MIGRATE_HINT}",
        )
    return HealthResponse(status="ok", database=current)


@app.exception_handler(ProgrammingError)
@app.exception_handler(OperationalError)
async def database_failed(_: Request, error: Exception) -> JSONResponse:
    if is_missing_schema_error(error):
        logger.error("Database schema is behind the code: %s", str(error).splitlines()[0])
        return JSONResponse(
            status_code=503,
            content={"detail": f"The database is missing a recent change. {MIGRATE_HINT}"},
        )
    logger.exception("Database error")
    return JSONResponse(
        status_code=503,
        content={
            "detail": "The database could not be reached or refused the request. "
            "Check that Postgres is running (docker compose ps)."
        },
    )


@app.exception_handler(Exception)
async def unexpected(_: Request, error: Exception) -> JSONResponse:
    # A local app: say what broke so the panel shows more than a bare 500.
    logger.exception("Unhandled error")
    first = (str(error).splitlines() or [""])[0][:200]
    return JSONResponse(
        status_code=500,
        content={
            "detail": f"Backend error ({type(error).__name__}): {first} "
            "The backend terminal has the full traceback."
        },
    )


@app.post("/api/v1/sessions", response_model=RecipeSession, status_code=201, tags=["sessions"])
async def create_session(
    request: CreateSessionRequest, db: Session = Depends(get_db)
) -> RecipeSession:
    try:
        if request.dish:
            provider = recipe_provider()
            recipe = await provider.create_recipe(request.dish, request.servings)
        elif request.clipped:
            recipe = await _recipe_from_clip(request.clipped)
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
    if not request.dish:
        db.flush()  # the scaling tool's audit row points at this session
        recipe = await _fit_servings(_harness(db, row), row, recipe, request.servings)
        row.recipe = recipe.model_dump(mode="json")
    db.commit()
    return RecipeSession(session_id=row.id, state=row.state, recipe=recipe)


async def _fit_servings(
    harness: Harness, row: ShoppingSessionRow, recipe: Recipe, wanted: int
) -> Recipe:
    """Scale a page's recipe to the servings you asked for, through the scale_recipe tool.

    A page that says how many it serves is scaled by wanted / page. A page that doesn't is
    left as written, and the note says so, because guessing would change every quantity.
    """
    page = recipe.page_servings
    if page is None:
        return recipe.model_copy(
            update={
                "servings": wanted,
                "servings_note": "The page doesn't say how many it serves, so quantities are "
                "as written. Edit them if needed.",
            }
        )
    if page == wanted:
        return recipe.model_copy(update={"servings_note": f"The recipe serves {page}."})
    scaled = await harness.call(
        "scale_recipe", {"recipe": recipe, "servings": wanted}, WorkflowState(row.state)
    )
    return scaled.model_copy(
        update={"servings_note": f"The recipe serves {page}; quantities scaled to {wanted}."}
    )


async def _recipe_from_clip(clipped: ClippedPage) -> Recipe:
    """Use the page's own recipe data when the clip carried it; otherwise fetch the page."""
    if clipped.jsonld:
        parsed = parse_jsonld_blocks(clipped.jsonld, str(clipped.url) if clipped.url else None)
        if parsed:
            return parsed
    if clipped.url is None:
        raise ValueError("The clipped page has no recipe data")
    return await extract_recipe(str(clipped.url))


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
    _record_approval(
        db,
        row.id,
        "ingredients_confirmed",
        hashlib.sha256(json.dumps(row.recipe, sort_keys=True).encode()).hexdigest()[:16],
        {"ingredients": len(confirmed_recipe.ingredients)},
    )
    db.commit()
    return RecipeSession(session_id=row.id, state=row.state, recipe=confirmed_recipe)


class PantryItemRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    quantity: Decimal | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=32)


class PantryItemResponse(PantryItemRequest):
    """A staple: a name you usually have, and when you last said so."""

    id: int
    last_confirmed: datetime | None = None


@app.get("/api/v1/pantry", response_model=list[PantryItemResponse], tags=["pantry"])
def get_pantry(db: Session = Depends(get_db)) -> list[PantryItemResponse]:
    rows = db.scalars(
        select(PantryItemRow)
        .where(PantryItemRow.user_id == LOCAL_USER_ID)
        .order_by(PantryItemRow.canonical_name)
    ).all()
    return [
        PantryItemResponse(
            id=row.id,
            name=row.canonical_name,
            quantity=row.quantity,
            unit=row.unit,
            last_confirmed=row.updated_at,
        )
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
        id=row.id,
        name=row.canonical_name,
        quantity=row.quantity,
        unit=row.unit,
        last_confirmed=row.updated_at,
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
        id=row.id,
        name=row.canonical_name,
        quantity=row.quantity,
        unit=row.unit,
        last_confirmed=row.updated_at,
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
    return [
        item.model_dump(mode="json")
        for item in calculate_missing(
            Recipe.model_validate(session.recipe).ingredients, _pantry(session)
        )
    ]


class PantryAnswer(BaseModel):
    """One ingredient you have now. No quantity means you have enough for the recipe."""

    name: str = Field(min_length=1, max_length=160)
    quantity: Decimal | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=32)


class PantryCheckRequest(BaseModel):
    assume_none: bool = False
    have: list[PantryAnswer] = Field(default_factory=list, max_length=100)
    # Keep the names you have as staples, so the next recipe can ask about them first.
    remember: bool = True


def _remember_staples(db: Session, names: list[str]) -> None:
    now = datetime.now(UTC)
    existing = {
        row.canonical_name: row
        for row in db.scalars(
            select(PantryItemRow).where(PantryItemRow.user_id == LOCAL_USER_ID)
        ).all()
    }
    for name in dict.fromkeys(names):
        row = existing.get(name)
        if row is None:
            db.add(PantryItemRow(user_id=LOCAL_USER_ID, canonical_name=name, updated_at=now))
        else:
            row.updated_at = now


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
    answers = [] if request.assume_none else request.have
    session.pantry = [
        {
            "name": canonical_name(item.name),
            "quantity": str(item.quantity) if item.quantity is not None else None,
            "unit": canonical_unit(item.unit),
        }
        for item in answers
    ]
    if request.remember and answers:
        _remember_staples(db, [canonical_name(item.name) for item in answers])
    missing = await _missing_via_harness(
        _harness(db, session), session, db, assume_none=request.assume_none
    )
    db.commit()
    return [item.model_dump(mode="json") for item in missing]


class RewindRequest(BaseModel):
    to: Literal["recipe", "pantry", "products"]


_REWIND_STATE = {
    "recipe": WorkflowState.INGREDIENTS_AWAITING_CONFIRMATION,
    "pantry": WorkflowState.INGREDIENTS_CONFIRMED,
    "products": WorkflowState.PRODUCTS_AWAITING_CONFIRMATION,
}


@app.post("/api/v1/sessions/{session_id}/rewind", response_model=RecipeSession, tags=["sessions"])
async def rewind_session(
    session_id: str, request: RewindRequest, db: Session = Depends(get_db)
) -> RecipeSession:
    """Reopen an earlier step. Everything decided after it is cleared, approvals included,
    so the cart and the order each need your approval again. Not possible once the order
    is sent."""
    row = db.get(ShoppingSessionRow, session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if row.state == WorkflowState.AWAITING_APP_ORDER.value or (
        row.state == WorkflowState.CART_VERIFIED.value and (row.payment_ref or {}).get("handoff")
    ):
        # The cart was handed to the Swiggy app. If you already ordered there, going back
        # would let a second cart update and order follow, so look first.
        placed = await _app_order(_harness(db, row, dict(row.payment_ref or {})), row)
        if placed is not None:
            _record_app_order(row, placed)
            db.commit()
            raise HTTPException(
                status_code=409,
                detail=f"You already placed this order in the Swiggy app (order "
                f"{placed.order_id}), so this step can't be changed now.",
            )
    try:
        target = rewind(WorkflowState(row.state), _REWIND_STATE[request.to])
    except ValueError as error:
        raise HTTPException(
            status_code=409,
            detail="That step can't be changed now: the order is already sent"
            if row.state in {"ORDER_SUBMITTED", "ORDER_CONFIRMED"}
            else "That step can't be changed from here",
        ) from error
    if request.to in {"recipe", "pantry"}:
        row.pantry = None
        row.selected_retailer = None
        db.execute(delete(ProductMatchRow).where(ProductMatchRow.session_id == session_id))
    row.cart_snapshot = None
    row.cart_version = None
    row.approval_hash = None
    row.payment_ref = None
    row.state = target.value
    db.commit()
    return RecipeSession(
        session_id=row.id, state=row.state, recipe=Recipe.model_validate(row.recipe)
    )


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
    # Overrides AGENT_MODE for one search: "fixed" runs the deterministic pipeline only.
    mode: Literal["agent", "fixed"] | None = None


class ProductPick(BaseModel):
    ingredient_name: str = Field(description="The ingredient's name exactly as in the recipe")
    retailer_product_id: str = Field(description="A product id from the search results for it")
    packs: int = Field(ge=1, le=50, description="How many packs to buy")
    reason: str = Field(max_length=240, description="Why this product, in one short sentence")


class ProductPicks(BaseModel):
    """What the agent hands back: one suggested product per ingredient, with a reason."""

    picks: list[ProductPick]


AGENT_SEARCH_GOAL = (
    "Suggest one product to buy for each ingredient of this recipe that is not already at "
    "home. Some ingredients may be covered by the pantry, so work out what to buy before you "
    "search: get_pantry shows what is at home, and calculate_missing_ingredients gives the "
    "exact amounts to buy. Then call retailer_search_products for those ingredients only; you "
    "may search several in one call. If an ingredient has no suitable match, search again with "
    "a simpler or more common name in the query field, keeping its ingredient_name. Prefer "
    "in-stock products whose pack covers the amount for the least spend; calculate_basket_cost "
    "works out the packs and the cost, so do not do those sums yourself. Call a tool only when "
    "you need what it returns. Then call finish with a pick for every ingredient you found a "
    "product for, using a retailer_product_id from the results and the number of packs to buy."
)


def _candidate_line(candidate: ProductCandidate) -> str:
    stock = "in stock" if candidate.available else "out of stock"
    brand = f"{candidate.brand} " if candidate.brand else ""
    return (
        f"{candidate.retailer_product_id} | {brand}{candidate.display_name} | "
        f"{candidate.pack_quantity} {candidate.pack_unit} | Rs {candidate.unit_price} | {stock}"
    )


def _finish_result(
    name: str, item: dict, candidates: list[ProductCandidate], query: str | None = None
) -> IngredientProductResults:
    """Rank one ingredient's results, drop names that do not match and mark the best value."""
    unique = list({c.retailer_product_id: c for c in candidates}.values())
    ranked = rank_product_candidates(unique, name, item["missing_quantity"], item["unit"])
    matching = sum(1 for c in unique if match_score(name, f"{c.brand or ''} {c.display_name}"))
    value = best_value(ranked, item["missing_quantity"], item["unit"], name)
    return IngredientProductResults(
        ingredient_name=name,
        missing_quantity=item["missing_quantity"],
        unit=item["unit"],
        candidates=ranked,
        best_value_product_id=value[0].retailer_product_id if value else None,
        best_value_quantity=value[0].recommended_quantity if value else None,
        best_value_note=value[1] if value else None,
        not_available=not ranked,
        hidden=len(unique) - matching,
        query=query,
    )


async def _retry_simpler(
    harness: Harness,
    state: WorkflowState,
    wanted: dict[str, dict],
    found: dict[str, dict[str, ProductCandidate]],
    queries: dict[str, str],
) -> None:
    """One more search, with describing words dropped, for ingredients with no match."""
    retry = []
    for name, item in wanted.items():
        matched = any(
            match_score(name, f"{c.brand or ''} {c.display_name}") for c in found[name].values()
        )
        simpler = simpler_query(name)
        if not matched and simpler and simpler != queries.get(name):
            retry.append({**item, "query": simpler})
    if not retry:
        return
    try:
        output = await harness.call("retailer_search_products", {"items": retry}, state)
    except ToolLimitError:
        return
    for group, asked in zip(output.results, retry, strict=False):
        queries[group.ingredient_name] = asked["query"]
        for candidate in group.candidates:
            found[group.ingredient_name].setdefault(candidate.retailer_product_id, candidate)


async def _search_with_agent(
    harness: Harness, session: ShoppingSessionRow, searchable: list[dict], planner
) -> list[IngredientProductResults]:
    """Product discovery as a bounded agent loop, with the fixed pipeline filling any gap."""
    state = WorkflowState(session.state)
    wanted = {item["ingredient_name"]: item for item in searchable}
    view = harness.registry.session  # calculate_basket_cost reads the same results
    view.to_buy.update({name: SearchItem(**item) for name, item in wanted.items()})
    found = view.found
    found.update({name: {} for name in wanted})
    searched: set[str] = set()

    def summarise(tool: str, output: BaseModel) -> str:
        if isinstance(output, PantryView):
            have = ", ".join(item.name for item in output.have_for_this_recipe) or "nothing"
            staples = ", ".join(output.staples) or "none saved"
            return (
                f"Staples you usually keep: {staples}. You said you have for this recipe: {have}. "
                "Only what you have for this recipe is subtracted."
            )
        if isinstance(output, Recipe):
            return f"For {output.servings} servings: " + "; ".join(
                f"{item.name} {item.quantity or ''} {item.unit or ''}".strip()
                for item in output.ingredients
            )
        if isinstance(output, BasketCost):
            return (
                "\n".join(
                    f"{line.ingredient_name}: {line.packs} x {line.retailer_product_id} = "
                    f"Rs {line.line_total}" + (f" ({line.note})" if line.note else "")
                    for line in output.lines
                )
                + f"\nTotal: Rs {output.total}"
            )
        if tool == "calculate_missing_ingredients":
            to_buy = [
                f"{item.name}: {item.missing_quantity} {item.unit}"
                for item in output.items  # type: ignore[attr-defined]
                if item.missing_quantity and item.missing_quantity > 0
            ]
            return "To buy: " + ("; ".join(to_buy) if to_buy else "nothing, the pantry covers it")
        lines = []
        for group in output.results:  # type: ignore[attr-defined]
            if group.ingredient_name in found:
                searched.add(group.ingredient_name)
                for candidate in group.candidates:
                    found[group.ingredient_name].setdefault(
                        candidate.retailer_product_id, candidate
                    )
            top = rank_product_candidates(
                group.candidates, group.ingredient_name, group.missing_quantity, group.unit
            )
            text = "; ".join(_candidate_line(candidate) for candidate in top) or (
                "no product whose name matches; search again with a simpler or regional name"
            )
            lines.append(f"{group.ingredient_name}: {text}")
        return "\n".join(lines)

    recipe = Recipe.model_validate(session.recipe)
    context = (
        f"Recipe: {recipe.title}, for {recipe.servings} servings. Ingredients:\n"
        + "\n".join(
            f"- {item.name}: {item.quantity or ''} {item.unit or ''}".rstrip()
            for item in recipe.ingredients
        )
        + f"\nShop: {session.selected_retailer}"
    )
    outcome = await harness.run_agent(
        planner,
        goal=AGENT_SEARCH_GOAL,
        context=context,
        state=state,
        finish=ProductPicks,
        summarise=summarise,
        max_steps=AGENT_MAX_STEPS,
    )
    picks: dict[str, ProductPick] = {}
    if outcome.finished:
        for pick in outcome.result.picks:
            if pick.retailer_product_id in found.get(pick.ingredient_name, {}):
                picks[pick.ingredient_name] = pick
            else:
                events.emit(
                    "tool_refused",
                    "harness",
                    "finish",
                    status="invalid_pick",
                    state=state.value,
                    detail={
                        "rule": "A pick must be a product the search returned for that ingredient",
                        "ingredient": pick.ingredient_name,
                    },
                )
    missing = [name for name in wanted if name not in searched]
    if missing or not outcome.finished:
        events.emit(
            "fallback",
            "harness",
            "fixed pipeline",
            state=state.value,
            detail={
                "reason": outcome.reason or "the agent left some ingredients unsearched",
                "ingredients": missing,
            },
        )
    if missing:
        try:
            filled = await harness.call(
                "retailer_search_products",
                {"items": [wanted[name] for name in missing]},
                state,
            )
            summarise("retailer_search_products", filled)
        except ToolLimitError:
            pass  # the budget is spent; return what the agent found
    queries: dict[str, str] = {}
    await _retry_simpler(harness, state, wanted, found, queries)
    results = []
    for name, item in wanted.items():
        pick = picks.get(name)
        result = _finish_result(name, item, list(found[name].values()), queries.get(name))
        if pick and any(
            c.retailer_product_id == pick.retailer_product_id for c in result.candidates
        ):
            result = result.model_copy(
                update={
                    "pick_product_id": pick.retailer_product_id,
                    "pick_quantity": pick.packs,
                    "pick_reason": pick.reason,
                }
            )
        results.append(result)
    return results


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
    harness = _harness(db, session, max_calls=MAX_TOOL_CALLS_AGENT_SEARCH)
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
        if len(searchable) > 20:
            raise HTTPException(
                status_code=422, detail="Search is limited to 20 missing ingredients at a time"
            )
        session.retailer_address_id = request.address_id
        # Rebuilt so the adapter uses the chosen address; the calls made so far still count.
        used = harness.calls
        harness = _harness(db, session, max_calls=MAX_TOOL_CALLS_AGENT_SEARCH)
        harness.calls = used
    planner = agent_planner() if (request.mode or "agent") == "agent" else None
    try:
        if planner is not None and searchable:
            results = await _search_with_agent(harness, session, searchable, planner)
        else:
            state = WorkflowState(session.state)
            output = await harness.call("retailer_search_products", {"items": searchable}, state)
            wanted = {item["ingredient_name"]: item for item in searchable}
            found: dict[str, dict[str, ProductCandidate]] = {name: {} for name in wanted}
            for group in output.results:
                for candidate in group.candidates:
                    found[group.ingredient_name].setdefault(
                        candidate.retailer_product_id, candidate
                    )
            queries: dict[str, str] = {}
            await _retry_simpler(harness, state, wanted, found, queries)
            results = [
                _finish_result(name, item, list(found[name].values()), queries.get(name))
                for name, item in wanted.items()
            ]
    except SwiggyError as error:
        db.commit()  # keeps the SQLite audit row of the failed call
        raise HTTPException(status_code=502, detail=str(error)) from error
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
    # Key of one option from GET /payment-options; checked again against fresh options.
    payment_method: str = Field(default="cash_on_delivery_mock", min_length=1, max_length=120)
    approved: Literal[True]


class OrderResponse(BaseModel):
    order_id: str
    status: str
    retailer: Retailer
    delivery_status: str
    payment: PendingPayment | None = None
    message: str | None = None


def _order_approval_hash(request: OrderApprovalRequest, address_id: str | None) -> str:
    message = (
        f"{request.cart_version}|{request.payable_amount}|{request.delivery_address.strip()}|"
        f"{address_id or ''}|{request.payment_method}"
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
    harness: Harness,
    session: ShoppingSessionRow,
    approval_id: str,
    cart: RetailerCart | None = None,
) -> OrderResult | None:
    lookup = await harness.call(
        "retailer_get_order_status",
        {"approval_id": approval_id, "cart": cart},
        WorkflowState(session.state),
    )
    return lookup.order


async def _payment_options(harness: Harness, session: ShoppingSessionRow) -> list[PaymentOption]:
    found = await harness.call("retailer_get_payment_options", {}, WorkflowState(session.state))
    return found.options


def _snapshot(session: ShoppingSessionRow) -> RetailerCart | None:
    return RetailerCart.model_validate(session.cart_snapshot) if session.cart_snapshot else None


@app.post("/api/v1/sessions/{session_id}/cart/preview", response_model=RetailerCart, tags=["cart"])
async def preview_cart(
    session_id: str, request: CartSelectionsRequest, db: Session = Depends(get_db)
) -> RetailerCart:
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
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
        session.cart_version = recovered.cart_version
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
    _record_approval(
        db,
        session.id,
        "cart_update_approved",
        cart.cart_version,
        {
            "items": [f"{item.quantity} x {item.product.display_name}" for item in cart.items],
            "estimated_amount": str(cart.payable_amount),
        },
    )
    db.commit()
    try:
        cart = await harness.call(
            "retailer_add_to_cart",
            {"items": cart.items, "approval_id": _cart_approval_id(session_id, cart.cart_version)},
            WorkflowState(session.state),
        )
    except TimeoutError:
        recovered = await _read_cart(harness, session, cart.cart_version)
        wanted = {item.product.retailer_variant_id for item in cart.items}
        if recovered is None or (
            recovered.live
            and not wanted <= {item.product.retailer_variant_id for item in recovered.items}
        ):
            raise HTTPException(
                status_code=503,
                detail="Cart update result is ambiguous; no duplicate update was sent. "
                "Read back the cart before trying again.",
            )
        cart = recovered
    session.cart_snapshot = cart.model_dump(mode="json")
    # A live retailer's cart after the update is the truth: later approvals bind to it.
    session.cart_version = cart.cart_version
    session.state = transition(WorkflowState.PRODUCTS_CONFIRMED, WorkflowState.CART_UPDATED).value
    db.commit()
    return cart


@app.get("/api/v1/sessions/{session_id}/cart", response_model=RetailerCart, tags=["cart"])
async def get_cart(session_id: str, db: Session = Depends(get_db)) -> RetailerCart:
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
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
    if not session.selected_retailer or not session.cart_version or not session.cart_snapshot:
        raise HTTPException(status_code=409, detail="No verified cart is available")
    memory = dict(session.payment_ref or {})
    harness = _harness(db, session, memory)
    retailer = Retailer(session.selected_retailer)
    if session.state == WorkflowState.ORDER_SUBMITTED.value and session.approval_hash:
        if session.order_status == "PENDING_PAYMENT":
            raise HTTPException(
                status_code=409, detail="Payment is pending; check the payment status instead"
            )
        # A checkout was sent and its outcome is unknown: look it up, never send it again.
        recovered = await _order_status(harness, session, session.approval_hash, _snapshot(session))
        if recovered is None:
            raise HTTPException(
                status_code=503,
                detail="Order status is still unknown; check your orders in the Swiggy app. "
                "No second checkout was sent.",
            )
        _record_order(session, recovered)
        db.commit()
        return _order_response(session, recovered)
    if session.order_id:
        return OrderResponse(
            order_id=session.order_id,
            status=session.order_status or "UNKNOWN",
            retailer=retailer,
            delivery_status="PLACED",
        )
    if session.state not in {
        WorkflowState.CART_VERIFIED.value,
        WorkflowState.AWAITING_APP_ORDER.value,
    }:
        raise HTTPException(
            status_code=409, detail="Read back and verify the cart before checkout approval"
        )
    if memory.get("handoff") or session.state == WorkflowState.AWAITING_APP_ORDER.value:
        # You chose to finish in the Swiggy app earlier. Look for that order before any
        # checkout, so changing your mind can never pay twice.
        placed = await _app_order(harness, session)
        if placed is not None:
            _record_app_order(session, placed)
            db.commit()
            raise HTTPException(
                status_code=409,
                detail=f"You already placed this order in the Swiggy app (order "
                f"{placed.order_id}). No second order was sent.",
            )
        if session.state == WorkflowState.AWAITING_APP_ORDER.value:
            # No app order yet, so paying here is safe: back to the verified cart.
            session.state = transition(
                WorkflowState.AWAITING_APP_ORDER, WorkflowState.CART_VERIFIED
            ).value
    cart = await _read_cart(harness, session, session.cart_version, _snapshot(session))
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
    if cart.address_mismatch:
        raise HTTPException(
            status_code=409,
            detail="Your Swiggy cart is set to another delivery address. Update the cart with "
            "the address you chose before approving the order.",
        )
    if (
        session.cart_version != request.cart_version
        or cart.payable_amount != request.payable_amount
    ):
        raise HTTPException(
            status_code=409, detail="Cart changed; review it and approve the current amount again"
        )
    # The approval names one payment option; it must still be on offer right now.
    payment = next(
        (
            option
            for option in await _payment_options(harness, session)
            if option.key == request.payment_method
        ),
        None,
    )
    if payment is None:
        raise HTTPException(
            status_code=409, detail="That payment method is no longer offered; choose again"
        )
    approval_hash = _order_approval_hash(request, session.retailer_address_id)
    session.approval_hash = approval_hash
    session.state = transition(
        WorkflowState.CART_VERIFIED, WorkflowState.AWAITING_ORDER_APPROVAL
    ).value
    _record_approval(
        db,
        session.id,
        "order_approved",
        request.cart_version,
        {
            "amount": str(request.payable_amount),
            "payment_method": payment.label,
            "delivery_address": request.delivery_address,
        },
    )
    session.state = transition(
        WorkflowState.AWAITING_ORDER_APPROVAL, WorkflowState.ORDER_SUBMITTED
    ).value
    db.commit()
    try:
        order_result = await harness.call(
            "retailer_checkout",
            {
                "cart": cart,
                "approval_id": approval_hash,
                "cart_version": request.cart_version,
                "payment": payment,
            },
            WorkflowState(session.state),
        )
    except TimeoutError:
        session.payment_ref = dict(memory)
        db.commit()
        order_result = await _order_status(harness, session, approval_hash, cart)
        if order_result is None:
            raise HTTPException(
                status_code=503,
                detail="Order status is unknown; it will be looked up, never resent. "
                "Check your orders in the Swiggy app before trying again.",
            ) from None
    except SwiggyError as error:
        # The retailer answered with an error. Look for an order before allowing a new try.
        found = await _order_status(harness, session, approval_hash, cart)
        if found is None:
            session.state = WorkflowState.CART_VERIFIED.value
            session.approval_hash = None
            # Keep a hand-off and its order snapshot; drop anything from this checkout.
            kept = {k: memory[k] for k in ("handoff", "orders_before") if memory.get("handoff")}
            session.payment_ref = kept or None
            db.commit()
            raise HTTPException(
                status_code=502,
                detail=f"{error} No order was found, so you can review and approve again.",
            ) from error
        order_result = found
    session.payment_ref = dict(memory)
    _record_order(session, order_result)
    db.commit()
    return _order_response(session, order_result)


def _record_order(session: ShoppingSessionRow, result: OrderResult) -> None:
    session.order_id = result.order_id
    session.order_status = result.status
    if result.payment is not None:
        session.payment_ref = {
            **(session.payment_ref or {}),
            "paas_id": result.payment.paas_id,
            "transaction_id": result.payment.transaction_id,
        }
    if result.status == "PENDING_PAYMENT":
        return  # stays ORDER_SUBMITTED until the payment reaches a final state
    if result.status in {"FAILED", "PAYMENT_FAILED"}:
        session.state = transition(WorkflowState.ORDER_SUBMITTED, WorkflowState.FAILED).value
    else:
        session.state = transition(
            WorkflowState.ORDER_SUBMITTED, WorkflowState.ORDER_CONFIRMED
        ).value


def _order_response(session: ShoppingSessionRow, result: OrderResult) -> OrderResponse:
    return OrderResponse(
        order_id=result.order_id,
        status=result.status,
        retailer=Retailer(session.selected_retailer),
        delivery_status=result.delivery_status,
        payment=result.payment,
        message=result.message,
    )


# ---- finishing in the Swiggy app instead of paying here -------------------------------------


class HandoffResponse(BaseModel):
    retailer: Retailer
    cart: RetailerCart
    handed_at: str
    message: str


class HandoffCheckResponse(BaseModel):
    found: bool
    order: OrderResponse | None = None
    message: str


async def _app_order(harness: Harness, session: ShoppingSessionRow) -> OrderResult | None:
    cart = _snapshot(session)
    if cart is None:
        return None
    lookup = await harness.call(
        "retailer_find_app_order", {"cart": cart}, WorkflowState(session.state)
    )
    return lookup.order


def _record_app_order(session: ShoppingSessionRow, result: OrderResult) -> None:
    session.order_id = result.order_id
    session.order_status = "PLACED_IN_SWIGGY_APP"
    if session.state == WorkflowState.CART_VERIFIED.value:  # a hand-off from before this state
        session.state = WorkflowState.AWAITING_APP_ORDER.value
    session.state = transition(
        WorkflowState.AWAITING_APP_ORDER, WorkflowState.ORDER_CONFIRMED
    ).value
    events.emit(
        "approval",
        "user",
        "placed_in_retailer_app",
        status="approved",
        detail={"order_id": result.order_id},
    )


@app.post("/api/v1/sessions/{session_id}/handoff", response_model=HandoffResponse, tags=["orders"])
async def hand_off_to_app(session_id: str, db: Session = Depends(get_db)) -> HandoffResponse:
    """Stop here and finish in the Swiggy app. The verified cart is already in your Swiggy
    account, so this only re-reads it and notes your open orders. No checkout is sent."""
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if (
        session.state
        not in {WorkflowState.CART_VERIFIED.value, WorkflowState.AWAITING_APP_ORDER.value}
        or not session.cart_version
    ):
        raise HTTPException(status_code=409, detail="Verify the cart before handing it over")
    memory = dict(session.payment_ref or {})
    harness = _harness(db, session, memory)
    stored = _snapshot(session)
    cart = await _read_cart(harness, session, session.cart_version, stored)
    if cart is None:
        raise HTTPException(status_code=502, detail="Retailer cart could not be read back")
    if (
        stored is None
        or cart.cart_version != session.cart_version
        or (cart.payable_amount != stored.payable_amount)
    ):
        session.cart_snapshot = cart.model_dump(mode="json")
        session.cart_version = cart.cart_version
        session.state = WorkflowState.CART_UPDATED.value
        session.approval_hash = None
        db.commit()
        raise HTTPException(
            status_code=409, detail="Cart changed; review the new cart before handing it over"
        )
    if cart.address_mismatch and session.state == WorkflowState.CART_VERIFIED.value:
        raise HTTPException(
            status_code=409,
            detail="Your Swiggy cart is set to another delivery address. Go back to Review and "
            "fix the address before finishing in the Swiggy app.",
        )
    if session.state == WorkflowState.CART_VERIFIED.value:
        await harness.call("retailer_note_open_orders", {}, WorkflowState(session.state))
        # The order now waits on you, in the Swiggy app. Under the hood shows it as such.
        session.state = transition(
            WorkflowState.CART_VERIFIED, WorkflowState.AWAITING_APP_ORDER
        ).value
    first = memory.get("handoff") or {
        "to": "retailer_app",
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "cart_version": session.cart_version,
    }
    memory["handoff"] = first
    session.payment_ref = memory
    if first["cart_version"] == session.cart_version and "recorded" not in first:
        first["recorded"] = True
        _record_approval(
            db,
            session.id,
            "handed_to_retailer_app",
            session.cart_version,
            {"amount": str(cart.payable_amount)},
        )
    db.commit()
    live = bool(cart.live)
    return HandoffResponse(
        retailer=Retailer(session.selected_retailer),
        cart=cart,
        handed_at=first["at"],
        message=(
            "Your Swiggy cart holds these items now. Open the Swiggy app, check the cart, "
            "choose how to pay there and place the order. This app places nothing."
            if live
            else "Simulated: there is no mock Swiggy app, so no order will appear."
        ),
    )


@app.post(
    "/api/v1/sessions/{session_id}/handoff/check",
    response_model=HandoffCheckResponse,
    tags=["orders"],
)
async def check_app_order(session_id: str, db: Session = Depends(get_db)) -> HandoffCheckResponse:
    """Read-only: has the order you were going to place in the Swiggy app arrived?"""
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    retailer = Retailer(session.selected_retailer) if session.selected_retailer else None
    if session.order_id and retailer is not None:
        return HandoffCheckResponse(
            found=True,
            order=OrderResponse(
                order_id=session.order_id,
                status=session.order_status or "UNKNOWN",
                retailer=retailer,
                delivery_status="PLACED",
            ),
            message="This order is already recorded.",
        )
    memory = dict(session.payment_ref or {})
    if session.state != WorkflowState.AWAITING_APP_ORDER.value and not (
        session.state == WorkflowState.CART_VERIFIED.value and memory.get("handoff")
    ):
        raise HTTPException(status_code=409, detail="This cart was not handed to the Swiggy app")
    harness = _harness(db, session, memory)
    placed = await _app_order(harness, session)
    if placed is None or retailer is None:
        db.commit()  # keeps the SQLite audit row; nothing else changed
        return HandoffCheckResponse(
            found=False,
            message="No new Swiggy order yet. Place it in the Swiggy app, then look again.",
        )
    _record_app_order(session, placed)
    db.commit()
    return HandoffCheckResponse(
        found=True,
        order=OrderResponse(
            order_id=placed.order_id,
            status=session.order_status,
            retailer=retailer,
            delivery_status=placed.delivery_status,
            message=placed.message,
        ),
        message="Found the order you placed in the Swiggy app.",
    )


@app.get(
    "/api/v1/sessions/{session_id}/payment-options",
    response_model=list[PaymentOption],
    tags=["orders"],
)
async def payment_options(session_id: str, db: Session = Depends(get_db)) -> list[PaymentOption]:
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.state != WorkflowState.CART_VERIFIED.value:
        raise HTTPException(status_code=409, detail="Verify the cart before choosing payment")
    options = await _payment_options(_harness(db, session), session)
    db.commit()  # keeps the SQLite audit row; nothing else changed
    return options


class PaymentStatusResponse(BaseModel):
    order_id: str
    status: str
    terminal: bool
    message: str | None = None


@app.post(
    "/api/v1/sessions/{session_id}/payment/status",
    response_model=PaymentStatusResponse,
    tags=["orders"],
)
async def payment_status(session_id: str, db: Session = Depends(get_db)) -> PaymentStatusResponse:
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if (
        session.state != WorkflowState.ORDER_SUBMITTED.value
        or session.order_status != "PENDING_PAYMENT"
        or not session.order_id
        or not session.payment_ref
    ):
        raise HTTPException(status_code=409, detail="No payment is pending for this session")
    status = await _harness(db, session).call(
        "retailer_check_payment",
        {"order_id": session.order_id, "payment_ref": session.payment_ref},
        WorkflowState(session.state),
    )
    if status.success and status.confirmed:
        session.order_status = "ORDER_CONFIRMED"
        session.state = transition(
            WorkflowState.ORDER_SUBMITTED, WorkflowState.ORDER_CONFIRMED
        ).value
    elif status.failure:
        session.order_status = "PAYMENT_FAILED"
        session.state = transition(WorkflowState.ORDER_SUBMITTED, WorkflowState.FAILED).value
    db.commit()
    return PaymentStatusResponse(
        order_id=session.order_id,
        status=session.order_status,
        terminal=status.terminal or status.confirmed,
        message=status.message,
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


# ---- the live internals view ------------------------------------------------------------------


class InternalsSession(BaseModel):
    session_id: str
    title: str
    state: str
    retailer: str | None
    runs: int
    created_at: str


@app.get("/api/v1/internals/sessions", response_model=list[InternalsSession], tags=["internals"])
async def internals_sessions(db: Session = Depends(get_db)) -> list[InternalsSession]:
    """The most recent sessions, newest first, so the view can follow the one in use."""
    counts = dict(
        db.execute(
            select(AgentRunRow.session_id, func.count()).group_by(AgentRunRow.session_id)
        ).all()
    )
    rows = db.scalars(
        select(ShoppingSessionRow).order_by(ShoppingSessionRow.created_at.desc()).limit(20)
    ).all()
    return [
        InternalsSession(
            session_id=row.id,
            title=str((row.recipe or {}).get("title") or "Untitled recipe")[:120],
            state=row.state,
            retailer=row.selected_retailer,
            runs=counts.get(row.id, 0),
            created_at=row.created_at.isoformat() if row.created_at else "",
        )
        for row in rows
    ]


class ToolView(BaseModel):
    name: str
    allowed_now: bool
    allowed_states: list[str]
    writes: bool
    # The agent may ask for it (read-only and offered); the rest only the backend's code calls.
    agent_may_pick: bool = False


@app.get("/api/v1/internals/tools", response_model=list[ToolView], tags=["internals"])
async def internals_tools(session_id: str, db: Session = Depends(get_db)) -> list[ToolView]:
    """Every registered tool, and whether the session's current state allows it."""
    session = db.get(ShoppingSessionRow, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    # Names and rules only: the practice shop stands in for the real one.
    registry = build_registry(retailer_adapter(Retailer.ZEPTO), _session_view(db, session))
    state = WorkflowState(session.state)
    return [
        ToolView(
            name=spec.name,
            allowed_now=state in spec.allowed_states,
            allowed_states=sorted(item.value for item in spec.allowed_states),
            writes=spec.writes,
            agent_may_pick=spec.model_callable and not spec.writes,
        )
        for spec in registry.specs()
    ]


def _merged_backlog(db: Session, session_id: str | None) -> list[events.AgentEvent]:
    merged = {item.id: item for item in stored_events(db, session_id)}
    for item in events.hub.recent(session_id):
        merged.setdefault(item.id, item)
    return sorted(merged.values(), key=lambda item: (item.ts_ms, item.run_id, item.seq))


@app.get("/api/v1/internals/events", response_model=list[events.AgentEvent], tags=["internals"])
async def internals_events(
    session_id: str | None = None, db: Session = Depends(get_db)
) -> list[events.AgentEvent]:
    """Stored and recent events, oldest first: the replay of a session."""
    return _merged_backlog(db, session_id)


def _sse(item: events.AgentEvent) -> str:
    return f"id: {item.id}\nevent: agent\ndata: {item.model_dump_json()}\n\n"


@app.get("/api/v1/internals/stream", tags=["internals"])
async def internals_stream(
    request: Request,
    session_id: str | None = None,
    follow: bool = True,
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Server-Sent Events: the backlog first, then each new event as it happens."""
    queue = events.hub.subscribe(session_id) if follow else None
    backlog = _merged_backlog(db, session_id)

    async def body():
        seen = {item.id for item in backlog}
        try:
            for item in backlog:
                yield _sse(item)
            yield "event: ready\ndata: {}\n\n"
            if queue is None:
                return
            while not await request.is_disconnected():
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if item.id not in seen:
                    seen.add(item.id)
                    yield _sse(item)
        finally:
            if queue is not None:
                events.hub.unsubscribe(session_id, queue)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
