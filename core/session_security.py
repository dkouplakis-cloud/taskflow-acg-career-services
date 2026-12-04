
"""
Authentication session generation enforcement for TaskFlow.

Reject sessions issued before an account lifecycle transition
while preserving Django's native authentication, session
management and password-based session validation.
"""

from django.contrib.auth import SESSION_KEY, logout
from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.exceptions import SessionInterrupted

from .models import UserProfile


# Shared key used by the login signal and session middleware.
SESSION_GENERATION_KEY = "_taskflow_session_generation"


class SessionGenerationMiddleware:
    """
    Validate authenticated sessions against the current
    account session generation before processing views.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):

        # Anonymous visitors do not require generation checks.
        # Avoid unnecessary database queries for public requests.
        if SESSION_KEY not in request.session:
            return self.get_response(request)

        # Evaluating Django's authenticated user can rotate
        # a session when a valid fallback authentication hash
        # is upgraded to the current authentication hash.
        session_key_before_authentication = (
            request.session.session_key
        )

        user = request.user

        # Force evaluation of the lazy authenticated user.
        is_authenticated = user.is_authenticated

        # Django may reject the stored authentication session
        # because the account is inactive, deleted or associated
        # with an obsolete authentication backend.
        if not is_authenticated:

            logout(request)

            return self.get_response(request)

        # Retrieve the generation recorded when the session
        # was originally authenticated.
        session_generation = request.session.get(
            SESSION_GENERATION_KEY
        )

        # Reject missing or malformed generation values.
        # A Boolean must not be accepted as an integer.
        if (
            type(session_generation) is not int
            or session_generation < 1
        ):

            logout(request)

            return self.get_response(request)

        # Verify the current account status and generation
        # directly against the database, rather than relying
        # on a potentially cached UserProfile instance.
        session_is_current = (
            UserProfile.objects.filter(
                user_id=user.pk,
                user__is_active=True,
                session_generation=session_generation,
            ).exists()
        )

        # An outdated session must never become valid again
        # after an account is subsequently reactivated.
        if not session_is_current:

            logout(request)

        elif (
            request.session.session_key
            != session_key_before_authentication
        ):

            # Django has already validated authentication
            # and upgraded the hash in the rotated session.
            # Persist that authorized state before cart
            # consumers independently validate the database.
            try:

                request.session.save()

            except UpdateError as error:

                raise SessionInterrupted(
                    "The rotated session could not be saved."
                ) from error

        # Django's existing authorization middleware and
        # view decorators continue enforcing access policies.
        return self.get_response(request)