
"""
Transactional protection for Career Services workspace mutations.

Coordinate project team changes and task assignment operations
using TaskFlow's existing shared database synchronization lock.
"""

from functools import wraps
from core.session_security import SESSION_GENERATION_KEY
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse

from core.account_identity import (
    AccountIdentityBusyError,
    account_identity_transaction,
)

from core.permissions import (
    can_access_workspace,
    is_career_services_staff,
)


def workspace_write_transaction(*, staff_only=False):
    """
    Serialize workspace POST operations.

    Acquire the existing database write lock before retrieving,
    validating or modifying project and task records.

    Read-only requests do not acquire the write lock.
    """

    def decorator(view_func):

        @wraps(view_func)
        def wrapped_view(request, *args, **kwargs):

            # Read-only requests do not require serialization.
            if request.method != "POST":

                return view_func(
                    request,
                    *args,
                    **kwargs,
                )

            try:

                with account_identity_transaction():

                    # Revalidate the authenticated account
                    # after acquiring the database lock.

                    # Preserve the authentication generation
                    # established when the user logged in.
                    session_generation = request.session.get(
                        SESSION_GENERATION_KEY
                    )

                    if (
                        type(session_generation) is not int
                        or session_generation < 1
                    ):

                        raise PermissionDenied(
                            "A valid authenticated session "
                            "is required."
                        )

                    # Revalidate the account and its original
                    # session generation inside the transaction.
                    current_user = (
                        get_user_model()
                        .objects.filter(
                            pk=request.user.pk,
                            is_active=True,
                            profile__session_generation=(
                                session_generation
                            ),
                        )
                        .first()
                    )

                    if current_user is None:

                        raise PermissionDenied(
                            "Your account or session "
                            "is no longer valid."
                        )

                    # Project management requires office-wide
                    # Career Services staff authorization.
                    if staff_only:

                        authorized = (
                            is_career_services_staff(
                                current_user
                            )
                        )

                    else:

                        authorized = (
                            can_access_workspace(
                                current_user
                            )
                        )

                    if not authorized:

                        raise PermissionDenied(
                            "Your workspace permissions "
                            "are no longer valid."
                        )

                    # Use current account information for
                    # subsequent project-level authorization.
                    request.user = current_user

                    # The protected view retrieves and validates
                    # its records inside the same transaction.
                    return view_func(
                        request,
                        *args,
                        **kwargs,
                    )

            except AccountIdentityBusyError:

                # The transaction has already rolled back.
                # Do not expose internal database details.
                return HttpResponse(
                    "The workspace is temporarily busy. "
                    "Please try again.",
                    status=503,
                    content_type="text/plain; charset=utf-8",
                    headers={
                        "Retry-After": "1",
                        "Cache-Control": "no-store",
                    },
                )

        return wrapped_view

    return decorator