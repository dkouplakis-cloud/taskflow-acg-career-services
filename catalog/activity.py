
"""
Catalogue activity tracking for TaskFlow.

Record authenticated catalogue interactions for
personalized dashboards and future recommendations.
"""

import logging

from django.db import DatabaseError, transaction

from .models import CatalogActivity


logger = logging.getLogger(__name__)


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