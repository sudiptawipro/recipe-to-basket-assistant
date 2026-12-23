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
    assert sum(e["kind"] == "agent_step" for e in run) == 8
    fallback = next(e for e in run if e["kind"] == "fallback")
    assert fallback["detail"]["reason"] == "step limit reached"
    assert fallback["detail"]["ingredients"] == []  # already searched, nothing to fill
    tool_calls = [e for e in run if e["kind"] == "tool_start"]
    assert len(tool_calls) <= 12  # inside the search request's budget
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


def _stage_tools(run: list[dict]) -> list[str]:
    return [e["name"] for e in run if e["kind"] == "tool_start"]


def test_the_agent_reads_the_pantry_and_works_out_what_to_buy(client, monkeypatch) -> None:
    planner = ScriptedPlanner(
        [
            call("get_pantry", {}, "Check what is at home first"),
            call("calculate_missing_ingredients", {}, "Work out what to buy"),
            call("retailer_search_products", {"items": [COCONUT]}, "Search only what is missing"),
            pick_first,
        ]
    )
    groups, run = _search(client, monkeypatch, "agent-7", planner)
    offered = next(e for e in run if e["kind"] == "tool_list")["detail"]
    assert offered["offered"] == [
        "calculate_basket_cost",
        "calculate_missing_ingredients",
        "get_pantry",
        "retailer_search_products",
        "scale_recipe",
    ]
    assert {"retailer_add_to_cart", "retailer_checkout"} <= set(offered["writes_kept"])
    assert offered["max_steps"] == 8
    steps = [(e["name"], e["detail"]["thought"]) for e in run if e["kind"] == "agent_step"]
    assert steps[0] == ("get_pantry", "Check what is at home first")
    # The agent chose these; the harness ran each one through its checks.
    assert _stage_tools(run)[-3:] == [
        "get_pantry",
        "calculate_missing_ingredients",
        "retailer_search_products",
    ]
    # The model sends no arguments; the harness fills in the recipe from the session.
    bound = [
        e for e in run if e["kind"] == "tool_start" and e["name"] == "calculate_missing_ingredients"
    ][-1]
    assert bound["detail"]["input"]["ingredients"][0]["name"] == "coconut milk"
    assert "Reads your pantry" in planner.prompts[0]  # each tool comes with a description
    assert "To buy: coconut milk: 400 ml" in planner.prompts[2]
    assert groups[0]["pick_product_id"]


def test_a_tool_the_model_must_not_have_is_refused(client, monkeypatch) -> None:
    planner = ScriptedPlanner(
        [
            call("retailer_add_to_cart", {"items": [], "approval_id": "x"}, "Add the best one"),
            call("retailer_search_products", {"items": [COCONUT]}),
            pick_first,
        ]
    )
    _, run = _search(client, monkeypatch, "agent-8", planner)
    refused = next(e for e in run if e["kind"] == "tool_refused")
    assert refused["name"] == "retailer_add_to_cart" and refused["status"] == "not_offered"
    assert "retailer_add_to_cart" not in _stage_tools(run)
    assert "retailer_add_to_cart was refused" in planner.prompts[1]


def _flaky_search(monkeypatch, failures: int) -> list[int]:
    from recipe_to_basket.integrations.retailers import MockRetailerAdapter

    original = MockRetailerAdapter.search_products
    calls = [0]

    async def flaky(self, ingredient_name):
        calls[0] += 1
        if calls[0] <= failures:
            raise TimeoutError("Tool timed out: retailer_search_products")
        return await original(self, ingredient_name)

    monkeypatch.setattr(MockRetailerAdapter, "search_products", flaky)
    return calls


def test_a_timed_out_search_is_retried_once(client, monkeypatch) -> None:
    calls = _flaky_search(monkeypatch, failures=1)
    planner = ScriptedPlanner([call("retailer_search_products", {"items": [COCONUT]}), pick_first])
    groups, run = _search(client, monkeypatch, "agent-9", planner)
    search = [e for e in run if e["name"] == "retailer_search_products" and "tool" in e["kind"]]
    failed = next(e for e in search if e["kind"] == "tool_end" and e["status"] == "failed")
    assert failed["detail"]["retry"].startswith("Read-only, safe to repeat")
    retried = [e for e in search if e["detail"].get("attempt") == 2]
    assert [e["kind"] for e in retried] == ["tool_start", "tool_end"]
    assert retried[-1]["status"] == "succeeded"
    assert calls[0] == 2
    assert groups[0]["pick_product_id"]  # the model never had to know about the timeout


