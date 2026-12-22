from enum import StrEnum


class WorkflowState(StrEnum):
    REQUEST_RECEIVED = "REQUEST_RECEIVED"
    RECIPE_READY = "RECIPE_READY"
    INGREDIENTS_AWAITING_CONFIRMATION = "INGREDIENTS_AWAITING_CONFIRMATION"
    INGREDIENTS_CONFIRMED = "INGREDIENTS_CONFIRMED"
    PANTRY_CHECKED = "PANTRY_CHECKED"
    RETAILER_SELECTED = "RETAILER_SELECTED"
    PRODUCTS_AWAITING_CONFIRMATION = "PRODUCTS_AWAITING_CONFIRMATION"
    PRODUCTS_CONFIRMED = "PRODUCTS_CONFIRMED"
    CART_UPDATED = "CART_UPDATED"
    CART_VERIFIED = "CART_VERIFIED"
    AWAITING_ORDER_APPROVAL = "AWAITING_ORDER_APPROVAL"
    # You chose to finish in the Swiggy app: the cart is there, this app sends no checkout.
    AWAITING_APP_ORDER = "AWAITING_APP_ORDER"
    ORDER_SUBMITTED = "ORDER_SUBMITTED"
    ORDER_CONFIRMED = "ORDER_CONFIRMED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TRANSITIONS = {
    WorkflowState.REQUEST_RECEIVED: {
        WorkflowState.RECIPE_READY,
        WorkflowState.FAILED,
        WorkflowState.CANCELLED,
    },
    WorkflowState.RECIPE_READY: {
        WorkflowState.INGREDIENTS_AWAITING_CONFIRMATION,
        WorkflowState.FAILED,
        WorkflowState.CANCELLED,
    },
    WorkflowState.INGREDIENTS_AWAITING_CONFIRMATION: {
        WorkflowState.INGREDIENTS_CONFIRMED,
        WorkflowState.FAILED,
        WorkflowState.CANCELLED,
    },
    WorkflowState.INGREDIENTS_CONFIRMED: {
        WorkflowState.PANTRY_CHECKED,
        WorkflowState.FAILED,
        WorkflowState.CANCELLED,
    },
    WorkflowState.PANTRY_CHECKED: {
        WorkflowState.RETAILER_SELECTED,
        WorkflowState.FAILED,
        WorkflowState.CANCELLED,
    },
    WorkflowState.RETAILER_SELECTED: {
        WorkflowState.PRODUCTS_AWAITING_CONFIRMATION,
        WorkflowState.FAILED,
        WorkflowState.CANCELLED,
    },
    WorkflowState.PRODUCTS_AWAITING_CONFIRMATION: {
        WorkflowState.PRODUCTS_CONFIRMED,
        WorkflowState.FAILED,
        WorkflowState.CANCELLED,
    },
    WorkflowState.PRODUCTS_CONFIRMED: {
        WorkflowState.CART_UPDATED,
        WorkflowState.FAILED,
        WorkflowState.CANCELLED,
    },
    WorkflowState.CART_UPDATED: {WorkflowState.CART_VERIFIED, WorkflowState.FAILED},
    WorkflowState.CART_VERIFIED: {
        WorkflowState.AWAITING_ORDER_APPROVAL,
        # Finish in the Swiggy app instead of paying here.
        WorkflowState.AWAITING_APP_ORDER,
        WorkflowState.FAILED,
        WorkflowState.CANCELLED,
    },
    WorkflowState.AWAITING_ORDER_APPROVAL: {
        WorkflowState.ORDER_SUBMITTED,
        WorkflowState.CANCELLED,
        WorkflowState.FAILED,
    },
    WorkflowState.AWAITING_APP_ORDER: {
        # A read-only lookup found the order you placed in the Swiggy app. This app sent no
        # checkout, so there is no order approval or submission to pass through.
        WorkflowState.ORDER_CONFIRMED,
        # You changed your mind and pay here after all (only once no app order is found).
        WorkflowState.CART_VERIFIED,
        WorkflowState.CANCELLED,
        WorkflowState.FAILED,
    },
    WorkflowState.ORDER_SUBMITTED: {WorkflowState.ORDER_CONFIRMED, WorkflowState.FAILED},
    WorkflowState.ORDER_CONFIRMED: set(),
    WorkflowState.FAILED: set(),
    WorkflowState.CANCELLED: set(),
}


def transition(current: WorkflowState, target: WorkflowState) -> WorkflowState:
    if target not in TRANSITIONS[current]:
        raise ValueError(f"Invalid workflow transition: {current} -> {target}")
    return target


# Going back is a separate, narrow move, so transition() stays forward-only. You may reopen
# the recipe, the pantry check or the product picks until the order is sent. Every later
# decision, approvals included, is cleared by the caller and has to be made again.
REWIND_TARGETS = (
    WorkflowState.INGREDIENTS_AWAITING_CONFIRMATION,
    WorkflowState.INGREDIENTS_CONFIRMED,
    WorkflowState.PRODUCTS_AWAITING_CONFIRMATION,
)
_FORWARD = [
    WorkflowState.REQUEST_RECEIVED,
    WorkflowState.RECIPE_READY,
    WorkflowState.INGREDIENTS_AWAITING_CONFIRMATION,
    WorkflowState.INGREDIENTS_CONFIRMED,
    WorkflowState.PANTRY_CHECKED,
    WorkflowState.RETAILER_SELECTED,
    WorkflowState.PRODUCTS_AWAITING_CONFIRMATION,
    WorkflowState.PRODUCTS_CONFIRMED,
    WorkflowState.CART_UPDATED,
    WorkflowState.CART_VERIFIED,
    WorkflowState.AWAITING_APP_ORDER,
    WorkflowState.AWAITING_ORDER_APPROVAL,
]


def rewind(current: WorkflowState, target: WorkflowState) -> WorkflowState:
    """Move back to an earlier decision point. Never after the order is sent."""
    if target not in REWIND_TARGETS:
        raise ValueError(f"Cannot go back to {target}")
    if current not in _FORWARD or _FORWARD.index(target) >= _FORWARD.index(current):
        raise ValueError(f"Invalid workflow rewind: {current} -> {target}")
    return target
