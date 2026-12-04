"""
Shopping cart navigation context for TaskFlow.
"""

from .cart_state_services import (
    CartStateAccessError,
    CartStateBusyError,
    read_cart_snapshot,
)


def cart_navigation(request):
    """Provide an authoritative, read-only cart counter."""

    user = getattr(request, "user", None)

    if (
        user is None
        or not user.is_authenticated
        or not user.is_active
        or getattr(user, "pk", None) is None
        or not hasattr(request, "session")
    ):
        return {"navigation_cart_count": 0}

    try:
        cart = read_cart_snapshot(request)

    except (CartStateAccessError, CartStateBusyError):
        # The optional navigation indicator must not expose
        # stale cart information or break unrelated pages.
        return {"navigation_cart_count": 0}

    return {
        "navigation_cart_count": sum(cart.values()),
    }
