"""
Business rules for simulated order lifecycle management.

This module validates transitions without modifying
database records. Persistence and administrator
authorization are handled by the management layer.
"""

from decimal import Decimal

from .models import Order


class OrderLifecycleError(ValueError):
    """An invalid or unavailable order transition."""


CONFIRM_ORDER = "confirm_order"
SCHEDULE_DELIVERY = "schedule_delivery"
START_DELIVERY = "start_delivery"
COMPLETE_DELIVERY = "complete_delivery"
RECORD_CASH_PAYMENT = "record_cash_payment"
CANCEL_ORDER = "cancel_order"


ACTION_LABELS = {
    CONFIRM_ORDER: "Confirm order",
    SCHEDULE_DELIVERY: "Schedule delivery",
    START_DELIVERY: "Start delivery",
    COMPLETE_DELIVERY: "Complete delivery",
    RECORD_CASH_PAYMENT: "Record simulated cash payment",
    CANCEL_ORDER: "Cancel order",
}


def _has_consistent_state(order):
    """Reject unsupported or inconsistent order records."""

    if order.checkout_reference is None:
        return False

    if order.status not in Order.OrderStatus.values:
        return False

    if order.delivery_method not in (
        Order.DeliveryMethod.IN_PERSON,
        Order.DeliveryMethod.ONLINE,
        Order.DeliveryMethod.HYBRID,
        Order.DeliveryMethod.MIXED,
    ):
        return False

    if order.delivery_status not in (
        Order.DeliveryStatus.PENDING,
        Order.DeliveryStatus.SCHEDULED,
        Order.DeliveryStatus.IN_PROGRESS,
        Order.DeliveryStatus.COMPLETED,
        Order.DeliveryStatus.CANCELLED,
    ):
        return False

    total = order.total_amount

    if (
        not isinstance(total, Decimal)
        or not total.is_finite()
        or total < 0
    ):
        return False

    if total == 0:

        if (
            order.payment_method
            != Order.PaymentMethod.NOT_REQUIRED
            or order.payment_status
            != Order.PaymentStatus.NOT_REQUIRED
        ):
            return False

    elif order.payment_method == Order.PaymentMethod.CARD:

        if order.payment_status != Order.PaymentStatus.PAID:
            return False

    elif order.payment_method == Order.PaymentMethod.CASH:

        if order.payment_status not in (
            Order.PaymentStatus.PENDING,
            Order.PaymentStatus.PAID,
        ):
            return False

    else:
        return False

    if order.status == Order.OrderStatus.CANCELLED:

        return (
            order.delivery_status
            == Order.DeliveryStatus.CANCELLED
        )

    if order.delivery_status == Order.DeliveryStatus.CANCELLED:
        return False

    if (
        order.status == Order.OrderStatus.PLACED
        and order.delivery_status
        != Order.DeliveryStatus.PENDING
    ):
        return False

    if (
        order.delivery_status
        == Order.DeliveryStatus.COMPLETED
        and not _payment_is_settled(order)
    ):
        return False

    return True


def _payment_is_settled(order):

    return order.payment_status in (
        Order.PaymentStatus.PAID,
        Order.PaymentStatus.NOT_REQUIRED,
    )


def get_available_order_actions(order):
    """
    Return permitted actions for the current persisted state.

    Historical, inconsistent and terminal orders
    have no available lifecycle actions.
    """

    if not _has_consistent_state(order):
        return ()

    if (
        order.status == Order.OrderStatus.CANCELLED
        or order.delivery_status
        == Order.DeliveryStatus.COMPLETED
    ):
        return ()

    actions = []

    if order.status == Order.OrderStatus.PLACED:

        actions.append(CONFIRM_ORDER)

    elif order.status == Order.OrderStatus.CONFIRMED:

        if (
            order.delivery_status
            == Order.DeliveryStatus.PENDING
        ):
            actions.append(SCHEDULE_DELIVERY)

        elif (
            order.delivery_status
            == Order.DeliveryStatus.SCHEDULED
        ):
            actions.append(START_DELIVERY)

        elif (
            order.delivery_status
            == Order.DeliveryStatus.IN_PROGRESS
            and _payment_is_settled(order)
        ):
            actions.append(COMPLETE_DELIVERY)

    if (
        order.payment_method == Order.PaymentMethod.CASH
        and order.payment_status
        == Order.PaymentStatus.PENDING
    ):
        actions.append(RECORD_CASH_PAYMENT)

    actions.append(CANCEL_ORDER)

    return tuple(actions)


