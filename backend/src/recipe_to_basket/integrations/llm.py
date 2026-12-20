import asyncio
from abc import ABC, abstractmethod

from google import genai
from google.genai import types

from recipe_to_basket.config import settings
from recipe_to_basket.domain.recipes import Recipe


class RecipeProvider(ABC):
    @abstractmethod
    async def create_recipe(self, prompt: str, servings: int) -> Recipe: ...


class GeminiRecipeProvider(RecipeProvider):
    def __init__(self, api_key: str, model: str = "gemini-2.5-flash") -> None:
        self._client = genai.Client(api_key=api_key)
        self._model = model

    async def create_recipe(self, prompt: str, servings: int) -> Recipe:
        request = (
            f"Create a practical home-cooking recipe for: {prompt}. "
            f"Use exactly {servings} servings. Return ingredients with quantities and units, "
            "and concise ordered cooking instructions. Do not include nutrition or medical claims."
        )
        response = await asyncio.to_thread(
            self._client.models.generate_content,
            model=self._model,
            contents=request,
            config=types.GenerateContentConfig(
                response_mime_type="application/json", response_schema=Recipe
            ),
        )
        if not response.text:
            raise ValueError("Recipe provider returned an empty response")
        recipe = Recipe.model_validate_json(response.text)
        return recipe.model_copy(update={"servings": servings})


def recipe_provider() -> RecipeProvider:
    if settings.gemini_api_key is None or not settings.gemini_api_key.get_secret_value().strip():
        raise RuntimeError("Recipe generation is not configured; set GEMINI_API_KEY in .env")
    return GeminiRecipeProvider(settings.gemini_api_key.get_secret_value(), settings.gemini_model)
