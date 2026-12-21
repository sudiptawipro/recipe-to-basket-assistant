import asyncio
import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from time import perf_counter
from typing import Any

from pydantic import BaseModel

from recipe_to_basket.agent import events
from recipe_to_basket.agent.workflow import WorkflowState
from recipe_to_basket.domain.ingredients import (
    MissingIngredient,
    PantryItem,
    calculate_missing,
    normalise_ingredient,
    scale_recipe,
)
from recipe_to_basket.domain.products import (
    IngredientProductResults,
    OrderResult,
    PaymentOption,
    PaymentStatus,
    ProductCandidate,
    RetailerCart,
    RetailerCartItem,
)
from recipe_to_basket.domain.recipes import Ingredient, Recipe
from recipe_to_basket.integrations.retailers import RetailerAdapter


class ToolDeniedError(Exception):
    """Tool is not enabled for the active workflow state."""


class ToolLimitError(Exception):
    """Harness execution limit has been reached."""


class ToolAuditEvent(BaseModel):
    tool_name: str
    status: str
    duration_ms: int
    error_code: str | None = None


class ToolCall(BaseModel):
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    allowed_states: frozenset[WorkflowState]
    handler: Callable[[BaseModel], Any | Awaitable[Any]]
    # Overrides the harness default for slow remote tools (a live retailer search batch).
    timeout_seconds: float | None = None
    # Changes something outside this backend (a retailer cart or order).
    writes: bool = False


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, tool: ToolSpec) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def specs(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def allowed_names(self, state: WorkflowState) -> set[str]:
        return {name for name, tool in self._tools.items() if state in tool.allowed_states}

    async def invoke(
        self, name: str, payload: dict[str, Any], state: WorkflowState, timeout_seconds: float = 5
    ) -> BaseModel:
        tool = self._tools.get(name)
        if tool is None or state not in tool.allowed_states:
            raise ToolDeniedError(f"Tool is unavailable in state {state}")
        validated_input = tool.input_model.model_validate(payload)
        timeout_seconds = tool.timeout_seconds or timeout_seconds
        try:
            if inspect.iscoroutinefunction(tool.handler):
                result = await asyncio.wait_for(
                    tool.handler(validated_input), timeout=timeout_seconds
                )
            else:
                result = await asyncio.wait_for(
                    asyncio.to_thread(tool.handler, validated_input), timeout=timeout_seconds
                )
        except TimeoutError as error:
            raise TimeoutError(f"Tool timed out: {name}") from error
        return tool.output_model.model_validate(result)


class Harness:
    def __init__(
        self,
        registry: ToolRegistry,
        max_calls: int = 8,
        timeout_seconds: float = 5,
        audit_sink: Callable[[ToolAuditEvent], None] | None = None,
    ) -> None:
        self.registry = registry
        self.max_calls = max_calls
        self.timeout_seconds = timeout_seconds
        self.audit_sink = audit_sink
        self.calls = 0

    async def call(self, name: str, payload: dict[str, Any], state: WorkflowState) -> BaseModel:
        started = perf_counter()
        if self.calls >= self.max_calls:
            events.emit(
                "tool_refused",
                "harness",
                name,
                status="limit",
                state=state.value,
                detail={"rule": f"At most {self.max_calls} tool calls per request"},
            )
            raise ToolLimitError("Workflow tool-call limit reached")
        self.calls += 1
        events.emit(
            "tool_start",
            "retailer" if name.startswith("retailer_") else "harness",
            name,
            state=state.value,
            detail={"input": payload, "call": self.calls, "budget": self.max_calls},
        )
        try:
            result = await self.registry.invoke(name, payload, state, self.timeout_seconds)
        except Exception as error:
            duration = round((perf_counter() - started) * 1000)
            self._audit(
                ToolAuditEvent(
                    tool_name=name,
                    status="failed",
                    duration_ms=duration,
                    error_code=type(error).__name__,
                )
            )
            if isinstance(error, ToolDeniedError):
                allowed = sorted(self.registry.allowed_names(state))
                events.emit(
                    "tool_refused",
                    "harness",
                    name,
                    status="denied",
                    state=state.value,
                    duration_ms=duration,
                    detail={"rule": f"Not allowed in {state.value}", "allowed": allowed},
                )
            else:
                events.emit(
                    "tool_end",
                    "harness",
                    name,
                    status="failed",
                    state=state.value,
                    duration_ms=duration,
                    detail={"error": type(error).__name__, "message": str(error)[:200]},
                )
            raise
        duration = round((perf_counter() - started) * 1000)
        self._audit(ToolAuditEvent(tool_name=name, status="succeeded", duration_ms=duration))
        events.emit(
            "tool_end",
            "harness",
            name,
            status="succeeded",
            state=state.value,
            duration_ms=duration,
            detail={"output": result},
        )
        return result

    async def run(self, calls: list[ToolCall], state: WorkflowState) -> list[BaseModel]:
        if len(calls) > self.max_calls - self.calls:
            raise ToolLimitError("Workflow plan exceeds the remaining tool-call budget")
        results = []
        for request in calls:
            results.append(await self.call(request.name, request.arguments, state))
        return results

    def _audit(self, event: ToolAuditEvent) -> None:
        if self.audit_sink:
            self.audit_sink(event)


class RecipeInput(BaseModel):
    recipe: Recipe


class ServingInput(RecipeInput):
    servings: int


class IngredientList(BaseModel):
    ingredients: list[Ingredient]


class MissingInput(BaseModel):
    ingredients: list[Ingredient]
    pantry: list[PantryItem]
    assume_none: bool = False


class MissingOutput(BaseModel):
    items: list[MissingIngredient]


class SearchItem(BaseModel):
    ingredient_name: str
    missing_quantity: Decimal
    unit: str


class SearchInput(BaseModel):
    items: list[SearchItem]


class SearchOutput(BaseModel):
    results: list[IngredientProductResults]


class CartItemsInput(BaseModel):
    items: list[RetailerCartItem]


class AddToCartInput(CartItemsInput):
    approval_id: str


class GetCartInput(BaseModel):
    cart_version: str
    fallback: RetailerCart | None = None


class CartLookup(BaseModel):
    cart: RetailerCart | None


class CheckoutInput(BaseModel):
    cart: RetailerCart
    approval_id: str
    cart_version: str
    payment: PaymentOption


class OrderStatusInput(BaseModel):
    approval_id: str
    cart: RetailerCart | None = None


class NoInput(BaseModel):
    pass


class PaymentOptionsOutput(BaseModel):
    options: list[PaymentOption]


class CheckPaymentInput(BaseModel):
    order_id: str
    payment_ref: dict[str, object]


class OrderLookup(BaseModel):
    order: OrderResult | None


# Stage permissions from docs/TECHNICAL_DESIGN.md ("Tool permission by stage").
PANTRY_STATES = frozenset({WorkflowState.INGREDIENTS_CONFIRMED, WorkflowState.PANTRY_CHECKED})
DISCOVERY_STATES = frozenset(
    {WorkflowState.RETAILER_SELECTED, WorkflowState.PRODUCTS_AWAITING_CONFIRMATION}
)
CART_READ_STATES = frozenset(
    {
        WorkflowState.PRODUCTS_CONFIRMED,
        WorkflowState.CART_UPDATED,
        WorkflowState.CART_VERIFIED,
        WorkflowState.AWAITING_ORDER_APPROVAL,
        WorkflowState.ORDER_SUBMITTED,
    }
)


def _register_retailer_tools(registry: ToolRegistry, adapter: RetailerAdapter) -> None:
    async def search(args: SearchInput) -> SearchOutput:
        names = [item.ingredient_name for item in args.items]
        search_many = getattr(adapter, "search_many", None)
        if search_many is not None:  # live adapters batch the whole list in one session
            found: dict[str, list[ProductCandidate]] = await search_many(names)
        else:
            found = {name: await adapter.search_products(name) for name in names}
        results = []
        for item in args.items:
            candidates = found.get(item.ingredient_name, [])
            results.append(
                IngredientProductResults(
                    ingredient_name=item.ingredient_name,
                    missing_quantity=item.missing_quantity,
                    unit=item.unit,
                    candidates=candidates,
                )
            )
        return SearchOutput(results=results)

    async def prepare_cart(args: CartItemsInput) -> RetailerCart:
        return await adapter.create_cart(args.items)

    async def add_to_cart(args: AddToCartInput) -> RetailerCart:
        return await adapter.update_cart(args.items, args.approval_id)

    async def get_cart(args: GetCartInput) -> CartLookup:
        return CartLookup(cart=await adapter.get_cart(args.cart_version, args.fallback))

    async def checkout(args: CheckoutInput) -> OrderResult:
        return await adapter.checkout(args.cart, args.approval_id, args.cart_version, args.payment)

    async def order_status(args: OrderStatusInput) -> OrderLookup:
        return OrderLookup(order=await adapter.get_order_by_approval(args.approval_id, args.cart))

    async def payment_options(_: NoInput) -> PaymentOptionsOutput:
        return PaymentOptionsOutput(options=await adapter.get_payment_options())

    async def check_payment(args: CheckPaymentInput) -> PaymentStatus:
        return await adapter.check_payment(args.order_id, args.payment_ref)

    registry.register(
        ToolSpec(
            "retailer_search_products",
            SearchInput,
            SearchOutput,
            DISCOVERY_STATES,
            search,
            timeout_seconds=90,
        )
    )
    # Prices the selected products without touching the retailer cart.
    registry.register(
        ToolSpec(
            "retailer_prepare_cart",
            CartItemsInput,
            RetailerCart,
            frozenset({WorkflowState.PRODUCTS_AWAITING_CONFIRMATION}),
            prepare_cart,
            timeout_seconds=30,
        )
    )
    # Side effect: only after the user approved the exact products and quantities.
    registry.register(
        ToolSpec(
            "retailer_add_to_cart",
            AddToCartInput,
            RetailerCart,
            frozenset({WorkflowState.PRODUCTS_CONFIRMED}),
            add_to_cart,
            timeout_seconds=45,
            writes=True,
        )
    )
    registry.register(
        ToolSpec(
            "retailer_get_cart",
            GetCartInput,
            CartLookup,
            CART_READ_STATES,
            get_cart,
            timeout_seconds=30,
        )
    )
    # Read-only: the payment methods the retailer offers for the verified cart.
    registry.register(
        ToolSpec(
            "retailer_get_payment_options",
            NoInput,
            PaymentOptionsOutput,
            frozenset({WorkflowState.CART_VERIFIED}),
            payment_options,
            timeout_seconds=30,
        )
    )
    # Side effect: only once a fresh order approval moved the session to ORDER_SUBMITTED.
    registry.register(
        ToolSpec(
            "retailer_checkout",
            CheckoutInput,
            OrderResult,
            frozenset({WorkflowState.ORDER_SUBMITTED}),
            checkout,
            timeout_seconds=60,
            writes=True,
        )
    )
    registry.register(
        ToolSpec(
            "retailer_get_order_status",
            OrderStatusInput,
            OrderLookup,
            frozenset({WorkflowState.ORDER_SUBMITTED}),
            order_status,
            timeout_seconds=30,
        )
    )
    # Polls a pending UPI payment and confirms the order once Swiggy reports success.
    registry.register(
        ToolSpec(
            "retailer_check_payment",
            CheckPaymentInput,
            PaymentStatus,
            frozenset({WorkflowState.ORDER_SUBMITTED}),
            check_payment,
            timeout_seconds=30,
        )
    )


def build_registry(adapter: RetailerAdapter | None = None) -> ToolRegistry:
    registry = ToolRegistry()
    preparation = frozenset(
        {WorkflowState.RECIPE_READY, WorkflowState.INGREDIENTS_AWAITING_CONFIRMATION}
    )
    registry.register(
        ToolSpec(
            "scale_recipe",
            ServingInput,
            Recipe,
            preparation,
            lambda args: scale_recipe(args.recipe, args.servings),
        )
    )
    registry.register(
        ToolSpec(
            "normalise_ingredients",
            IngredientList,
            IngredientList,
            preparation,
            lambda args: {"ingredients": [normalise_ingredient(item) for item in args.ingredients]},
        )
    )
    registry.register(
        ToolSpec(
            "calculate_missing_ingredients",
            MissingInput,
            MissingOutput,
            PANTRY_STATES | DISCOVERY_STATES,
            lambda args: {
                "items": calculate_missing(
                    args.ingredients, [] if args.assume_none else args.pantry
                )
            },
        )
    )
    if adapter is not None:
        _register_retailer_tools(registry, adapter)
    return registry
