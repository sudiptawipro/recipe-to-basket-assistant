import asyncio

import pytest
from pydantic import BaseModel

from recipe_to_basket.agent.tools import (
    Harness,
    ToolCall,
    ToolDeniedError,
    ToolLimitError,
    ToolRegistry,
    ToolSpec,
    build_registry,
)
from recipe_to_basket.agent.workflow import WorkflowState, transition


def test_transition_requires_explicit_edge() -> None:
    assert (
        transition(WorkflowState.REQUEST_RECEIVED, WorkflowState.RECIPE_READY)
        == WorkflowState.RECIPE_READY
    )
    with pytest.raises(ValueError):
        transition(WorkflowState.REQUEST_RECEIVED, WorkflowState.CART_UPDATED)


def test_retailer_tools_are_not_registered_and_stage_allowlist_is_narrow() -> None:
    registry = build_registry()
    assert registry.allowed_names(WorkflowState.RECIPE_READY) == {
        "scale_recipe",
        "normalise_ingredients",
    }
    with pytest.raises(ToolDeniedError):
        asyncio.run(
            registry.invoke("calculate_missing_ingredients", {}, WorkflowState.RECIPE_READY)
        )


def test_harness_enforces_call_limit() -> None:
    class Args(BaseModel):
        value: int

    class Result(BaseModel):
        value: int

    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            "echo",
            Args,
            Result,
            frozenset({WorkflowState.RECIPE_READY}),
            lambda args: {"value": args.value},
        )
    )
    harness = Harness(registry, max_calls=1)
    assert asyncio.run(harness.call("echo", {"value": 4}, WorkflowState.RECIPE_READY)).value == 4
    with pytest.raises(ToolLimitError):
        asyncio.run(harness.call("echo", {"value": 5}, WorkflowState.RECIPE_READY))


def test_harness_enforces_async_timeout() -> None:
    class Args(BaseModel):
        value: int

    class Result(BaseModel):
        value: int

    async def slow(args: Args) -> dict[str, int]:
        await asyncio.sleep(0.05)
        return {"value": args.value}

    registry = ToolRegistry()
    registry.register(ToolSpec("slow", Args, Result, frozenset({WorkflowState.RECIPE_READY}), slow))
    harness = Harness(registry, timeout_seconds=0.001)
    with pytest.raises(TimeoutError):
        asyncio.run(harness.call("slow", {"value": 1}, WorkflowState.RECIPE_READY))


def test_harness_emits_redacted_outcome_audit() -> None:
    class Args(BaseModel):
        secret_value: str

    class Result(BaseModel):
        ok: bool

    events = []
    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            "check",
            Args,
            Result,
            frozenset({WorkflowState.RECIPE_READY}),
            lambda args: {"ok": True},
        )
    )
    harness = Harness(registry, audit_sink=events.append)
    asyncio.run(
        harness.call("check", {"secret_value": "should-not-be-audited"}, WorkflowState.RECIPE_READY)
    )
    assert events[0].tool_name == "check"
    assert events[0].status == "succeeded"
    assert not hasattr(events[0], "secret_value")


def test_harness_runs_only_a_bounded_validated_plan() -> None:
    registry = build_registry()
    harness = Harness(registry, max_calls=2)
    plan = [
        ToolCall(name="normalise_ingredients", arguments={"ingredients": [{"name": "Water"}]}),
        ToolCall(name="normalise_ingredients", arguments={"ingredients": [{"name": "Salt"}]}),
    ]
    results = asyncio.run(harness.run(plan, WorkflowState.RECIPE_READY))
    assert len(results) == 2
    with pytest.raises(ToolLimitError):
        asyncio.run(harness.run(plan, WorkflowState.RECIPE_READY))
