import pytest

from recipe_to_basket.agent.workflow import WorkflowState, transition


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


def test_finishing_in_the_retailer_app_waits_on_you_then_ends_confirmed() -> None:
    assert (
        transition(WorkflowState.CART_VERIFIED, WorkflowState.AWAITING_APP_ORDER)
        == WorkflowState.AWAITING_APP_ORDER
    )
    assert (
        transition(WorkflowState.AWAITING_APP_ORDER, WorkflowState.ORDER_CONFIRMED)
        == WorkflowState.ORDER_CONFIRMED
    )
    # Paying here after all goes back to the verified cart.
    assert (
        transition(WorkflowState.AWAITING_APP_ORDER, WorkflowState.CART_VERIFIED)
        == WorkflowState.CART_VERIFIED
    )
    with pytest.raises(ValueError):
        transition(WorkflowState.CART_VERIFIED, WorkflowState.ORDER_CONFIRMED)
