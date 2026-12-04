
"""
Session-based shopping cart utilities for TaskFlow.

The cart stores catalogue item IDs and quantities.
Product details and prices are always retrieved
from the database when needed.
"""

import re


CART_SESSION_KEY = "catalog_cart"
CHECKOUT_ATTEMPT_SESSION_KEY = "catalog_checkout_attempt"
MAX_QUANTITY_PER_ITEM = 10
MAX_DISTINCT_CHECKOUT_ITEMS = 100
MAX_ITEM_ID = 9223372036854775807


def is_valid_cart_item_id(item_id):
    """
    Accept canonical positive ASCII integer identifiers
    within the supported database integer range.

    Validate length and format before integer conversion.
    """

    return (
        isinstance(item_id, str)
        and re.fullmatch(
            r"[1-9][0-9]{0,18}",
            item_id,
        ) is not None
        and int(item_id) <= MAX_ITEM_ID
    )


def load_cart(request):
    """
    Return a validated copy of the session cart.

    Invalid item IDs and quantities are ignored.
    """

    stored_cart = request.session.get(
        CART_SESSION_KEY,
        {}
    )

    return sanitize_cart(stored_cart)


def sanitize_cart(stored_cart):
    """
    Return a validated, independent copy of cart data.

    Shared by legacy sessions and authoritative
    database-backed cart state.
    """

    if not isinstance(stored_cart, dict):
        return {}

    cart = {}

    for item_id, quantity in stored_cart.items():

        # Session cart keys must be valid item IDs.
        if not is_valid_cart_item_id(item_id):
            continue

        # Quantities must be integers within limits.
        # Reject booleans because bool subclasses int.
        if type(quantity) is not int:
            continue

        if not 1 <= quantity <= MAX_QUANTITY_PER_ITEM:
            continue

        cart[item_id] = quantity

    return cart


def save_cart(request, cart):
    """
    Save cart contents into the Django session.
    """

    previous_cart = load_cart(request)

    if previous_cart != cart:
        request.session.pop(
            CHECKOUT_ATTEMPT_SESSION_KEY,
            None,
        )

    request.session[CART_SESSION_KEY] = cart

    # Explicitly mark the session as changed.
    request.session.modified = True
