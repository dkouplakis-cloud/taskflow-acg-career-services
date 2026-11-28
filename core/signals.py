
"""
Django signals for the core application.

Automatically create user profiles and associate authenticated
sessions with the account generation established at login.
"""

from django.conf import settings
from django.contrib.auth.signals import user_logged_in
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import UserProfile
from .session_security import SESSION_GENERATION_KEY


@receiver(
    post_save,
    sender=settings.AUTH_USER_MODEL,
    dispatch_uid="core_create_user_profile"
)
def create_user_profile(sender, instance, created, **kwargs):
    """
    Give newly created users a Regular User profile.

    Existing users and profiles are not modified.
    """

    if created:
        UserProfile.objects.get_or_create(
            user=instance,
            defaults={
                "role": UserProfile.Role.REGULAR
            }
        )


@receiver(
    user_logged_in,
    dispatch_uid="core_record_session_generation"
)
def record_session_generation(sender, request, user, **kwargs):
    """
    Associate an authenticated session with its original
    account session generation.

    Credential-based authentication must preserve the
    generation captured by TaskFlowModelBackend.
    """

    # Credential-based authentication supplies the original
    # generation on the authenticated user object.
    if hasattr(user, "_taskflow_session_generation"):

        session_generation = (
            user._taskflow_session_generation
        )

    else:

        # Support trusted programmatic login operations,
        # including Django's force_login testing utility.
        # These operations deliberately bypass credential
        # authentication and require a current active account.
        session_generation = (
            UserProfile.objects.filter(
                user_id=user.pk,
                user__is_active=True,
            )
            .values_list(
                "session_generation",
                flat=True,
            )
            .first()
        )

    # Do not associate a session with an invalid generation.
    # The validation middleware will reject authenticated
    # sessions that have no valid generation recorded.
    if (
        type(session_generation) is not int
        or session_generation < 1
    ):

        request.session.pop(
            SESSION_GENERATION_KEY,
            None,
        )

        return

    # Store the original authentication generation.
    # Never replace a captured generation with a newer value.
    request.session[SESSION_GENERATION_KEY] = (
        session_generation
    )