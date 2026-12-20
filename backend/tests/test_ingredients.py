from decimal import Decimal

from recipe_to_basket.domain.ingredients import PantryItem, calculate_missing, convert, scale_recipe
from recipe_to_basket.domain.recipes import Ingredient, Recipe


def sample_recipe() -> Recipe:
    return Recipe(
        title="Soup",
        servings=2,
        ingredients=[Ingredient(name="water", quantity=Decimal(500), unit="ml")],
        instructions=["Boil."],
    )


def test_scale_recipe_uses_decimal_ratio() -> None:
    scaled = scale_recipe(sample_recipe(), 3)
    assert scaled.ingredients[0].quantity == Decimal("750.0")
    assert scaled.servings == 3


def test_convert_does_not_cross_mass_and_volume() -> None:
    assert convert(Decimal(1), "l", "ml") == Decimal(1000)
    assert convert(Decimal(1), "kg", "ml") is None


def test_pantry_subtraction_is_traceable() -> None:
    result = calculate_missing(
        sample_recipe().ingredients, [PantryItem(name="Water", quantity=Decimal(200), unit="ml")]
    )
    assert result[0].pantry_quantity_used == Decimal(200)
    assert result[0].missing_quantity == Decimal(300)


def test_bare_count_becomes_pieces() -> None:
    from recipe_to_basket.domain.ingredients import normalise_ingredient

    item = normalise_ingredient(Ingredient(name="Tomatoes", quantity=Decimal(2)))
    assert item.unit == "piece"
    assert normalise_ingredient(Ingredient(name="salt")).unit is None


def test_model_recipe_maps_to_domain_recipe() -> None:
    from recipe_to_basket.integrations.llm import ModelIngredient, ModelRecipe, to_domain_recipe

    recipe = to_domain_recipe(
        ModelRecipe(
            title="Curry",
            ingredients=[
                ModelIngredient(name="coconut milk", quantity=400.0, unit="ml"),
                ModelIngredient(name="salt"),
            ],
            instructions=["Cook"],
        ),
        servings=4,
    )
    assert recipe.servings == 4
    assert str(recipe.ingredients[0].quantity) == "400"
    assert recipe.ingredients[0].source_text == "400 ml coconut milk"
    assert recipe.ingredients[1].quantity is None
