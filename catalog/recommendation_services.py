
"""
Personalized career service recommendations for TaskFlow.

Use authenticated catalogue activity and positive ratings
to identify interests without requiring external services
or additional database tables.
"""

from collections import Counter
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db.models import (
    Avg,
    Case,
    Count,
    IntegerField,
    Max,
    Q,
    Value,
    When,
)
from django.utils import timezone

from .models import (
    CatalogActivity,
    CatalogItem,
    CatalogRating,
)
from .visibility import get_visible_category_ids


# Bound the recommendation output and personal activity.
RECOMMENDATION_LIMIT = 6
RECENT_VIEW_DAYS = 30
MAX_VIEW_SIGNALS = 20
MAX_RATING_SIGNALS = 20


def get_recommendations(*, user):
    """
    Return ranked career service recommendations.

    Use only the authenticated user's personal activity.
    Community ratings provide a fallback for new users.
    """

    if (
        not user.is_authenticated
        or not user.is_active
        or user.pk is None
    ):
        raise PermissionDenied(
            "An active authenticated account is required."
        )

    # Reuse the established public visibility policy.
    visible_items = CatalogItem.objects.filter(
        is_active=True,
        is_available=True,
        category_id__in=get_visible_category_ids(),
    )

    # Personal ratings must belong to the current account.
    own_ratings = CatalogRating.objects.filter(
        user_id=user.pk,
    ).order_by()

    # Recent browsing activity is restricted to visible
    # services visited during the previous 30 days.
    recent_views = CatalogActivity.objects.filter(
        user_id=user.pk,
        activity_type=CatalogActivity.ActivityType.VIEW,
        created_at__gte=(
            timezone.now()
            - timedelta(days=RECENT_VIEW_DAYS)
        ),
        item_id__in=visible_items.values("pk"),
    ).order_by()

    category_weights = Counter()
    positively_rated_categories = set()

    # Treat explicit ratings as stronger signals than views.
    positive_ratings = (
        own_ratings
        .filter(
            score__gte=4,
            item_id__in=visible_items.values("pk"),
        )
        .order_by("-updated_at", "-pk")
        .values_list(
            "item__category_id",
            "score",
        )[:MAX_RATING_SIGNALS]
    )

    for category_id, score in positive_ratings:
        category_weights[category_id] += score - 1
        positively_rated_categories.add(category_id)

    # Count distinct services rather than individual
    # visits, preventing repeated refreshes from inflating
    # a category's preference score.
    #
    # Exclude rated items from browsing signals because
    # an explicit rating supersedes an implicit visit.
    distinct_views = (
        recent_views
        .exclude(
            item_id__in=own_ratings.values("item_id")
        )
        .values(
            "item_id",
            "item__category_id",
        )
        .annotate(
            latest_view=Max("created_at")
        )
        .order_by("-latest_view", "-item_id")
        [:MAX_VIEW_SIGNALS]
    )

    for activity in distinct_views:
        category_weights[
            activity["item__category_id"]
        ] += 1

    # Convert category preferences into database-level
    # ranking expressions.
    preference_conditions = [
        When(
            category_id=category_id,
            then=Value(weight),
        )
        for category_id, weight
        in category_weights.items()
    ]

    preference_expression = (
        Case(
            *preference_conditions,
            default=Value(0),
            output_field=IntegerField(),
        )
        if preference_conditions
        else Value(
            0,
            output_field=IntegerField(),
        )
    )

    # Recommend new opportunities rather than services
    # the student has already rated or recently visited.
    candidates = (
        visible_items
        .exclude(
            pk__in=own_ratings.values("item_id")
        )
        .exclude(
            pk__in=recent_views.values("item_id")
        )
        .select_related("category")
        .annotate(
            preference_score=preference_expression,

            positive_rating_count=Count(
                "ratings",
                filter=Q(ratings__score__gte=4),
            ),

            community_average=Avg(
                "ratings__score",
                default=0.0,
            ),
        )
        .order_by(
            "-preference_score",
            "-positive_rating_count",
            "-community_average",
            "-created_at",
            "-pk",
        )
    )

    recommendations = []

    for item in candidates[:RECOMMENDATION_LIMIT]:

        # Explain the ranking using the actual signals
        # contributing to the recommendation.
        if item.category_id in positively_rated_categories:

            reason = (
                "Similar to services you rated highly"
            )

        elif item.preference_score > 0:

            reason = (
                "Based on your recent browsing"
            )

        elif item.positive_rating_count > 0:

            reason = "Positive community feedback"

        else:

            reason = "Explore a new career opportunity"

        recommendations.append(
            {
                "item": item,
                "reason": reason,
                "is_personalized": (
                    item.preference_score > 0
                ),
            }
        )

    return recommendations