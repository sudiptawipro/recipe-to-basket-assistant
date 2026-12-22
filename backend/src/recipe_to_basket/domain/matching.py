"""Does a shop's product match the ingredient? Plain code, so a wrong match is visible.

A product matches when its name contains the ingredient's main word (the last word, such as
"onion" in "red onion"), and every other word that carries meaning ("coconut" in "coconut
milk"). Words that only describe ("fresh", "ground", "vegetable") may be missing. Common
Hindi names on Indian shops count as the same word, so "Dhania" matches coriander.
"""

import re
from decimal import Decimal

from recipe_to_basket.domain.ingredient_text import singular

SAME_WORD = [
    {"coriander", "dhania", "cilantro"},
    {"onion", "pyaz", "pyaaz", "kanda"},
    {"garlic", "lehsun", "lahsun", "lasun"},
    {"ginger", "adrak"},
    {"tomato", "tamatar"},
    {"potato", "aloo", "alu"},
    {"yogurt", "yoghurt", "curd", "dahi"},
    {"cumin", "jeera", "jira"},
    {"turmeric", "haldi"},
    {"chilli", "chili", "chilly", "mirch", "mirchi"},
    {"cardamom", "elaichi", "elachi"},
    {"clove", "laung", "lavang"},
    {"cinnamon", "dalchini"},
    {"spinach", "palak"},
    {"fenugreek", "methi"},
    {"cauliflower", "gobi", "gobhi"},
    {"chickpea", "chana", "chole", "kabuli"},
    {"flour", "atta", "maida"},
    {"cottage", "paneer"},
    {"aubergine", "eggplant", "brinjal", "baingan"},
    {"courgette", "zucchini"},
    {"capsicum", "shimla"},
    {"prawn", "shrimp"},
    {"mince", "minced", "keema"},
    {"bread", "naan"},
    {"almond", "badam"},
    {"cashew", "kaju"},
    {"lentil", "dal", "daal"},
    {"mustard", "sarson", "rai"},
]
CANON = {word: min(group) for group in SAME_WORD for word in group}
# Words that describe an ingredient without changing what it is.
DESCRIBING = {
    "fresh",
    "ground",
    "dried",
    "dry",
    "whole",
    "vegetable",
    "cooking",
    "plain",
    "organic",
    "boneless",
    "skinless",
    "large",
    "small",
    "medium",
    "ripe",
    "raw",
    "free",
    "range",
    "pure",
    "fine",
    "chopped",
    "sliced",
    "frozen",
    "natural",
    "full",
    "fat",
    "low",
    "light",
    "extra",
    "virgin",
    "unsalted",
    "salted",
    "of",
    "and",
    "pod",
    "seed",
    "leaves",
    "leaf",
    "stick",
}
# Words that turn a fresh ingredient into a different product: "onion" is not onion powder,
# "garlic" is not ginger garlic paste, "tomato" is not ketchup. A product with one of these
# matches only when the ingredient itself says it.
MADE_INTO = {
    "powder",
    "paste",
    "sauce",
    "ketchup",
    "chips",
    "crisps",
    "pickle",
    "achar",
    "puree",
    "flakes",
    "rings",
    "seasoning",
    "masala",
    "juice",
    "drink",
    "chocolate",
    "biscuit",
    "cookie",
    "cake",
    "candy",
    "noodle",
    "soup",
    "mix",
    "instant",
    "oil",
    "vinegar",
    "jam",
    "spread",
    "essence",
    "extract",
    "syrup",
    "namkeen",
    "bhujia",
    "papad",
    "dip",
    "flour",
    "bran",
    "sweet",
    "fried",
    "dehydrated",
    "granule",
    "cube",
    "cream",
    "shampoo",
    "soap",
    "toothpaste",
}
MATCH = Decimal("1.00")
CLOSE = Decimal("0.80")


def _words(text: str) -> list[str]:
    return [CANON.get(singular(w), singular(w)) for w in re.findall(r"[a-z]+", text.casefold())]


def main_word(ingredient_name: str) -> str | None:
    words = [w for w in _words(ingredient_name) if w not in DESCRIBING]
    return words[-1] if words else None


def match_score(ingredient_name: str, product_name: str) -> Decimal:
    """1.00 every meaningful word found, 0.80 the main word plus describing words only
    missing, 0 when the main word or another meaningful word is missing."""
    wanted = _words(ingredient_name)
    found = set(_words(product_name))
    head = main_word(ingredient_name)
    if head is None:
        head = wanted[-1] if wanted else None
    if head is None or head not in found:
        return Decimal(0)
    made_into = {CANON.get(w, w) for w in MADE_INTO}
    if any(w in made_into and w not in set(wanted) for w in found):
        return Decimal(0)
    meaningful = [w for w in wanted if w not in DESCRIBING]
    if any(w not in found for w in meaningful):
        return Decimal(0)
    describing = [w for w in wanted if w in DESCRIBING]
    return MATCH if all(w in found for w in describing) else CLOSE


def simpler_query(ingredient_name: str) -> str | None:
    """A shorter search for a second try: the meaningful words only, or the main word."""
    meaningful = [w for w in re.findall(r"[a-z]+", ingredient_name.casefold())]
    kept = [w for w in meaningful if singular(w) not in DESCRIBING]
    query = " ".join(kept) or None
    if query and query != " ".join(meaningful):
        return query
    return None


# Rough weight of one piece or clove, so "1 onion" can be compared with a 1 kg pack.
# Used only to size packs and find the best value; the amount you approve is still yours.
TYPICAL_GRAMS = {
    "kanda": 150,
    "tomato": 100,
    "alu": 150,
    "carrot": 80,
    "lahsun": 5,
    "adrak": 30,
    "chilli": 5,
    "lemon": 60,
    "lime": 40,
    "capsicum": 150,
    "cucumber": 250,
    "banana": 120,
    "apple": 180,
    "egg": 55,
    "aubergine": 250,
    "shallot": 30,
    # Meat sold by weight but written as pieces in recipes (boneless, raw).
    "thigh": 110,
    "breast": 200,
    "drumstick": 100,
    "wing": 90,
    "fillet": 150,
}


def approx_grams(ingredient_name: str, quantity, unit: str):
    """The quantity in grams for a counted item, or None when no typical weight is known."""
    from decimal import Decimal as D

    if unit not in {"piece", "clove"}:
        return None
    head = main_word(ingredient_name)
    if unit == "clove":
        head = "lahsun"
    grams = TYPICAL_GRAMS.get(head or "")
    return D(grams) * D(quantity) if grams else None
