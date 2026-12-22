import asyncio
import ipaddress
import json
import re
import socket
from urllib.parse import urlsplit

import httpx

from recipe_to_basket.domain.ingredient_text import parse_line
from recipe_to_basket.domain.recipes import Ingredient, Recipe
from recipe_to_basket.integrations.llm import RecipeProvider, recipe_provider

MAX_PAGE_BYTES = 1_000_000


def _public_web_url(url: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username:
        return False
    try:
        addresses = socket.getaddrinfo(
            parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
        )
    except OSError:
        return False
    # Only fetch pages whose every resolved address is public. Loopback, private,
    # link-local and other non-global addresses are refused to prevent SSRF.
    return bool(addresses) and all(ipaddress.ip_address(item[4][0]).is_global for item in addresses)


def _walk_recipe(value: object) -> dict | None:
    if isinstance(value, list):
        for item in value:
            result = _walk_recipe(item)
            if result:
                return result
    if isinstance(value, dict):
        types = value.get("@type", [])
        if isinstance(types, str):
            types = [types]
        if "Recipe" in types:
            return value
        for item in value.values():
            result = _walk_recipe(item)
            if result:
                return result
    return None


def parse_ingredient_text(raw: str) -> Ingredient:
    """One recipe line to an ingredient, with real units only and notes split off."""
    return Ingredient(**parse_line(raw), source_text=raw.strip()[:300])


def _image_url(value: object) -> str | None:
    """The first https picture in a JSON-LD image field: a string, a list or an object."""
    if isinstance(value, list):
        for item in value:
            found = _image_url(item)
            if found:
                return found
        return None
    if isinstance(value, dict):
        return _image_url(value.get("url") or value.get("contentUrl"))
    if isinstance(value, str) and value.startswith("https://") and len(value) <= 1000:
        return value
    return None


def parse_jsonld_recipe(html: str, source_url: str) -> Recipe | None:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    blocks = [
        node.string or node.get_text() for node in soup.select('script[type="application/ld+json"]')
    ]
    return parse_jsonld_blocks(blocks, source_url)


def parse_jsonld_blocks(blocks: list[str], source_url: str | None) -> Recipe | None:
    """The first schema.org Recipe in a list of JSON-LD texts, read as data only."""
    for block in blocks:
        try:
            data = json.loads(block)
        except (json.JSONDecodeError, TypeError):
            continue
        data = data.get("@graph", data) if isinstance(data, dict) else data
        raw = _walk_recipe(data)
        if not raw:
            continue
        ingredients = []
        for line in raw.get("recipeIngredient", []):
            if str(line).strip():
                ingredients.append(parse_ingredient_text(str(line)))
        if not ingredients:
            continue
        instructions = raw.get("recipeInstructions", [])
        steps = []
        for step in instructions:
            if isinstance(step, str):
                steps.append(step)
            elif isinstance(step, dict) and step.get("text"):
                steps.append(str(step["text"]))
            elif isinstance(step, dict):
                steps.extend(
                    str(s["text"]) for s in step.get("itemListElement", []) if s.get("text")
                )
        page_servings = parse_yield(raw.get("recipeYield"))
        if steps:
            return Recipe(
                title=str(raw.get("name", "Recipe")),
                servings=page_servings or 2,
                page_servings=page_servings,
                ingredients=ingredients,
                instructions=steps,
                source_url=source_url,
                image_url=_image_url(raw.get("image")),
            )
    return None


def parse_microdata_recipe(html: str, source_url: str) -> Recipe | None:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    ingredient_nodes = soup.select('[itemprop~="recipeIngredient"]')
    instruction_nodes = soup.select('[itemprop~="recipeInstructions"]')
    if not ingredient_nodes or not instruction_nodes:
        return None
    ingredients = [
        parse_ingredient_text(node.get("content") or node.get_text(" ", strip=True))
        for node in ingredient_nodes
    ]
    instructions = [
        node.get("content") or node.get_text(" ", strip=True) for node in instruction_nodes
    ]
    title_node = soup.select_one('[itemprop~="name"]') or soup.find("h1")
    yield_node = soup.select_one('[itemprop~="recipeYield"]')
    page_servings = (
        parse_yield(yield_node.get("content") or yield_node.get_text()) if yield_node else None
    )
    title = (
        title_node.get("content") or title_node.get_text(" ", strip=True)
        if title_node
        else "Recipe"
    )
    return Recipe(
        title=title,
        servings=page_servings or 2,
        page_servings=page_servings,
        ingredients=ingredients,
        instructions=instructions,
        source_url=source_url,
    )


async def extract_recipe(url: str, provider: RecipeProvider | None = None) -> Recipe:
    if not _public_web_url(url):
        raise ValueError("Recipe URL must use a public HTTP or HTTPS address")
    content = bytearray()
    async with (
        httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client,
        client.stream("GET", url, headers={"User-Agent": "RecipeToBasket/0.1"}) as response,
    ):
        if response.is_redirect:
            raise ValueError("Recipe page redirects are not followed")
        response.raise_for_status()
        async for chunk in response.aiter_bytes():
            content.extend(chunk)
            if len(content) > MAX_PAGE_BYTES:
                raise ValueError("Recipe page is larger than the supported limit")
        encoding = response.encoding or "utf-8"
    html = bytes(content).decode(encoding, errors="replace")
    extracted = parse_jsonld_recipe(html, url)
    if extracted:
        return extracted
    extracted = parse_microdata_recipe(html, url)
    if extracted:
        return extracted
    from bs4 import BeautifulSoup

    text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)[:12000]
    active_provider = provider or recipe_provider()
    recipe = await asyncio.wait_for(
        active_provider.create_recipe(f"Extract this recipe faithfully: {text}", 2), timeout=20
    )
    return recipe.model_copy(update={"source_url": url})


def parse_yield(value: object) -> int | None:
    """How many a recipe serves, from schema.org recipeYield: 4, "4", "Serves 4", "4-6
    servings" (the first number) or a list of those. None when there is no number."""
    if isinstance(value, list):
        for item in value:
            found = parse_yield(item)
            if found:
                return found
        return None
    if value is None:
        return None
    match = re.search(r"\d+", str(value))
    if not match:
        return None
    number = int(match.group())
    return number if 1 <= number <= 100 else None
