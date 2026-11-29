
"""
Transactional catalogue rating management for TaskFlow.

Allow authenticated users to create and update their
own ratings while enforcing account security,
catalogue visibility and database consistency.
"""

from django.core.exceptions import (
    PermissionDenied,
    ValidationError,
)

from core.account_identity import account_identity_transaction
from core.models import UserProfile
from django.db.models import Avg, Count
from .models import CatalogItem, CatalogRating
from .rating_forms import CatalogRatingForm
from .visibility import get_visible_category_ids


class RatingItemUnavailableError(Exception):
    """
    Raised when a requested catalogue item does not
    exist or is not publicly available for rating.
    """


def save_catalog_rating(
    *,
    actor,
    session_generation,
    slug,
    form,
):
    """
    Create or update the authenticated user's rating.

    Resolve account ownership from the authenticated
    session and the catalogue item from its URL slug.

    Return the saved rating and a Boolean indicating
    whether a new rating record was created.
    """

    # Reject unexpected or invalid form instances.
    if (
        not isinstance(form, CatalogRatingForm)
        or not form.is_valid()
    ):
        raise ValidationError(
            "A valid catalogue rating is required."
        )

    # Reject unauthenticated accounts and malformed
    # session generation values before database writes.
    if (
        not actor.is_authenticated
        or actor.pk is None
        or type(session_generation) is not int
        or session_generation < 1
    ):
        raise PermissionDenied(
            "A valid authenticated session is required."
        )

    score = form.cleaned_data["score"]

    # Coordinate rating persistence with administrative
    # account lifecycle operations.
    with account_identity_transaction():

        # Revalidate account status and session generation
        # using current database information.
        account_is_current = (
            UserProfile.objects.filter(
                user_id=actor.pk,
                user__is_active=True,
                session_generation=session_generation,
            ).exists()
        )

        if not account_is_current:
            raise PermissionDenied(
                "Your account or session is no longer valid."
            )

        # Apply the same visibility policy used by the
        # public catalogue and personalized dashboard.
        item = (
            CatalogItem.objects
            .filter(
                slug=slug,
                is_active=True,
                is_available=True,
                category_id__in=get_visible_category_ids(),
            )
            .first()
        )

        if item is None:
            raise RatingItemUnavailableError(
                "This career service is unavailable."
            )

        # Update only the numerical rating.
        # Preserve any existing written review.
        # The database uniqueness constraint prevents
        # duplicate ratings for the same user and item.
        rating, created = (
            CatalogRating.objects.update_or_create(
                user_id=actor.pk,
                item=item,
                defaults={
                    "score": score,
                },
            )
        )

    return rating, created
def get_rating_summary(*, item_id):
    """
    Return aggregate rating statistics for a catalogue item.

    Do not expose individual users' identities or
    written reviews through the public rating summary.
    """

    statistics = CatalogRating.objects.filter(
        item_id=item_id
    ).aggregate(
        average=Avg("score"),
        count=Count("pk"),
    )

    average = statistics["average"]

    return {
        "average": (
            round(float(average), 1)
            if average is not None
            else None
        ),
        "count": statistics["count"],
    }