def test_a_search_that_fails_twice_is_reported_to_the_model(client, monkeypatch) -> None:
    _flaky_search(monkeypatch, failures=2)
    planner = ScriptedPlanner(
        [
            call("retailer_search_products", {"items": [COCONUT]}),
            call("retailer_search_products", {"items": [COCONUT]}, "Try once more"),
            pick_first,
        ]
    )
    groups, _ = _search(client, monkeypatch, "agent-10", planner)
    assert "failed (TimeoutError even after a retry)" in planner.prompts[1]
    assert groups[0]["pick_product_id"]


def test_a_write_that_times_out_is_never_retried() -> None:
    from pydantic import BaseModel

    from recipe_to_basket.agent import events
    from recipe_to_basket.agent.tools import Harness, ToolRegistry, ToolSpec
    from recipe_to_basket.agent.workflow import WorkflowState

    class Empty(BaseModel):
        pass

    tries = [0]

    async def slow_write(_args):
        tries[0] += 1
        raise TimeoutError("no reply")

    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            "retailer_checkout",
            Empty,
            Empty,
            frozenset({WorkflowState.ORDER_SUBMITTED}),
            slow_write,
            writes=True,
        )
    )
    recorder = events.Recorder("write-test", "Order")
    token = events.start(recorder)
    try:
        with pytest.raises(TimeoutError):
            asyncio.run(
                Harness(registry, retry_delay=0).call(
                    "retailer_checkout", {}, WorkflowState.ORDER_SUBMITTED
                )
            )
    finally:
        events.stop(token)
    assert tries[0] == 1
    failed = [e for e in recorder.events if e.kind == "tool_end"]
    assert failed[0].detail["retry"].startswith("Not retried")


def test_the_tool_list_marks_what_the_agent_may_pick(client) -> None:
    sid = "agent-11"
    _ready_to_search(client, sid)
    tools = {
        tool["name"]: tool
        for tool in client.get("/api/v1/internals/tools", params={"session_id": sid}).json()
    }
    for name in ("get_pantry", "calculate_missing_ingredients", "scale_recipe"):
        assert tools[name]["agent_may_pick"] and not tools[name]["writes"]
    assert tools["retailer_search_products"]["agent_may_pick"]
    assert not tools["retailer_add_to_cart"]["agent_may_pick"]
    assert not tools["retailer_checkout"]["agent_may_pick"]


def _product_id(prompt: str) -> str:
    return re.search(r"coconut milk: (\S+) \|", prompt).group(1)


def test_the_agent_checks_packs_and_cost_with_a_tool(client, monkeypatch) -> None:
    def cost(product_id: str | None = None) -> Callable[[str], str]:
        return lambda prompt: call(
            "calculate_basket_cost",
            {
                "picks": [
                    {
                        "ingredient_name": "coconut milk",
                        "retailer_product_id": product_id or _product_id(prompt),
                    }
                ]
            },
            "Work out the packs",
        )

    planner = ScriptedPlanner(
        [
            call("retailer_search_products", {"items": [COCONUT]}, "Search the shop"),
            cost("made-up-id"),
            cost(),
            pick_first,
        ]
    )
    groups, run = _search(client, monkeypatch, "agent-cost", planner)
    # An invented product is refused, and the model is told what to use instead.
    assert "calculate_basket_cost was refused: 'made-up-id' is not a product" in planner.prompts[2]
    chosen = next(
        c
        for c in groups[0]["candidates"]
        if c["retailer_product_id"] == _product_id(planner.prompts[1])
    )
    total = Decimal(chosen["unit_price"]) * chosen["recommended_quantity"]
    assert f"Total: Rs {total}" in planner.prompts[3]
    assert _stage_tools(run)[-1] == "calculate_basket_cost"


def test_each_query_carries_the_reasons_calls_and_clear_errors(client, monkeypatch) -> None:
    planner = ScriptedPlanner(
        [
            call("retailer_search_products", {"items": [{"ingredient_name": "x"}]}, "First try"),
            call("retailer_search_products", {"items": [COCONUT]}, "Second try"),
            pick_first,
        ]
    )
    _search(client, monkeypatch, "agent-memory", planner)
    assert "items.0.missing_quantity: Field required" in planner.prompts[1]
    last = planner.prompts[2]
    assert last.index("Your reason: First try") < last.index("Your reason: Second try")
    assert '"ingredient_name": "x"' in last  # the refused call is remembered too


def test_the_full_conversation_is_saved_without_private_details(
    client, monkeypatch, tmp_path
) -> None:
    from recipe_to_basket.config import settings

    monkeypatch.setattr(settings, "llm_log_dir", str(tmp_path))
    planner = ScriptedPlanner(
        [
            call(
                "retailer_search_products",
                {"items": [COCONUT]},
                "Ask me@example.com or +91 98765 43210",
            ),
            pick_first,
        ]
    )
    _search(client, monkeypatch, "agent-log", planner)
    (path,) = tmp_path.iterdir()
    text = path.read_text()
    assert "in order: `retailer_search_products`, `finish`" in text
    assert "### Query 1" in text and "### Query 2" in text
    assert "Goal: Suggest one product" in text  # the query is whole, not shortened
    assert "Final answer accepted" in text
    assert "me@example.com" not in text and "98765" not in text


