"""Turn one recipe line such as "1 onion, thinly sliced" into a clean ingredient.

Plain code, no model: the same line always gives the same result. A word after the number
only counts as a unit when it is a real unit, so "1 onion" is one piece of onion, never an
ingredient called by its preparation note with "onion" as the unit.
"""

import re
from decimal import Decimal, InvalidOperation

FRACTIONS = {"½": ".5", "¼": ".25", "¾": ".75", "⅓": ".333", "⅔": ".667", "⅛": ".125"}

# Real units, mapped to the canonical unit used everywhere else.
UNIT_WORDS = {
    "g": "g",
    "gm": "g",
    "gms": "g",
    "gram": "g",
    "grams": "g",
    "gr": "g",
    "kg": "kg",
    "kgs": "kg",
    "kilo": "kg",
    "kilos": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "ml": "ml",
    "millilitre": "ml",
    "millilitres": "ml",
    "milliliter": "ml",
    "milliliters": "ml",
    "l": "l",
    "litre": "l",
    "litres": "l",
    "liter": "l",
    "liters": "l",
    "ltr": "l",
    "tsp": "tsp",
    "teaspoon": "tsp",
    "teaspoons": "tsp",
    "tbsp": "tbsp",
    "tbs": "tbsp",
    "tablespoon": "tbsp",
    "tablespoons": "tbsp",
    "cup": "cup",
    "cups": "cup",
    "oz": "oz",
    "ounce": "oz",
    "ounces": "oz",
    "lb": "lb",
    "lbs": "lb",
    "pound": "lb",
    "pounds": "lb",
    "clove": "clove",
    "cloves": "clove",
    "pinch": "pinch",
    "pinches": "pinch",
    "bunch": "bunch",
    "bunches": "bunch",
    "handful": "handful",
    "handfuls": "handful",
    "sprig": "sprig",
    "sprigs": "sprig",
    "can": "can",
    "cans": "can",
    "tin": "can",
    "tins": "can",
    "pack": "pack",
    "packs": "pack",
    "packet": "pack",
    "packets": "pack",
    "stick": "stick",
    "sticks": "stick",
    "slice": "slice",
    "slices": "slice",
    "piece": "piece",
    "pieces": "piece",
    "pcs": "piece",
    "pc": "piece",
    "inch": "inch",
    "inches": "inch",
    "cm": "cm",
}
SIZE_WORDS = {
    "small",
    "medium",
    "large",
    "big",
    "heaped",
    "level",
    "generous",
    "thumb-sized",
    "few",
    "couple",
    "good",
}
PREP_WORDS = {
    "chopped",
    "finely",
    "roughly",
    "thinly",
    "sliced",
    "diced",
    "minced",
    "crushed",
    "grated",
    "peeled",
    "deseeded",
    "seeded",
    "halved",
    "quartered",
    "beaten",
    "softened",
    "melted",
    "toasted",
    "trimmed",
    "rinsed",
    "drained",
    "shredded",
    "cubed",
    "torn",
    "freshly",
    "lightly",
    "coarsely",
    "cut",
    "into",
    "and",
    "julienned",
    "mashed",
}
SERVE_NOTE = re.compile(
    r"\b(to serve|to garnish|for garnish|for serving|optional)\b", re.IGNORECASE
)
NUMBER = r"(?:\d+\s+\d+/\d+|\d+/\d+|\d*\.\d+|\d+)"
LEADING = re.compile(
    rf"^\s*(?P<num>{NUMBER}|an?\b)(?:\s*(?:-|–|to)\s*(?P<upper>{NUMBER}))?\s*(?P<rest>.*)$",
    re.IGNORECASE,
)
# Words whose singular is not "drop the s".
KEEP_PLURAL = {"leaves", "molasses", "hummus", "couscous", "asparagus", "peas", "oats"}
IRREGULAR = {"chillies": "chilli", "chilies": "chili", "cookies": "cookie", "loaves": "loaf"}
CONTAINERS = {"can", "tin", "jar", "pack", "packet", "bottle", "carton", "pot", "tub"}
MULTIPLY = re.compile(rf"^\s*({NUMBER})\s*[x×]\s*({NUMBER})\s*([a-zA-Z]+)\b", re.IGNORECASE)


