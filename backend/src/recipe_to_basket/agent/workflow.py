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
        WorkflowState.FAILED,
        WorkflowState.CANCELLED,
    },
    WorkflowState.AWAITING_ORDER_APPROVAL: {
        WorkflowState.ORDER_SUBMITTED,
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