def test_basket_cost_says_when_a_pack_count_is_a_guess() -> None:
    from recipe_to_basket.domain.products import BasketLine, ProductCandidate, basket_cost

    def line(pack_unit: str, need: int, unit: str) -> BasketLine:
        product = ProductCandidate(
            retailer="zepto",
            retailer_product_id="p1",
            ingredient_name="stock",
            display_name="Stock",
            pack_quantity=200,
            pack_unit=pack_unit,
            available=True,
            confidence=1,
            reason="",
            unit_price="82.50",
        )
        return BasketLine(
            ingredient_name="stock", missing_quantity=need, unit=unit, product=product
        )

    cost = basket_cost([line("ml", 500, "ml"), line("g", 2, "piece")])
    assert [(item.packs, item.note is None) for item in cost.lines] == [(3, True), (1, False)]
    assert cost.total == Decimal("330.00")


@pytest.fixture
def waits(monkeypatch) -> list[float]:
    """Records the waits between tries, without waiting."""
    from recipe_to_basket.agent import tools

    monkeypatch.setattr(tools, "MODEL_RETRY_WAITS", (0.003, 0.008))
    slept: list[float] = []
    real_sleep = asyncio.sleep

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(tools.asyncio, "sleep", sleep)
    return slept


def test_a_server_error_from_the_model_is_tried_again(client, monkeypatch, tmp_path, waits) -> None:
    from recipe_to_basket.agent.tools import ModelUnavailableError
    from recipe_to_basket.config import settings

    monkeypatch.setattr(settings, "llm_log_dir", str(tmp_path))
    planner = ScriptedPlanner(
        [
            ModelUnavailableError("overloaded"),
            call("retailer_search_products", {"items": [COCONUT]}),
            pick_first,
        ]
    )
    groups, run = _search(client, monkeypatch, "agent-retry", planner)
    assert planner.prompts[0] == planner.prompts[1]  # the same question, not a used-up step
    assert "Step 2 of" in planner.prompts[2]
    assert [e["status"] for e in run if e["kind"] == "model_call"] == ["failed", "valid", "valid"]
    assert not any(e["kind"] == "fallback" for e in run)
    assert groups[0]["pick_product_id"]
    (log,) = tmp_path.iterdir()
    assert "### Query 1, second try" in log.read_text()


def test_a_busy_model_gets_a_longer_wait_and_a_third_try(client, monkeypatch, waits) -> None:
    from recipe_to_basket.agent.tools import ModelUnavailableError

    busy = ModelUnavailableError("busy")
    planner = ScriptedPlanner(
        [busy, busy, call("retailer_search_products", {"items": [COCONUT]}), pick_first]
    )
    groups, run = _search(client, monkeypatch, "agent-busy", planner)
    assert waits == [0.003, 0.008]
    assert not any(e["kind"] == "fallback" for e in run)
    assert groups[0]["pick_product_id"]


def test_a_second_timeout_gets_no_third_try(client, monkeypatch, waits) -> None:
    planner = ScriptedPlanner([TimeoutError(), TimeoutError()])
    groups, run = _search(client, monkeypatch, "agent-slow", planner)
    assert len(planner.prompts) == 2
    assert next(e for e in run if e["kind"] == "fallback")
    assert groups[0]["candidates"]


def test_a_third_server_error_falls_back(client, monkeypatch, waits) -> None:
    from recipe_to_basket.agent.tools import ModelUnavailableError

    planner = ScriptedPlanner([ModelUnavailableError("down")] * 3)
    groups, run = _search(client, monkeypatch, "agent-down", planner)
    assert len(planner.prompts) == 3  # never a fourth try
    assert next(e for e in run if e["kind"] == "fallback")
    assert groups[0]["candidates"]


def test_only_geminis_own_failures_count_as_unavailable(monkeypatch) -> None:
    from google.genai import errors

    from recipe_to_basket.agent.tools import ModelUnavailableError
    from recipe_to_basket.integrations.llm import GeminiPlanner

    planner = GeminiPlanner("test-key", "test-model")

    def fail_with(error: Exception) -> None:
        def generate_content(**_):
            raise error

        monkeypatch.setattr(planner._client.models, "generate_content", generate_content)

    fail_with(errors.ServerError(503, {"error": {"message": "overloaded"}}))
    with pytest.raises(ModelUnavailableError):
        asyncio.run(planner.step("hello"))
    fail_with(errors.ClientError(400, {"error": {"message": "bad key"}}))
    with pytest.raises(errors.ClientError):
        asyncio.run(planner.step("hello"))