def _number(text: str) -> Decimal | None:
    text = text.strip().casefold()
    if text in {"a", "an"}:
        return Decimal(1)
    try:
        if " " in text:
            whole, frac = text.split(None, 1)
            top, bottom = frac.split("/")
            return Decimal(whole) + Decimal(top) / Decimal(bottom)
        if "/" in text:
            top, bottom = text.split("/")
            return Decimal(top) / Decimal(bottom)
        return Decimal(text)
    except (InvalidOperation, ZeroDivisionError, ValueError):
        return None


def singular(word: str) -> str:
    if word in IRREGULAR:
        return IRREGULAR[word]
    if word in KEEP_PLURAL or len(word) < 4:
        return word
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("toes", "oes")):
        return word[:-2]
    if word.endswith(("ches", "shes", "xes", "sses")):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _strip_prep(words: list[str], notes: list[str]) -> list[str]:
    """Move preparation words at either end of the name into the notes."""
    lead, tail = [], []
    while words and (words[0] in PREP_WORDS or words[0] in SIZE_WORDS):
        lead.append(words.pop(0))
    while words and words[-1] in PREP_WORDS:
        tail.insert(0, words.pop())
    notes.extend(" ".join(part) for part in (lead, tail) if part)
    return words


def parse_line(raw: str) -> dict:
    """Return name, quantity, unit, preparation_note and optional for one recipe line."""
    text = raw.strip()
    text = re.sub(
        r"(\d)\s*([½¼¾⅓⅔⅛])",
        lambda m: str(Decimal(m.group(1)) + Decimal(FRACTIONS[m.group(2)])),
        text,
    )
    for symbol, value in FRACTIONS.items():
        text = text.replace(symbol, "0" + value)
    text = " ".join(text.split())
    notes: list[str] = []
    optional = bool(SERVE_NOTE.search(text))
    for inner in re.findall(r"\(([^)]*)\)", text):
        notes.append(inner.strip())
    text = re.sub(r"\([^)]*\)", " ", text)
    main, _, after = text.partition(",")
    if after.strip():
        notes.append(after.strip())
    main = SERVE_NOTE.sub(" ", main)
    head, sep, alternative = main.partition(" or ")
    if sep and head.strip():
        notes.append("or " + alternative.strip())
        main = head
    quantity: Decimal | None = None
    unit: str | None = None
    multiply = MULTIPLY.match(main)
    if multiply and multiply.group(3).casefold() in UNIT_WORDS:
        count, size = _number(multiply.group(1)), _number(multiply.group(2))
        if count is not None and size is not None:
            main = f"{count * size} {multiply.group(3)} {main[multiply.end() :]}"
    match = LEADING.match(main)
    rest = main
    if match and _number(match.group("num")) is not None and match.group("rest").strip():
        quantity = _number(match.group("upper") or match.group("num"))
        rest = match.group("rest")
    # "100g" leaves "g yogurt"; "2 large onions" leaves "large onions".
    words = re.findall(r"[a-zA-Z][a-zA-Z'\-&]*", rest.casefold())
    sizes = []
    while words and words[0] in SIZE_WORDS:
        sizes.append(words.pop(0))
    if words and words[0].rstrip(".") in UNIT_WORDS and len(words) > 1:
        unit = UNIT_WORDS[words.pop(0).rstrip(".")]
        if quantity is None:  # "thumb-sized piece ginger" is one piece
            quantity = Decimal(1)
    while words and words[0] in SIZE_WORDS:
        sizes.append(words.pop(0))
    if words and words[0] == "of":
        words.pop(0)
    if len(words) > 1 and words[0] in CONTAINERS:
        sizes.append(words.pop(0))
    notes[:0] = [" ".join(sizes)] if sizes else []
    words = _strip_prep(words, notes)
    # "3 garlic cloves" means three cloves of garlic.
    if unit is None and len(words) > 1 and words[-1] in {"clove", "cloves"}:
        unit = "clove"
        words.pop()
    if words and words[0] in {"clove", "cloves"} and len(words) > 1:
        unit = unit or "clove"
        words.pop(0)
        if words and words[0] == "of":
            words.pop(0)
    if words:
        words[-1] = singular(words[-1])
    name = " ".join(words).strip(" -&") or raw.strip()
    note = "; ".join(dict.fromkeys(n for n in notes if n)) or None
    return {
        "name": name[:160],
        "quantity": quantity,
        "unit": unit,
        "preparation_note": note[:160] if note else None,
        "optional": optional,
    }
