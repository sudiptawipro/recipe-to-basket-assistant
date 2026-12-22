from decimal import Decimal

from recipe_to_basket.domain.ingredient_text import parse_line
from recipe_to_basket.domain.matching import match_score, simpler_query
from recipe_to_basket.domain.products import ProductCandidate, Retailer
from recipe_to_basket.main import _finish_result


def test_preparation_notes_are_not_ingredient_names() -> None:
    # From a live run: these became "thinly sliced" with unit "onion", and "cloves crushed"
    # with unit "garlic", so Swiggy was searched for the note.
    onion = parse_line("1 onion, thinly sliced")
    assert (onion["name"], onion["quantity"], onion["unit"]) == ("onion", Decimal(1), None)
    assert onion["preparation_note"] == "thinly sliced"
    garlic = parse_line("3 garlic cloves, crushed")
    assert (garlic["name"], garlic["quantity"], garlic["unit"]) == ("garlic", Decimal(3), "clove")


def test_units_sizes_and_serving_notes() -> None:
    assert parse_line("100g Greek yogurt")["name"] == "greek yogurt"
    coriander = parse_line("1 small bunch of coriander leaves chopped")
    assert (coriander["name"], coriander["unit"]) == ("coriander leaves", "bunch")
    naan = parse_line("naan breads or cooked basmati rice, to serve")
    assert naan["name"] == "naan bread" and naan["optional"] and naan["quantity"] is None
    tin = parse_line("1 x 400g tin chopped tomatoes")
    assert (tin["name"], tin["quantity"], tin["unit"]) == ("tomato", Decimal(400), "g")
    assert parse_line("1½ tsp garam masala")["quantity"] == Decimal("1.5")
    assert parse_line("2 green chillies (deseeded)")["name"] == "green chilli"


def test_a_product_must_contain_the_ingredient() -> None:
    assert match_score("onion", "Del Monte Sliced Black Olives") == 0
    assert match_score("garlic", "Supreme Harvest Cloves (Laung)") == 0
    assert match_score("coconut milk", "Amul Toned Milk") == 0
    assert match_score("onion", "Fresh Onion (Pyaz)") == 1
    assert match_score("coriander leaves", "Fresh Dhania Leaves") == 1
    assert match_score("vegetable oil", "Fortune Sunflower Oil") == Decimal("0.80")
    assert simpler_query("skinless boneless chicken thigh") == "chicken thigh"


def test_made_into_products_do_not_match_fresh_ingredients() -> None:
    assert match_score("onion", "Catch Onion Powder") == 0
    assert match_score("garlic", "Ginger Garlic Paste") == 0
    assert match_score("tomato", "Kissan Tomato Ketchup") == 0
    assert match_score("chicken", "Everest Chicken Masala") == 0
    assert match_score("rice", "Rice Flour") == 0
    assert match_score("milk", "Amul Milk Powder") == 0
    # When the ingredient says it, it matches.
    assert match_score("ginger garlic paste", "Ginger Garlic Paste") == 1
    assert match_score("garam masala", "Everest Garam Masala") == 1
    assert match_score("chilli powder", "Red Chilli Powder") == 1
    assert match_score("onion", "Onion 1 kg") == 1
    assert simpler_query("onion") is None


def _candidate(pid: str, name: str, size: int, unit: str, price: str) -> ProductCandidate:
    return ProductCandidate(
        retailer=Retailer.SWIGGY_INSTAMART,
        retailer_product_id=pid,
        ingredient_name="onion",
        display_name=name,
        pack_quantity=Decimal(size),
        pack_unit=unit,
        available=True,
        confidence=Decimal("0.95"),
        reason="Live Swiggy Instamart result",
        unit_price=Decimal(price),
    )


def test_nothing_matching_reads_as_not_available() -> None:
    item = {"missing_quantity": Decimal(1), "unit": "piece"}
    result = _finish_result(
        "onion", item, [_candidate("a", "Sliced Black Olives", 450, "g", "299")]
    )
    assert result.not_available and result.candidates == [] and result.hidden == 1


def test_best_value_covers_the_amount_for_least_spend() -> None:
    item = {"missing_quantity": Decimal(400), "unit": "ml"}
    result = _finish_result(
        "coconut milk",
        item,
        [
            _candidate("small", "Dabur Coconut Milk", 200, "ml", "82"),
            _candidate("big", "MTR Coconut Milk", 400, "ml", "139"),
        ],
    )
    assert result.best_value_product_id == "big"
    assert result.best_value_quantity == 1
    assert result.best_value_note == "1 x 400 ml covers 400 ml for Rs 139, the lowest spend"


def test_counted_items_are_sized_by_typical_weight() -> None:
    # 3 onions is about 450 g, so one 500 g bag at Rs 25 covers it for less than a 1 kg bag.
    item = {"missing_quantity": Decimal(3), "unit": "piece"}
    result = _finish_result(
        "onion",
        item,
        [
            _candidate("bag1kg", "Fresho Onion", 1, "kg", "42"),
            _candidate("bag500", "Fresh Onion (Pyaz)", 500, "g", "25"),
        ],
    )
    assert result.best_value_product_id == "bag500"
    assert result.best_value_quantity == 1
    assert "about the weight" in (result.best_value_note or "")


def test_chicken_thighs_by_weight_and_by_count_are_compared_fairly() -> None:
    # 6 boneless thighs is about 660 g: two 400 g packs (Rs 570) beat three 2-piece packs (Rs 804).
    item = {"missing_quantity": Decimal(6), "unit": "piece"}
    result = _finish_result(
        "chicken thighs boneless and skinless",
        item,
        [
            _candidate("g400", "Premium Chicken Boneless Thigh", 400, "g", "285"),
            _candidate("two", "Premium Chicken Thigh", 2, "piece", "268"),
        ],
    )
    assert result.best_value_product_id == "g400"
    assert result.best_value_quantity == 2
    assert "the lowest spend" in (result.best_value_note or "")


def test_no_best_value_claim_when_packs_cannot_be_compared() -> None:
    # Pieces against a gram pack with no typical weight: no pack is called best value.
    item = {"missing_quantity": Decimal(2), "unit": "piece"}
    result = _finish_result(
        "paneer",
        item,
        [
            _candidate("g200", "Amul Paneer", 200, "g", "95"),
            _candidate("pc", "Paneer Cube", 1, "piece", "60"),
        ],
    )
    assert result.best_value_product_id is None
