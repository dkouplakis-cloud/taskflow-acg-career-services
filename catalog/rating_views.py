
"""
Asynchronous catalogue rating endpoints for TaskFlow.

Accept validated rating submissions from authenticated
accounts and return structured JSON responses without
requiring a complete page reload.
"""

import logging

from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import (
    PermissionDenied,
    ValidationError,
)
from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from core.account_identity import AccountIdentityBusyError
from core.session_security import SESSION_GENERATION_KEY

from .rating_forms import CatalogRatingForm
from .rating_services import (
    RatingItemUnavailableError,
    get_rating_summary,
    save_catalog_rating,
)


logger = logging.getLogger(__name__)


@login_not_required
@never_cache
@require_POST
@csrf_protect
def submit_rating(request, slug):
    """
    Create or update the authenticated user's rating.

    Authentication is checked explicitly to provide
    predictable JSON responses for asynchronous requests.

    Account ownership is derived exclusively from the
    authenticated session, never from submitted data.
    """

    # Prevent anonymous and inactive accounts from
    # submitting ratings through direct HTTP requests.
    if (
        not request.user.is_authenticated
        or not request.user.is_active
    ):
        return JsonResponse(
            {
                "success": False,
                "code": "authentication_required",
                "message": (
                    "Please sign in to submit a rating."
                ),
            },
            status=403,
        )

    # Validate submitted values before acquiring
    # the database synchronization lock.
    form = CatalogRatingForm(request.POST)

    if not form.is_valid():
        return JsonResponse(
            {
                "success": False,
                "code": "invalid_rating",
                "message": "Please select a valid rating.",
                "errors": form.errors.get_json_data(),
            },
            status=400,
        )

    try:

        # Keep persistence and statistics retrieval
        # inside the same database transaction.
        with transaction.atomic():

            rating, created = save_catalog_rating(
                actor=request.user,
                session_generation=request.session.get(
                    SESSION_GENERATION_KEY
                ),
                slug=slug,
                form=form,
            )

            summary = get_rating_summary(
                item_id=rating.item_id
            )

    except PermissionDenied:

        return JsonResponse(
            {
                "success": False,
                "code": "session_invalid",
                "message": (
                    "Your session is no longer valid. "
                    "Please sign in again."
                ),
            },
            status=403,
        )

    except ValidationError:

        return JsonResponse(
            {
                "success": False,
                "code": "invalid_rating",
                "message": "Please select a valid rating.",
            },
            status=400,
        )

    except RatingItemUnavailableError:

        return JsonResponse(
            {
                "success": False,
                "code": "item_unavailable",
                "message": (
                    "This career service is unavailable."
                ),
            },
            status=404,
        )

    except AccountIdentityBusyError:

        return JsonResponse(
            {
                "success": False,
                "code": "temporarily_unavailable",
                "message": (
                    "The rating service is temporarily "
                    "busy. Please try again."
                ),
            },
            status=503,
        )

    except DatabaseError:

        # Log technical failures on the server without
        # exposing database details to the browser.
        logger.exception(
            "Unable to complete catalogue rating request."
        )

        return JsonResponse(
            {
                "success": False,
                "code": "persistence_failed",
                "message": (
                    "Unable to save your rating. "
                    "Please try again."
                ),
            },
            status=500,
        )

    # Return the authenticated user's saved score
    # together with updated public rating statistics.
    return JsonResponse(
        {
            "success": True,
            "created": created,
            "message": (
                "Your rating has been submitted."
                if created
                else "Your rating has been updated."
            ),
            "rating": {
                "user_score": rating.score,
                "average": summary["average"],
                "count": summary["count"],
            },
        },
        status=201 if created else 200,
    )