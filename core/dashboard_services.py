
"""
Personalized dashboard data services for TaskFlow.

Aggregate authenticated users' catalogue activity,
ratings, orders and shopping cart information.

All personal database queries are restricted to the
current account.
"""

from django.core.exceptions import PermissionDenied
from django.db.models import OuterRef, Subquery

from catalog.cart_state_services import read_cart_snapshot
from catalog.models import (
    CatalogActivity,
    CatalogItem,
    CatalogRating,
    Order,
)
from catalog.recommendation_services import get_recommendations
from catalog.visibility import get_visible_category_ids


# Limit recent activity sections to manageable sizes.
RECENT_VIEW_LIMIT = 6
RECENT_ORDER_LIMIT = 3
RECENT_RATING_LIMIT = 3


def get_dashboard_data(request):
    """
    Return personalized dashboard statistics and records.

    Use the authenticated account exclusively. Never
    obtain account identifiers from request parameters.
    """

    account = request.user

    if (
        not account.is_authenticated
        or not account.is_active
    ):
        raise PermissionDenied(
            "An active authenticated account is required."
        )

    # Reuse the public catalogue visibility policy.
    visible_items = CatalogItem.objects.filter(
        is_active=True,
        is_available=True,
        category_id__in=get_visible_category_ids(),
    )

    # Retrieve the latest visit to each catalogue item.
    # Restrict activity to the authenticated account.
    latest_view = (
        CatalogActivity.objects
        .filter(
            user_id=account.pk,
            item_id=OuterRef("pk"),
            activity_type=CatalogActivity.ActivityType.VIEW,
        )
        .order_by("-created_at", "-pk")
        .values("created_at")[:1]
    )

    # Each catalogue item appears only once, regardless
    # of how many times the account has visited it.
    viewed_items = (
        visible_items
        .select_related("category")
        .annotate(
            last_viewed_at=Subquery(latest_view)
        )
        .filter(last_viewed_at__isnull=False)
        .order_by("-last_viewed_at", "-pk")
    )

    # Historical orders remain accessible even when
    # their original catalogue items are unavailable.
    orders = (
        Order.objects
        .filter(user_id=account.pk)
        .order_by("-created_at", "-pk")
    )

    # Display ratings only for currently visible items.
    ratings = (
        CatalogRating.objects
        .filter(
            user_id=account.pk,
            item_id__in=visible_items.values("pk"),
        )
        .select_related(
            "item",
            "item__category",
        )
        .order_by("-updated_at", "-pk")
    )

    # Reuse the existing validated session cart.
    # Quantities represent selected units, not orders.
    cart = read_cart_snapshot(request)

    return {
        "total_orders": orders.count(),

        "total_viewed_services": viewed_items.count(),

        "total_ratings": ratings.count(),

        "cart_quantity": sum(cart.values()),

        "recently_viewed": list(
            viewed_items[:RECENT_VIEW_LIMIT]
        ),

        "recent_orders": list(
            orders
            .prefetch_related("items")[:RECENT_ORDER_LIMIT]
        ),

        "recent_ratings": list(
            ratings[:RECENT_RATING_LIMIT]
        ),

        # Discover relevant career opportunities using
        # the authenticated account's recommendation profile.
        "recommendations": get_recommendations(
            user=account
        ),
    }