"""The bounded agent loop for product discovery, with a scripted planner in place of Gemini."""

import asyncio
import json
import re
from collections.abc import Callable, Generator
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from recipe_to_basket.agent.tools import PlannerReply
from recipe_to_basket.domain.recipes import Ingredient, Recipe
from recipe_to_basket.main import app
from recipe_to_basket.persistence import models  # noqa: F401
from recipe_to_basket.persistence.database import Base, get_db


class ScriptedPlanner:
    """Replies with each scripted step in turn; a step may read the prompt it was given."""

    model = "scripted-planner"

    def __init__(self, steps: list[str | Callable[[str], str] | Exception]) -> None:
        self.steps = list(steps)
        self.prompts: list[str] = []

    async def step(self, prompt: str) -> PlannerReply:
        self.prompts.append(prompt)
        step = self.steps.pop(0) if self.steps else self._search()
        if isinstance(step, Exception):
            raise step
        text = step(prompt) if callable(step) else step
        return PlannerReply(text=text, input_units=100, output_units=20)

    @staticmethod
    def _search() -> str:
        return call("retailer_search_products", {"items": [COCONUT]}, "Looking again")


COCONUT = {"ingredient_name": "coconut milk", "missing_quantity": "400", "unit": "ml"}


def call(tool: str, arguments: dict, thought: str = "Next step") -> str:
    return json.dumps({"thought": thought, "tool": tool, "arguments_json": json.dumps(arguments)})


def pick_first(prompt: str) -> str:
    product_id = re.search(r"coconut milk: (\S+) \|", prompt).group(1)
    return call(
        "finish",
        {
            "picks": [
                {
                    "ingredient_name": "coconut milk",
                    "retailer_product_id": product_id,
                    "packs": 2,
                    "reason": "In stock, two packs cover 400 ml",
                }
            ]
        },
        "Done",
    )


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def _ready_to_search(client: TestClient, sid: str) -> None:
    from recipe_to_basket.persistence.models import ShoppingSessionRow

    recipe = Recipe(
        title="Curry",
        servings=2,
        ingredients=[Ingredient(name="coconut milk", quantity=Decimal(400), unit="ml")],
        instructions=["Cook"],
    )
    with next(app.dependency_overrides[get_db]()) as db:
        db.add(
            ShoppingSessionRow(
                id=sid, state="INGREDIENTS_CONFIRMED", recipe=recipe.model_dump(mode="json")
            )
        )
        db.commit()
    client.post(f"/api/v1/sessions/{sid}/pantry/check")
    client.post(f"/api/v1/sessions/{sid}/retailer", json={"retailer": "zepto"})


def _search(client, monkeypatch, sid, planner, body=None):
    import recipe_to_basket.main as api

    monkeypatch.setattr(api, "agent_planner", lambda: planner)
    _ready_to_search(client, sid)
    response = client.post(f"/api/v1/sessions/{sid}/products/search", json=body or {})
    assert response.status_code == 200, response.text
    replay = client.get("/api/v1/internals/events", params={"session_id": sid}).json()
    run = [e for e in replay if e["run_id"] == replay[-1]["run_id"]]
    return response.json(), run


def test_the_agent_searches_then_picks(client, monkeypatch) -> None:
    from recipe_to_basket.persistence.models import AgentRunRow

    planner = ScriptedPlanner(
        [call("retailer_search_products", {"items": [COCONUT]}, "Search the shop"), pick_first]
    )
    groups, run = _search(client, monkeypatch, "agent-1", planner)
    group = groups[0]
    assert group["pick_product_id"] in {c["retailer_product_id"] for c in group["candidates"]}
    assert group["pick_quantity"] == 2 and group["pick_reason"].startswith("In stock")
    kinds = [e["kind"] for e in run]
    assert kinds.count("model_call") == 2 and kinds.count("agent_step") == 2
    assert "fallback" not in kinds
    steps = [e["name"] for e in run if e["kind"] == "agent_step"]
    assert steps == ["retailer_search_products", "finish"]
    assert "Search the shop" in json.dumps(run)  # the model's stated reason is visible
    # The model is offered only read-only tools the state allows.
    assert "retailer_search_products" in planner.prompts[0]
    assert "retailer_add_to_cart" not in planner.prompts[0]
    assert "retailer_checkout" not in planner.prompts[0]
    with next(app.dependency_overrides[get_db]()) as db:
        agent_run = db.query(AgentRunRow).filter_by(label="Find products").one()
        assert (agent_run.mode, agent_run.model, agent_run.model_calls) == (
            "agent",
            "scripted-planner",
            2,
        )


