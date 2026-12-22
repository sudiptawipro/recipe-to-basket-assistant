from decimal import Decimal

from pydantic import BaseModel, Field, HttpUrl


class Ingredient(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    quantity: Decimal | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=32)
    optional: bool = False
    preparation_note: str | None = Field(default=None, max_length=160)
    source_text: str | None = Field(default=None, max_length=300)


class Recipe(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    servings: int = Field(ge=1, le=100)
    ingredients: list[Ingredient] = Field(min_length=1, max_length=100)
    instructions: list[str] = Field(min_length=1, max_length=100)
    source_url: HttpUrl | None = None
    # A picture of the dish from the recipe page's own data, shown in the side panel.
    image_url: str | None = Field(default=None, max_length=1000, pattern=r"^https://")


class CreateSessionRequest(BaseModel):
    dish: str | None = Field(default=None, min_length=3, max_length=500)
    recipe_url: HttpUrl | None = None
    servings: int = Field(default=2, ge=1, le=100)

    def model_post_init(self, __context: object, /) -> None:
        if bool(self.dish) == bool(self.recipe_url):
            raise ValueError("Provide exactly one of dish or recipe_url")


class RecipeSession(BaseModel):
    session_id: str
    state: str
    recipe: Recipe
