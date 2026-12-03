"""
Atomic checkout payment and fulfilment transactions.

Only simulated payments are supported. Real payment
credentials must never be collected or persisted.
"""

import sqlite3

from django.contrib.auth import get_user_model
from django.db import IntegrityError, OperationalError, transaction

from .cart import load_cart
from .checkout_attempt import (
    validate_attempt_quote,
    validate_checkout_attempt,
)
from .checkout_service import (
    CheckoutError,
    _persist_order,
    get_checkout_quote,
)
from .models import CatalogItem, Order


CARD_SCENARIO_APPROVED = "approved"
CARD_SCENARIO_DECLINED = "declined"


def get_allowed_delivery_methods(delivery_format):
    """
    Return delivery methods supported by a catalogue service.
    """

    formats = CatalogItem.DeliveryFormat

    if delivery_format == formats.HYBRID:
        return (
            formats.IN_PERSON,
            formats.ONLINE,
            formats.HYBRID,
        )

    if delivery_format in (
        formats.IN_PERSON,
        formats.ONLINE,
    ):
        return (delivery_format,)

    raise CheckoutError(
        "A selected service has an invalid delivery format."
    )


def validate_delivery_methods(quote, delivery_methods):
    """
    Require one compatible delivery selection per order line.
    """

    if not isinstance(delivery_methods, dict):
        raise CheckoutError(
            "Please select a valid delivery method."
        )

    expected_ids = {
        str(line["item"].pk)
        for line in quote["lines"]
    }

    if set(delivery_methods) != expected_ids:
        raise CheckoutError(
            "Please confirm delivery for every selected service."
        )

    validated = {}

    for line in quote["lines"]:

        item_id = str(line["item"].pk)
        selected = delivery_methods[item_id]

        allowed = get_allowed_delivery_methods(
            line["delivery_method"]
        )

        if (
            not isinstance(selected, str)
            or selected not in allowed
        ):
            raise CheckoutError(
                "A selected delivery method is not "
                "available for this service."
            )

        validated[item_id] = selected

    unique_methods = set(validated.values())

    if len(unique_methods) == 1:
        order_method = next(iter(unique_methods))
    else:
        order_method = Order.DeliveryMethod.MIXED

    return validated, order_method


def validate_payment(
    total_amount,
    payment_method,
    card_scenario=None,
):
    """
    Validate payment selection and derive trusted payment status.

    Customer-supplied payment statuses are never accepted.
    """

    methods = Order.PaymentMethod
    statuses = Order.PaymentStatus

    if not isinstance(payment_method, str):
        raise CheckoutError(
            "Please select a valid payment method."
        )

    if total_amount == 0:

        if (
            payment_method != methods.NOT_REQUIRED
            or card_scenario not in (None, "")
        ):
            raise CheckoutError(
                "No payment is required for this order."
            )

        return methods.NOT_REQUIRED, statuses.NOT_REQUIRED

    if payment_method == methods.CASH:

        if card_scenario not in (None, ""):
            raise CheckoutError(
                "Invalid payment information for cash payment."
            )

        return methods.CASH, statuses.PENDING

    if payment_method == methods.CARD:

        if card_scenario == CARD_SCENARIO_DECLINED:
            raise CheckoutError(
                "The simulated card payment was declined. "
                "Please try again."
            )

        if card_scenario != CARD_SCENARIO_APPROVED:
            raise CheckoutError(
                "Please select a valid simulated card option."
            )

        return methods.CARD, statuses.PAID

    raise CheckoutError(
        "Please select a valid payment method."
    )


def _get_existing_order(user, reference):
    """
    Locate a previously completed checkout.

    A reference belonging to another account must never
    disclose order information.
    """

    order = Order.objects.filter(
        checkout_reference=reference,
    ).first()

    if order is not None and order.user_id != user.pk:
        raise CheckoutError(
            "Your checkout session is invalid. "
            "Please review your cart."
        )

    return order


def _is_sqlite_lock_error(error):
    """
    Identify SQLite busy or locked errors without hiding
    unrelated operational database failures.
    """

    cause = error.__cause__

    if not isinstance(cause, sqlite3.Error):
        return False

    error_code = getattr(
        cause,
        "sqlite_errorcode",
        None,
    )

    if not isinstance(error_code, int):
        return False

    primary_code = error_code & 0xFF

    return primary_code in (
        sqlite3.SQLITE_BUSY,
        sqlite3.SQLITE_LOCKED,
    )


def complete_checkout(
    request,
    submitted_reference,
    *,
    payment_method,
    delivery_methods,
    card_scenario=None,
):
    """
    Complete one server-authorized checkout attempt.

    Returns (order, created).

    A repeated valid reference returns the original order
    without creating another order or changing its details.

    Session cleanup remains the responsibility of the
    checkout view after a successful transaction.
    """

    attempt = validate_checkout_attempt(
        request,
        submitted_reference,
    )

    user = request.user

    try:

        with transaction.atomic():

            active_account = (
                get_user_model()
                .objects.filter(
                    pk=user.pk,
                    is_active=True,
                )
                .exists()
            )

            if not active_account:
                raise CheckoutError(
                    "Your account cannot complete checkout."
                )

            existing = _get_existing_order(
                user,
                attempt.reference,
            )

            if existing is not None:
                return existing, False

            cart = load_cart(request)

            quote = get_checkout_quote(
                cart,
                lock_items=True,
            )

            validate_attempt_quote(
                attempt,
                quote,
            )

            selected_methods, order_method = (
                validate_delivery_methods(
                    quote,
                    delivery_methods,
                )
            )

            selected_payment, payment_status = (
                validate_payment(
                    quote["total_amount"],
                    payment_method,
                    card_scenario,
                )
            )

            order = _persist_order(
                user,
                quote,
                delivery_methods=selected_methods,
                checkout_reference=attempt.reference,
                payment_method=selected_payment,
                payment_status=payment_status,
                delivery_method=order_method,
                delivery_status=Order.DeliveryStatus.PENDING,
            )

            return order, True

    except IntegrityError:

        # Handle a concurrent duplicate only after the
        # failed transaction has been rolled back.
        existing = _get_existing_order(
            user,
            attempt.reference,
        )

        if existing is not None:
            return existing, False

        # Do not suppress unrelated integrity failures.
        raise

    except OperationalError as error:

        if _is_sqlite_lock_error(error):
            raise CheckoutError(
                "Checkout is temporarily busy. "
                "Please retry using the same checkout reference."
            ) from error

        # Unexpected database errors must not be hidden.
        raise
