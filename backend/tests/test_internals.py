"""The live internals view: typed events, runs, approvals, refusals, stream and replay."""

import asyncio
import json
from collections.abc import Generator
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from recipe_to_basket.domain.recipes import Ingredient, Recipe
from recipe_to_basket.main import app
from recipe_to_basket.persistence import models  # noqa: F401
from recipe_to_basket.persistence.database import Base, get_db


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


def _mock_order(client: TestClient, sid: str) -> None:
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
                id=sid,
                state="INGREDIENTS_AWAITING_CONFIRMATION",
                recipe=recipe.model_dump(mode="json"),
            )
        )
        db.commit()
    assert (
        client.post(
            f"/api/v1/sessions/{sid}/recipe/confirm",
            json={"recipe": recipe.model_dump(mode="json")},
        ).status_code
        == 200
    )
    client.post(f"/api/v1/sessions/{sid}/pantry/check")
    client.post(f"/api/v1/sessions/{sid}/retailer", json={"retailer": "zepto"})
    candidates = client.post(f"/api/v1/sessions/{sid}/products/search").json()[0]["candidates"]
    selections = [{"retailer_product_id": candidates[0]["retailer_product_id"], "quantity": 1}]
    client.post(f"/api/v1/sessions/{sid}/cart/preview", json={"selections": selections})
    client.post(
        f"/api/v1/sessions/{sid}/cart/approve", json={"selections": selections, "approved": True}
    )
    verified = client.get(f"/api/v1/sessions/{sid}/cart").json()
    order = client.post(
        f"/api/v1/sessions/{sid}/order/approve",
        json={
            "cart_version": verified["cart_version"],
            "payable_amount": verified["payable_amount"],
            "delivery_address": "12 Test Road, Bengaluru 560076, phone 9876543210",
            "payment_method": "cash_on_delivery_mock",
            "approved": True,
        },
    )
    assert order.status_code == 200, order.text


def test_a_mock_order_leaves_a_replayable_trail(client: TestClient) -> None:
    from recipe_to_basket.persistence.models import (
        AgentRunRow,
        ApprovalEventRow,
        ToolInvocationRow,
    )

    _mock_order(client, "trail-1")
    replay = client.get("/api/v1/internals/events", params={"session_id": "trail-1"}).json()
    kinds = {event["kind"] for event in replay}
    assert {"run_start", "run_end", "state_change", "tool_start", "tool_end", "approval"} <= kinds
    approvals = [event["name"] for event in replay if event["kind"] == "approval"]
    assert approvals == ["ingredients_confirmed", "cart_update_approved", "order_approved"]
    labels = [event["name"] for event in replay if event["kind"] == "run_start"]
    assert labels == [
        "Confirm ingredients",
        "Check pantry",
        "Choose retailer",
        "Find products",
        "Preview cart",
        "Update cart",
        "Verify cart",
        "Place order",
    ]
    states = [event["state"] for event in replay if event["kind"] == "state_change"]
    assert states[0] == "INGREDIENTS_CONFIRMED" and states[-1] == "ORDER_CONFIRMED"

    order = next(e for e in replay if e["kind"] == "approval" and e["name"] == "order_approved")
    text = json.dumps(order)
    assert "Test Road" not in text and "9876543210" not in text  # masked
    assert order["detail"]["delivery_address"] == "[masked]"

    with next(app.dependency_overrides[get_db]()) as db:
        runs = db.query(AgentRunRow).filter_by(session_id="trail-1").all()
        assert len(runs) == 8 and all(run.status == "succeeded" for run in runs)
        assert db.query(ApprovalEventRow).filter_by(session_id="trail-1").count() == 3
        tool_runs = {
            row.run_id for row in db.query(ToolInvocationRow).filter_by(session_id="trail-1")
        }
        assert tool_runs and tool_runs <= {run.id for run in runs}  # every tool row links to a run


def test_a_refused_call_names_the_rule(client: TestClient) -> None:
    from recipe_to_basket.agent import events
    from recipe_to_basket.agent.tools import Harness, ToolDeniedError, build_registry
    from recipe_to_basket.agent.workflow import WorkflowState
    from recipe_to_basket.domain.products import Retailer
    from recipe_to_basket.integrations.retailers import retailer_adapter

    recorder = events.Recorder("Test", "refused-1")
    token = events.start(recorder)
    try:
        harness = Harness(build_registry(retailer_adapter(Retailer.ZEPTO)))
        with pytest.raises(ToolDeniedError):
            asyncio.run(harness.call("retailer_checkout", {}, WorkflowState.CART_VERIFIED))
    finally:
        events.stop(token)
    refused = recorder.events[-1]
    assert refused.kind == "tool_refused" and refused.status == "denied"
    assert refused.detail["rule"] == "Not allowed in CART_VERIFIED"
    assert "retailer_get_payment_options" in refused.detail["allowed"]


def test_the_stream_sends_the_backlog_then_ready(client: TestClient) -> None:
    _mock_order(client, "stream-1")
    with client.stream(
        "GET", "/api/v1/internals/stream", params={"session_id": "stream-1", "follow": "false"}
    ) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        body = "".join(response.iter_text())
    blocks = [block for block in body.split("\n\n") if block.strip()]
    assert blocks[-1].startswith("event: ready")
    first = json.loads(blocks[0].split("data: ", 1)[1])
    assert first["kind"] == "run_start" and first["session_id"] == "stream-1"


def test_live_viewers_get_each_event_as_it_happens() -> None:
    from recipe_to_basket.agent import events

    queue = events.hub.subscribe("live-1")
    try:
        recorder = events.Recorder("Live", "live-1")
        recorder.emit("tool_start", "harness", "calculate_missing_ingredients")
        assert queue.get_nowait().name == "calculate_missing_ingredients"
    finally:
        events.hub.unsubscribe("live-1", queue)


def test_tool_view_and_session_list(client: TestClient) -> None:
    _mock_order(client, "view-1")
    tools = {
        tool["name"]: tool
        for tool in client.get("/api/v1/internals/tools", params={"session_id": "view-1"}).json()
    }
    assert tools["retailer_checkout"]["writes"] and not tools["retailer_checkout"]["allowed_now"]
    assert tools["retailer_get_order_status"]["allowed_now"] is False  # session is ORDER_CONFIRMED
    sessions = client.get("/api/v1/internals/sessions").json()
    assert sessions[0]["session_id"] == "view-1" and sessions[0]["runs"] == 8


def test_masking_keeps_counts_and_hides_secrets() -> None:
    from recipe_to_basket.agent.events import MASK, mask

    masked = mask(
        {
            "access_token": "abc",
            "selectedAddressId": "a-1",
            "input_units": 120,
            "note": "Call 9876543210",
            "items": list(range(10)),
        }
    )
    assert masked["access_token"] == MASK and masked["selectedAddressId"] == MASK
    assert masked["input_units"] == 120 and masked["note"] == f"Call {MASK}"
    assert masked["items"][-1] == "... 2 more"