def test_a_write_tool_request_is_refused_and_never_runs(client, monkeypatch) -> None:
    planner = ScriptedPlanner(
        [
            call("retailer_checkout", {"cart": {}}, "Just buy it"),
            call("retailer_search_products", {"items": [COCONUT]}),
            pick_first,
        ]
    )
    groups, run = _search(client, monkeypatch, "agent-2", planner)
    refused = [e for e in run if e["kind"] == "tool_refused"]
    assert refused[0]["name"] == "retailer_checkout" and refused[0]["status"] == "not_offered"
    assert not any(e["kind"] == "tool_start" and e["name"] == "retailer_checkout" for e in run)
    assert groups[0]["pick_product_id"]
    assert "retailer_checkout was refused" in planner.prompts[1]  # the model is told why


def test_bad_replies_and_bad_picks_are_caught(client, monkeypatch) -> None:
    planner = ScriptedPlanner(
        [
            "not json at all",
            call("retailer_search_products", {"items": [{"ingredient_name": "x"}]}),
            call("retailer_search_products", {"items": [COCONUT]}),
            call(
                "finish",
                {
                    "picks": [
                        {
                            "ingredient_name": "coconut milk",
                            "retailer_product_id": "made-up-id",
                            "packs": 1,
                            "reason": "Looks right",
                        }
                    ]
                },
            ),
        ]
    )
    groups, run = _search(client, monkeypatch, "agent-3", planner)
    statuses = [
        (e["kind"], e["status"]) for e in run if e["kind"] in {"model_call", "tool_refused"}
    ]
    assert ("model_call", "invalid") in statuses
    assert ("tool_refused", "invalid") in statuses
    assert ("tool_refused", "invalid_pick") in statuses
    assert groups[0]["pick_product_id"] is None  # an invented product is never suggested
    assert groups[0]["candidates"]  # the person still gets the search results


def test_a_failing_model_falls_back_to_the_fixed_pipeline(client, monkeypatch) -> None:
    groups, run = _search(client, monkeypatch, "agent-4", ScriptedPlanner([RuntimeError("down")]))
    fallback = next(e for e in run if e["kind"] == "fallback")
    assert "model failed" in fallback["detail"]["reason"]
    assert fallback["detail"]["ingredients"] == ["coconut milk"]
    assert groups[0]["candidates"] and groups[0]["pick_product_id"] is None


def test_the_step_limit_ends_the_loop(client, monkeypatch) -> None:
    groups, run = _search(client, monkeypatch, "agent-5", ScriptedPlanner([]))
    assert sum(e["kind"] == "agent_step" for e in run) == 4
    fallback = next(e for e in run if e["kind"] == "fallback")
    assert fallback["detail"]["reason"] == "step limit reached"
    assert fallback["detail"]["ingredients"] == []  # already searched, nothing to fill
    tool_calls = [e for e in run if e["kind"] == "tool_start"]
    assert len(tool_calls) <= 8  # inside the per-request budget
    assert groups[0]["candidates"]


def test_fixed_mode_skips_the_model(client, monkeypatch) -> None:
    planner = ScriptedPlanner([])
    groups, run = _search(client, monkeypatch, "agent-6", planner, {"mode": "fixed"})
    assert planner.prompts == []
    assert not any(e["kind"] in {"model_call", "agent_step"} for e in run)
    assert groups[0]["candidates"]


def test_a_query_is_searched_but_filed_under_the_ingredient() -> None:
    from recipe_to_basket.agent.tools import build_registry
    from recipe_to_basket.agent.workflow import WorkflowState
    from recipe_to_basket.domain.products import Retailer
    from recipe_to_basket.integrations.retailers import retailer_adapter

    registry = build_registry(retailer_adapter(Retailer.ZEPTO))
    out = asyncio.run(
        registry.invoke(
            "retailer_search_products",
            {"items": [{**COCONUT, "ingredient_name": "nariyal doodh", "query": "coconut milk"}]},
            WorkflowState.RETAILER_SELECTED,
            5,
        )
    )
    group = out.results[0]
    assert group.ingredient_name == "nariyal doodh" and group.candidates
    assert {c.ingredient_name for c in group.candidates} == {"nariyal doodh"}
    assert registry.model_names(WorkflowState.PRODUCTS_CONFIRMED) == []  # no write is ever offered
