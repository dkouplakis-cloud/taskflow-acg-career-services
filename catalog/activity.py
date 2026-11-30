
"""
Catalogue activity tracking for TaskFlow.

Record authenticated catalogue interactions for
personalized dashboards and recommendations.

Search activity stores controlled category identifiers
rather than the user's original search text.
"""

import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.utils import timezone

from .models import CatalogActivity
from .visibility import get_visible_category_ids


logger = logging.getLogger(__name__)


# Bound search interests to focused catalogue searches.
MAX_SEARCH_CATEGORIES = 3

# Avoid storing repeated category interests within 24 hours.
SEARCH_REPEAT_HOURS = 24

# Store controlled identifiers instead of raw search text.
SEARCH_CATEGORY_PREFIX = "category:"


def record_item_view(*, user, item):
    """
    Record a successfully viewed catalogue service.

    Anonymous and inactive accounts are excluded.
    The calling view must enforce catalogue visibility
    before invoking this function.
    """

    if (
        not user.is_authenticated
        or not user.is_active
    ):
        return

    try:
        # Isolate activity persistence so a tracking
        # failure does not invalidate catalogue browsing.
        with transaction.atomic():

            CatalogActivity.objects.create(
                user=user,
                item=item,
                activity_type=CatalogActivity.ActivityType.VIEW,
            )

    except DatabaseError:

        # Activity tracking is supplementary functionality.
        # Log failures without preventing catalogue access.
        logger.exception(
            "Unable to record catalogue item view."
        )


def record_search_categories(*, user, category_ids):
    """
    Record category interests from a successful search.

    The calling view must supply category IDs derived
    from validated, publicly visible search results.

    Never accept or persist the original search text.
    """

    if (
        not user.is_authenticated
        or not user.is_active
        or user.pk is None
    ):
        return

    # Accept only positive integer category identifiers.
    # Boolean values are not valid category identifiers.
    category_ids = tuple(category_ids)

    if any(
        type(category_id) is not int
        or category_id <= 0
        for category_id in category_ids
    ):
        return

    # Remove duplicate categories from the same search.
    unique_ids = set(category_ids)

    # Ignore empty or excessively broad search interests.
    if (
        not unique_ids
        or len(unique_ids) > MAX_SEARCH_CATEGORIES
    ):
        return

    try:

        with transaction.atomic():

            # Recheck that the account remains active.
            User = get_user_model()

            if not User.objects.filter(
                pk=user.pk,
                is_active=True,
            ).exists():
                return

            # Enforce the existing catalogue visibility
            # policy, including inactive category ancestors.
            visible_ids = set(
                get_visible_category_ids()
            )

            if not unique_ids.issubset(visible_ids):
                return

            # Construct controlled search-interest tokens.
            tokens = {
                f"{SEARCH_CATEGORY_PREFIX}{category_id}"
                for category_id in unique_ids
            }

            cutoff = timezone.now() - timedelta(
                hours=SEARCH_REPEAT_HOURS
            )

            # Retrieve only this account's recent interests.
            existing_tokens = set(
                CatalogActivity.objects.filter(
                    user_id=user.pk,
                    activity_type=(
                        CatalogActivity.ActivityType.SEARCH
                    ),
                    search_query__in=tokens,
                    created_at__gte=cutoff,
                ).values_list(
                    "search_query",
                    flat=True,
                )
            )

            new_tokens = sorted(
                tokens - existing_tokens
            )

            # Persist category interests without retaining
            # the original search text or item identifiers.
            if new_tokens:

                CatalogActivity.objects.bulk_create(
                    [
                        CatalogActivity(
                            user_id=user.pk,
                            activity_type=(
                                CatalogActivity.ActivityType.SEARCH
                            ),
                            search_query=token,
                        )
                        for token in new_tokens
                    ]
                )

    except DatabaseError:

        # Search tracking must never prevent access to
        # the ordinary public catalogue.
        logger.exception(
            "Unable to record catalogue search interests."
        )