from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, Field

from recipe_to_basket.domain.recipes import Ingredient, Recipe

UNIT_ALIASES = {
    "grams": "g",
    "gram": "g",
    "g": "g",
    "kilograms": "kg",
    "kilogram": "kg",
    "kg": "kg",
    "milliliters": "ml",
    "milliliter": "ml",
    "ml": "ml",
    "liters": "l",
    "liter": "l",
    "l": "l",
    "teaspoons": "tsp",
    "teaspoon": "tsp",
    "tsp": "tsp",
    "tablespoons": "tbsp",
    "tablespoon": "tbsp",
    "tbsp": "tbsp",
    "pieces": "piece",
    "piece": "piece",
    "pcs": "piece",
    "cloves": "clove",
    "clove": "clove",
}
TO_BASE = {
    "kg": ("mass", Decimal(1000)),
    "g": ("mass", Decimal(1)),
    "l": ("volume", Decimal(1000)),
    "ml": ("volume", Decimal(1)),
    "tbsp": ("volume", Decimal(15)),
    "tsp": ("volume", Decimal(5)),
    "piece": ("count", Decimal(1)),
    "clove": ("clove", Decimal(1)),
}


def canonical_name(name: str) -> str:
    return " ".join(name.casefold().strip().split())


def canonical_unit(unit: str | None) -> str | None:
    if unit is None:
        return None
    key = unit.casefold().strip().rstrip(".")
    return UNIT_ALIASES.get(key, key)


def convert(quantity: Decimal, from_unit: str, to_unit: str) -> Decimal | None:
    source, target = canonical_unit(from_unit), canonical_unit(to_unit)
    if source not in TO_BASE or target not in TO_BASE or TO_BASE[source][0] != TO_BASE[target][0]:
        return None
    return quantity * TO_BASE[source][1] / TO_BASE[target][1]


def normalise_ingredient(item: Ingredient) -> Ingredient:
    unit = canonical_unit(item.unit)
    if unit is None and item.quantity is not None:
        # A bare count such as "2 tomatoes" means pieces.
        unit = "piece"
    return item.model_copy(update={"name": canonical_name(item.name), "unit": unit})


def scale_recipe(recipe: Recipe, servings: int) -> Recipe:
    if servings < 1 or servings > 100:
        raise ValueError("Servings must be between 1 and 100")
    factor = Decimal(servings) / Decimal(recipe.servings)
    return recipe.model_copy(
        update={
            "servings": servings,
            "ingredients": [
                item.model_copy(
                    update={
                        "quantity": _tidy(item.quantity * factor)
                        if item.quantity is not None
                        else None,
                        # The original line holds the unscaled amount; drop it so nothing
                        # parses it back.
                        "source_text": item.source_text if factor == 1 else None,
                    }
                )
                for item in recipe.ingredients
            ],
        }
    )


def _tidy(quantity: Decimal) -> Decimal:
    """Two decimals at most, no trailing zeros: 66.666… -> 66.67, 1.50 -> 1.5."""
    rounded = quantity.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP).normalize()
    return Decimal(format(rounded, "f"))


class PantryItem(BaseModel):
    name: str = Field(min_length=1)
    # None means "I have enough of this for the recipe".
    quantity: Decimal | None = Field(default=None, ge=0)
    unit: str | None = None


class MissingIngredient(BaseModel):
    name: str
    required_quantity: Decimal | None
    pantry_quantity_used: Decimal
    missing_quantity: Decimal | None
    unit: str | None
    uncertain: bool = False
    enough: bool = False  # you said you have enough


def calculate_missing(
    required: list[Ingredient], pantry: list[PantryItem]
) -> list[MissingIngredient]:
    result = []
    indexed: dict[str, list[PantryItem]] = {}
    for item in pantry:
        indexed.setdefault(canonical_name(item.name), []).append(item)
    for ingredient in required:
        need = normalise_ingredient(ingredient)
        available = Decimal(0)
        uncertain = need.quantity is None or need.unit is None
        stocks = indexed.get(need.name, [])
        if any(stock.quantity is None for stock in stocks):
            result.append(
                MissingIngredient(
                    name=need.name,
                    required_quantity=need.quantity,
                    pantry_quantity_used=need.quantity or Decimal(0),
                    missing_quantity=Decimal(0) if need.quantity is not None else None,
                    unit=need.unit,
                    uncertain=False,
                    enough=True,
                )
            )
            continue
        for stock in stocks:
            stock_unit = canonical_unit(stock.unit)
            if need.quantity is None or need.unit is None:
                uncertain = True
                continue
            if stock_unit == need.unit:
                available += stock.quantity
            elif stock_unit and need.unit:
                converted = convert(stock.quantity, stock_unit, need.unit)
                if converted is not None:
                    available += converted
                else:
                    uncertain = True
            else:
                uncertain = True
        missing = (
            max(Decimal(0), need.quantity - available)
            if need.quantity is not None and need.unit is not None
            else None
        )
        result.append(
            MissingIngredient(
                name=need.name,
                required_quantity=need.quantity,
                pantry_quantity_used=min(available, need.quantity)
                if need.quantity is not None
                else Decimal(0),
                missing_quantity=missing,
                unit=need.unit,
                uncertain=uncertain,
            )
        )
    return result
