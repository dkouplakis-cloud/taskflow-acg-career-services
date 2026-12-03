"""
Shopping cart navigation context for TaskFlow.
"""

from .cart import load_cart


def cart_navigation(request):
    """
    Expose the authenticated user's validated cart quantity.

    Do not modify session data or query catalogue records.
    """

    user = getattr(request, "user", None)

    if (
        user is None
        or not user.is_authenticated
        or not user.is_active
        or not hasattr(request, "session")
    ):
        return {"navigation_cart_count": 0}

    return {
        "navigation_cart_count": sum(
            load_cart(request).values()
        ),
    }
