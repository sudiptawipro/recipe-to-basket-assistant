import asyncio
import time
from abc import ABC, abstractmethod
from decimal import Decimal

from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from recipe_to_basket.agent import events
from recipe_to_basket.agent.tools import AgentStep, ModelUnavailableError, PlannerReply
from recipe_to_basket.config import settings
from recipe_to_basket.domain.recipes import Ingredient, Recipe


class RecipeProvider(ABC):
    @abstractmethod
    async def create_recipe(self, prompt: str, servings: int) -> Recipe: ...


class ModelIngredient(BaseModel):
    """Plain schema sent to the model.

    It has no Decimal patterns, URL formats or length limits, because structured-output
    APIs may reject those. The domain ``Recipe`` validates the answer afterwards, so a bad
    answer still fails safely.
    """

    name: str
    quantity: float | None = None
    unit: str | None = None
    optional: bool = False
    preparation_note: str | None = None


class ModelRecipe(BaseModel):
    title: str
    ingredients: list[ModelIngredient]
    instructions: list[str]


def record_model_call(
    model: str,
    purpose: str,
    prompt: str,
    schema: str,
    response: object,
    latency_ms: int,
    error: str | None,
) -> None:
    """Show a model call in the live view: what it was asked, the schema, and the outcome."""
    usage = getattr(response, "usage_metadata", None)
    run = events.current()
    if run is not None:
        run.model = model
    events.emit(
        "model_call",
        "model",
        purpose,
        status="invalid" if error else "valid",
        duration_ms=latency_ms,
        detail={
            "model": model,
            "prompt": prompt[:400],
            "schema": schema,
            "validation": error[:200] if error else "passed",
            "input_units": getattr(usage, "prompt_token_count", None),
            "output_units": getattr(usage, "candidates_token_count", None),
        },
    )


def to_domain_recipe(raw: ModelRecipe, servings: int) -> Recipe:
    ingredients = []
    for item in raw.ingredients:
        quantity = None
        if item.quantity is not None and item.quantity >= 0:
            # Plain notation: 400.0 becomes 400, never 4E+2.
            quantity = Decimal(format(Decimal(str(item.quantity)).normalize(), "f"))
        parts = [str(quantity) if quantity is not None else "", item.unit or "", item.name]
        ingredients.append(
            Ingredient(
                name=item.name,
                quantity=quantity,
                unit=item.unit or None,
                optional=item.optional,
                preparation_note=item.preparation_note,
                source_text=" ".join(part for part in parts if part)[:300],
            )
        )
    return Recipe(
        title=raw.title, servings=servings, ingredients=ingredients, instructions=raw.instructions
    )


class GeminiRecipeProvider(RecipeProvider):
    def __init__(self, api_key: str, model: str = "gemini-3.5-flash-lite") -> None:
        self._client = genai.Client(api_key=api_key)
        self._model = model

    async def create_recipe(self, prompt: str, servings: int) -> Recipe:
        request = (
            f"Create a practical home-cooking recipe for: {prompt}. "
            f"Use exactly {servings} servings. Give every ingredient a numeric quantity and a "
            "short unit (g, kg, ml, l, tsp, tbsp, piece, clove) where possible, and concise "
            "ordered cooking instructions. Do not include nutrition or medical claims."
        )
        started = time.perf_counter()
        exchange = events.log_query("Write the recipe", self._model, request)
        response = await asyncio.to_thread(
            self._client.models.generate_content,
            model=self._model,
            contents=request,
            config=types.GenerateContentConfig(
                response_mime_type="application/json", response_schema=ModelRecipe
            ),
        )
        latency = round((time.perf_counter() - started) * 1000)
        exchange["reply"] = response.text or ""
        try:
            if not response.text:
                raise ValueError("Recipe provider returned an empty response")
            recipe = to_domain_recipe(ModelRecipe.model_validate_json(response.text), servings)
        except ValueError as error:
            record_model_call(
                self._model,
                "generate_recipe",
                request,
                "ModelRecipe",
                response,
                latency,
                str(error),
            )
            raise
        record_model_call(
            self._model, "generate_recipe", request, "ModelRecipe", response, latency, None
        )
        return recipe


class GeminiPlanner:
    """The model behind the agent loop: one structured reply per step, nothing else."""

    def __init__(self, api_key: str, model: str) -> None:
        self._client = genai.Client(api_key=api_key)
        self.model = model

    async def step(self, prompt: str) -> PlannerReply:
        try:
            response = await asyncio.to_thread(
                self._client.models.generate_content,
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=AgentStep,
                    temperature=0.2,
                ),
            )
        except errors.ServerError as error:  # 5xx: Google's side, worth another try
            raise ModelUnavailableError(f"Gemini server error {error.code}") from error
        usage = getattr(response, "usage_metadata", None)
        return PlannerReply(
            text=response.text or "",
            input_units=getattr(usage, "prompt_token_count", None),
            output_units=getattr(usage, "candidates_token_count", None),
        )


def agent_planner() -> GeminiPlanner | None:
    """The planner for the agent loop, or None when the loop is off or no key is set."""
    if settings.agent_mode != "agent" or settings.gemini_api_key is None:
        return None
    key = settings.gemini_api_key.get_secret_value().strip()
    return GeminiPlanner(key, settings.gemini_model) if key else None


def recipe_provider() -> RecipeProvider:
    if settings.gemini_api_key is None or not settings.gemini_api_key.get_secret_value().strip():
        raise RuntimeError("Recipe generation is not configured; set GEMINI_API_KEY in .env")
    return GeminiRecipeProvider(settings.gemini_api_key.get_secret_value(), settings.gemini_model)
