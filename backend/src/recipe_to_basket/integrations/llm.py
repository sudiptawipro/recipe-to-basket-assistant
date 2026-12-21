import asyncio
from abc import ABC, abstractmethod
from decimal import Decimal

from google import genai
from google.genai import types
from pydantic import BaseModel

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
        response = await asyncio.to_thread(
            self._client.models.generate_content,
            model=self._model,
            contents=request,
            config=types.GenerateContentConfig(
                response_mime_type="application/json", response_schema=ModelRecipe
            ),
        )
        if not response.text:
            raise ValueError("Recipe provider returned an empty response")
        return to_domain_recipe(ModelRecipe.model_validate_json(response.text), servings)


def recipe_provider() -> RecipeProvider:
    if settings.gemini_api_key is None or not settings.gemini_api_key.get_secret_value().strip():
        raise RuntimeError("Recipe generation is not configured; set GEMINI_API_KEY in .env")
    return GeminiRecipeProvider(settings.gemini_api_key.get_secret_value(), settings.gemini_model)
