from recipe_to_basket.services.recipe_extraction import (
    parse_ingredient_text,
    parse_jsonld_recipe,
    parse_microdata_recipe,
)


def test_extracts_schema_org_recipe_jsonld() -> None:
    html = """<script type="application/ld+json">{
      "@context":"https://schema.org", "@type":"Recipe", "name":"Tomato soup",
      "recipeYield":"2 servings", "recipeIngredient":["500 ml water", "2 tomatoes"],
      "recipeInstructions":[{"@type":"HowToStep", "text":"Chop the tomatoes."}]
    }</script>"""
    recipe = parse_jsonld_recipe(html, "https://recipes.example/soup")
    assert recipe is not None
    assert recipe.title == "Tomato soup"
    assert recipe.servings == 2
    assert recipe.ingredients[0].name == "water"
    assert recipe.instructions == ["Chop the tomatoes."]


def test_invalid_jsonld_is_ignored() -> None:
    assert (
        parse_jsonld_recipe(
            '<script type="application/ld+json">{bad}</script>', "https://example.com"
        )
        is None
    )


def test_user_edited_ingredient_line_is_parsed_deterministically() -> None:
    item = parse_ingredient_text("2 tbsp olive oil")
    assert item.name == "olive oil"
    assert str(item.quantity) == "2"
    assert item.unit == "tbsp"


def test_extracts_recipe_microdata_without_model() -> None:
    html = """<h1 itemprop="name">Simple soup</h1>
      <span itemprop="recipeYield">3 servings</span>
      <li itemprop="recipeIngredient">2 carrots</li>
      <li itemprop="recipeInstructions">Chop and simmer.</li>"""
    recipe = parse_microdata_recipe(html, "https://recipes.example/simple-soup")
    assert recipe is not None
    assert recipe.title == "Simple soup"
    assert recipe.servings == 3
    assert recipe.ingredients[0].name == "carrots"


def _resolve_to(monkeypatch, address: str) -> None:
    import socket

    monkeypatch.setattr(
        socket, "getaddrinfo", lambda host, port, *args, **kwargs: [(2, 1, 6, "", (address, port))]
    )


def test_public_recipe_url_is_accepted(monkeypatch) -> None:
    from recipe_to_basket.services.recipe_extraction import _public_web_url

    _resolve_to(monkeypatch, "93.184.216.34")
    assert _public_web_url("https://recipes.example/soup")


def test_private_and_loopback_urls_are_refused(monkeypatch) -> None:
    from recipe_to_basket.services.recipe_extraction import _public_web_url

    for address in ("127.0.0.1", "10.0.0.5", "192.168.1.10", "169.254.169.254"):
        _resolve_to(monkeypatch, address)
        assert not _public_web_url("http://internal.example/recipe")
    assert not _public_web_url("ftp://recipes.example/soup")
    assert not _public_web_url("https://user@recipes.example/soup")
