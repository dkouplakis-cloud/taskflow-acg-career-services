"""
Authoritative checkout authorization for database-backed carts.

Checkout references are bound to authenticated cart ownership,
cart revisions and server-calculated quote fingerprints.

No payment credentials are collected or persisted here.
"""

from time import time
from uuid import uuid4

from django.utils import timezone

from .cart_state_services import (
    CartStateBusyError,
    initialized_cart_state,
    locked_cart_session,
)
from .checkout_attempt import (
    CheckoutAttempt,
    _parse_reference,
    get_quote_fingerprint,
    read_attempt_data,
    validate_attempt_quote,
)
from .checkout_service import (
    CheckoutError,
    _persist_order,
    get_checkout_quote,
)
from .checkout_transaction import (
    _get_existing_order,
    validate_delivery_methods,
    validate_payment,
)
from .models import CartState, Order


def _read_state_attempt(state, now):
    """Validate metadata belonging to the current cart revision."""

    stored = state.checkout_attempt

    if not isinstance(stored, dict):

        return None

    expected_fields = {
        "reference",
        "user_id",
        "quote_fingerprint",
        "issued_at",
        "cart_revision",
    }

    if set(stored) != expected_fields:

        return None

    revision = stored.get("cart_revision")

    if (
        type(revision) is not int
        or revision != state.revision
    ):

        return None

    return read_attempt_data(
        stored,
        str(state.user_id),
        now,
    )


def prepare_checkout(request):
    """
    Retrieve a current quote and issue its checkout authorization.

    Concurrent requests must acquire the same database
    synchronization boundary before issuing references.

    Returns (quote, attempt).
    """

    with initialized_cart_state(request) as state:

        quote = get_checkout_quote(
            state.cart,
            lock_items=True,
        )

        fingerprint = get_quote_fingerprint(quote)

        now = int(time())

        existing = _read_state_attempt(
            state,
            now,
        )

        if existing is not None:

            # Atomic checkout consumption should prevent a
            # committed reference from remaining active.
            # Fail safely if this invariant is violated.

            if Order.objects.filter(
                checkout_reference=existing.reference,
            ).exists():

                raise CheckoutError(
                    "This checkout has already been completed. "
                    "Please review your order history."
                )

            if existing.quote_fingerprint == fingerprint:

                return quote, existing

        attempt = CheckoutAttempt(
            reference=uuid4(),
            user_id=str(state.user_id),
            quote_fingerprint=fingerprint,
            issued_at=now,
        )

        metadata = {
            "reference": str(attempt.reference),
            "user_id": attempt.user_id,
            "quote_fingerprint": fingerprint,
            "issued_at": attempt.issued_at,
            "cart_revision": state.revision,
        }

        updated_rows = CartState.objects.filter(
            pk=state.pk,
            user_id=state.user_id,
            revision=state.revision,
        ).update(
            checkout_attempt=metadata,
            updated_at=timezone.now(),
        )

        if updated_rows != 1:

            raise CartStateBusyError(
                "Your cart has changed. Please try again."
            )

        return quote, attempt


def validate_state_checkout(state, submitted_reference):
    """
    Validate an authoritative checkout before order creation.

    The caller must hold the protected cart transaction for
    the entire validation and subsequent order creation.

    This function does not consume carts or create orders.

    Returns (quote, attempt).
    """

    reference = _parse_reference(
        submitted_reference
    )

    attempt = _read_state_attempt(
        state,
        int(time()),
    )

    if (
        reference is None
        or attempt is None
        or reference != attempt.reference
    ):

        raise CheckoutError(
            "Your checkout session is invalid or has expired. "
            "Please review your cart and try again."
        )

    quote = get_checkout_quote(
        state.cart,
        lock_items=True,
    )

    validate_attempt_quote(
        attempt,
        quote,
    )

    return quote, attempt


def _consume_checkout_cart(state):
    """
    Empty the authorized cart inside the order transaction.

    A failed conditional update must roll back the entire
    checkout, including the newly created order and items.
    """

    updated_rows = CartState.objects.filter(
        pk=state.pk,
        user_id=state.user_id,
        revision=state.revision,
    ).update(
        cart={},
        checkout_attempt={},
        revision=state.revision + 1,
        updated_at=timezone.now(),
    )

    if updated_rows != 1:

        raise CartStateBusyError(
            "Your cart has changed. Please try again."
        )


def complete_state_checkout(
    request,
    submitted_reference,
    *,
    payment_method,
    delivery_methods,
    card_scenario=None,
):
    """
    Complete an authoritative checkout atomically.

    Returns (order, created).

    Existing completed references return their original
    order without modifying the current cart.

    Card scenarios must be derived by the trusted server-side
    payment validator, never directly from HTTP parameters.
    """

    reference = _parse_reference(
        submitted_reference
    )

    if reference is None:

        raise CheckoutError(
            "Your checkout reference is invalid."
        )

    with locked_cart_session(request) as access:

        # Account and persisted session validity have
        # already been rechecked inside the transaction.

        existing = _get_existing_order(
            request.user,
            reference,
        )

        if existing is not None:

            return existing, False

        state = access.state

        # A new checkout requires an existing authoritative
        # cart and a previously issued checkout attempt.

        if state is None:

            raise CheckoutError(
                "Please review your cart before checkout."
            )

        quote, attempt = validate_state_checkout(
            state,
            submitted_reference,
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
            request.user,
            quote,
            delivery_methods=selected_methods,
            checkout_reference=attempt.reference,
            payment_method=selected_payment,
            payment_status=payment_status,
            delivery_method=order_method,
            delivery_status=Order.DeliveryStatus.PENDING,
        )

        # The cart is consumed before leaving the same
        # protected transaction that creates the order.

        _consume_checkout_cart(state)

        return order, True
