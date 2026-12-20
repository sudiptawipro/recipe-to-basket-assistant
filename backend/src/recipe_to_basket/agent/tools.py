import asyncio
import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from pydantic import BaseModel

from recipe_to_basket.agent.workflow import WorkflowState
from recipe_to_basket.domain.ingredients import (
    MissingIngredient,
    PantryItem,
    calculate_missing,
    normalise_ingredient,
    scale_recipe,
)
from recipe_to_basket.domain.recipes import Ingredient, Recipe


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


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, tool: ToolSpec) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def allowed_names(self, state: WorkflowState) -> set[str]:
        return {name for name, tool in self._tools.items() if state in tool.allowed_states}

    async def invoke(
        self, name: str, payload: dict[str, Any], state: WorkflowState, timeout_seconds: float = 5
    ) -> BaseModel:
        tool = self._tools.get(name)
        if tool is None or state not in tool.allowed_states:
            raise ToolDeniedError(f"Tool is unavailable in state {state}")
        validated_input = tool.input_model.model_validate(payload)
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
            raise ToolLimitError("Workflow tool-call limit reached")
        self.calls += 1
        try:
            result = await self.registry.invoke(name, payload, state, self.timeout_seconds)
        except Exception as error:
            self._audit(
                ToolAuditEvent(
                    tool_name=name,
                    status="failed",
                    duration_ms=round((perf_counter() - started) * 1000),
                    error_code=type(error).__name__,
                )
            )
            raise
        self._audit(
            ToolAuditEvent(
                tool_name=name,
                status="succeeded",
                duration_ms=round((perf_counter() - started) * 1000),
            )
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


class MissingOutput(BaseModel):
    items: list[MissingIngredient]


def build_registry() -> ToolRegistry:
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
            frozenset({WorkflowState.INGREDIENTS_CONFIRMED, WorkflowState.PANTRY_CHECKED}),
            lambda args: {"items": calculate_missing(args.ingredients, args.pantry)},
        )
    )
    return registry
