import pytest


@pytest.fixture(autouse=True)
def fixed_pipeline_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never call a real model: the agent loop is off unless a test installs a planner.

    Without this, a developer's GEMINI_API_KEY in .env would send test searches to Gemini.
    """
    import recipe_to_basket.main as api

    monkeypatch.setattr(api, "agent_planner", lambda: None)
