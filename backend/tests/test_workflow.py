import pytest

from recipe_to_basket.agent.workflow import WorkflowState


def test_rewind_goes_back_only_to_decision_points_and_never_after_the_order() -> None:
    from recipe_to_basket.agent.workflow import rewind

    assert (
        rewind(WorkflowState.CART_VERIFIED, WorkflowState.PRODUCTS_AWAITING_CONFIRMATION)
        == WorkflowState.PRODUCTS_AWAITING_CONFIRMATION
    )
    assert (
        rewind(WorkflowState.PANTRY_CHECKED, WorkflowState.INGREDIENTS_AWAITING_CONFIRMATION)
        == WorkflowState.INGREDIENTS_AWAITING_CONFIRMATION
    )
    for current, target in [
        (WorkflowState.ORDER_SUBMITTED, WorkflowState.PRODUCTS_AWAITING_CONFIRMATION),
        (WorkflowState.ORDER_CONFIRMED, WorkflowState.INGREDIENTS_CONFIRMED),
        (
            WorkflowState.PRODUCTS_AWAITING_CONFIRMATION,
            WorkflowState.PRODUCTS_AWAITING_CONFIRMATION,
        ),
        (WorkflowState.CART_VERIFIED, WorkflowState.CART_UPDATED),
        (WorkflowState.FAILED, WorkflowState.INGREDIENTS_CONFIRMED),
    ]:
        with pytest.raises(ValueError):
            rewind(current, target)