def plan_order_transition(order, action):
    """
    Validate an action and return only permitted field changes.

    Does not mutate the supplied order or save to the database.
    """

    if (
        not isinstance(action, str)
        or action not in get_available_order_actions(order)
    ):
        raise OrderLifecycleError(
            "This action is not permitted for the current order."
        )

    if action == CONFIRM_ORDER:

        return {
            "status": Order.OrderStatus.CONFIRMED,
        }

    if action == SCHEDULE_DELIVERY:

        return {
            "delivery_status": Order.DeliveryStatus.SCHEDULED,
        }

    if action == START_DELIVERY:

        return {
            "delivery_status": Order.DeliveryStatus.IN_PROGRESS,
        }

    if action == COMPLETE_DELIVERY:

        return {
            "delivery_status": Order.DeliveryStatus.COMPLETED,
        }

    if action == RECORD_CASH_PAYMENT:

        return {
            "payment_status": Order.PaymentStatus.PAID,
        }

    if action == CANCEL_ORDER:

        return {
            "status": Order.OrderStatus.CANCELLED,
            "delivery_status": Order.DeliveryStatus.CANCELLED,
        }

    raise OrderLifecycleError(
        "Unsupported order lifecycle action."
    )


# Customer-facing delivery progress.
# These stages describe persisted order states, not
# estimated dates or calculated completion percentages.

ORDER_PROGRESS_STAGES = (
    (
        "placed",
        "Order placed",
        "Your order has been placed",
        "Awaiting confirmation from Career Services.",
    ),
    (
        "confirmed",
        "Order confirmed",
        "Your order has been confirmed",
        "Career Services is preparing your service delivery.",
    ),
    (
        "scheduled",
        "Delivery scheduled",
        "Your delivery has been scheduled",
        "Your service delivery has been marked as scheduled.",
    ),
    (
        "in_progress",
        "In progress",
        "Your service delivery is in progress",
        "Career Services has started delivering your service.",
    ),
    (
        "completed",
        "Completed",
        "Your service delivery is complete",
        "All delivery activities for this order have been marked complete.",
    ),
)


def get_order_progress(order):
    """
    Return read-only presentation data for customer tracking.

    Uses the existing lifecycle consistency rules.
    Does not perform database queries or modify the order.
    """

    if not _has_consistent_state(order):

        return {
            "state": "untracked",
            "current_stage": None,
            "heading": "Delivery tracking unavailable",
            "description": (
                "Reliable delivery progress is not available "
                "for this order."
            ),
            "steps": (),
        }

    if order.status == Order.OrderStatus.CANCELLED:

        return {
            "state": "cancelled",
            "current_stage": None,
            "heading": "Your order has been cancelled",
            "description": (
                "Delivery will not proceed. "
                "Any previously recorded payment status "
                "remains visible in your order information."
            ),
            "steps": (),
        }

    if order.status == Order.OrderStatus.PLACED:

        current_index = 0

    else:

        current_index = {
            Order.DeliveryStatus.PENDING: 1,
            Order.DeliveryStatus.SCHEDULED: 2,
            Order.DeliveryStatus.IN_PROGRESS: 3,
            Order.DeliveryStatus.COMPLETED: 4,
        }[order.delivery_status]

    completed = (
        order.delivery_status
        == Order.DeliveryStatus.COMPLETED
    )

    steps = []

    for index, stage in enumerate(ORDER_PROGRESS_STAGES):

        key, label, _, _ = stage

        if completed or index < current_index:

            step_state = "complete"

        elif index == current_index:

            step_state = "current"

        else:

            step_state = "upcoming"

        steps.append({
            "key": key,
            "label": label,
            "number": index + 1,
            "state": step_state,
            "is_current": index == current_index,
        })

    key, _, heading, description = (
        ORDER_PROGRESS_STAGES[current_index]
    )

    return {
        "state": "completed" if completed else "active",
        "current_stage": key,
        "heading": heading,
        "description": description,
        "steps": tuple(steps),
    }
