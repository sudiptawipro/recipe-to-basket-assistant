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
    # How many the recipe page itself says it serves; None when the page doesn't say.
    page_servings: int | None = Field(default=None, ge=1, le=100)
    # One line for the panel, such as "The recipe serves 4; quantities scaled to 2."
    servings_note: str | None = Field(default=None, max_length=200)


class ClippedPage(BaseModel):
    """The recipe page open in your browser, clipped by the extension: its address and the
    schema.org data blocks it carries. Read as data only; nothing on the page is run."""

    url: HttpUrl | None = None  # None for the extension's own sample page
    title: str | None = Field(default=None, max_length=300)
    jsonld: list[str] = Field(default_factory=list, max_length=12)

    def model_post_init(self, __context: object, /) -> None:
        if self.url is None and not self.jsonld:
            raise ValueError("A clip needs the page address or its recipe data")
        if sum(len(block) for block in self.jsonld) > 600_000:
            raise ValueError("Clipped page data is too large")


class CreateSessionRequest(BaseModel):
    dish: str | None = Field(default=None, min_length=3, max_length=500)
    recipe_url: HttpUrl | None = None
    clipped: ClippedPage | None = None
    servings: int = Field(default=2, ge=1, le=100)

    def model_post_init(self, __context: object, /) -> None:
        if sum(bool(x) for x in (self.dish, self.recipe_url, self.clipped)) != 1:
            raise ValueError("Provide exactly one of dish, recipe_url or clipped")


class RecipeSession(BaseModel):
    session_id: str
    state: str
    recipe: Recipe
