
"""
Session-generation-aware authentication for TaskFlow.

Extend Django's existing ModelBackend to prevent delayed
authentication requests from receiving a newer session
generation after an account lifecycle transition.

Django remains responsible for credential verification,
password hashing and its native permission mechanisms.
"""

from asgiref.sync import sync_to_async

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

from .models import UserProfile


class TaskFlowModelBackend(ModelBackend):
    """
    Preserve Django authentication while binding successful
    credential verification to an account session generation.
    """

    def authenticate(
        self,
        request,
        username=None,
        password=None,
        **kwargs
    ):
        """
        Authenticate credentials against a consistent
        account lifecycle generation.
        """

        User = get_user_model()

        # Preserve Django's supported username argument
        # and identifier-field fallback behaviour.
        if username is None:
            username = kwargs.get(User.USERNAME_FIELD)

        if username is None or password is None:
            return None

        # Capture the account identity and session generation
        # before Django begins credential verification.
        authentication_snapshot = (
            UserProfile.objects.filter(
                user__username=username,
                user__is_active=True,
            )
            .values_list(
                "user_id",
                "session_generation",
            )
            .first()
        )

        # Delegate password verification to Django.
        # Always execute the native authentication backend,
        # including when no matching profile was found.
        user = super().authenticate(
            request,
            username=username,
            password=password,
            **kwargs
        )

        # Reject invalid credentials using Django's normal
        # authentication failure behaviour.
        if user is None:
            return None

        # Accounts without a valid pre-authentication profile
        # snapshot must not receive authenticated sessions.
        if authentication_snapshot is None:
            return None

        account_id, session_generation = (
            authentication_snapshot
        )

        # Ensure authentication resolved the same identity
        # that was captured before credential verification.
        if user.pk != account_id:
            return None

        # Revalidate the account's current activation status
        # and session generation after password verification.
        authorization_is_current = (
            UserProfile.objects.filter(
                user_id=account_id,
                user__is_active=True,
                session_generation=session_generation,
            ).exists()
        )

        if not authorization_is_current:
            return None

        # Preserve the ORIGINAL generation on the authenticated
        # user object. The login signal must use this value
        # rather than retrieving a potentially newer generation.
        user._taskflow_session_generation = session_generation

        return user

    async def aauthenticate(
        self,
        request,
        username=None,
        password=None,
        **kwargs
    ):
        """
        Apply the same generation checks to asynchronous
        authentication supported by Django 5.2.

        Reuse the synchronous implementation to prevent
        duplicated or inconsistent authentication policies.
        """

        return await sync_to_async(
            self.authenticate,
            thread_sensitive=True,
        )(
            request,
            username=username,
            password=password,
            **kwargs
        )