
"""
Transactional self-service profile management for TaskFlow.

Allow authenticated users to update personal information
without modifying account privileges, workspace access
or security-managed authentication fields.
"""

import logging
import re

from django.contrib.auth import get_user_model
from django.core.exceptions import (
    PermissionDenied,
    ValidationError,
)
from django.db import transaction

from .account_identity import account_identity_transaction
from .models import UserProfile
from .profile_forms import (
    ProfileDetailsForm,
    AvatarUploadForm,
)


logger = logging.getLogger(__name__)


def _get_current_account(*, actor, session_generation):
    """
    Retrieve the authenticated account using its current
    database authorization state.

    Call this helper inside the shared account transaction
    before performing any profile modifications.
    """

    if (
        not actor.is_authenticated
        or actor.pk is None
        or type(session_generation) is not int
        or session_generation < 1
    ):
        raise PermissionDenied(
            "A valid authenticated session is required."
        )

    User = get_user_model()

    # Reload the account rather than relying on potentially
    # outdated authentication or profile information.
    account = (
        User.objects
        .select_related("profile")
        .filter(
            pk=actor.pk,
            is_active=True,
            profile__session_generation=session_generation,
        )
        .first()
    )

    if account is None:
        raise PermissionDenied(
            "Your account or session is no longer valid."
        )

    return account


def update_profile_details(
    *,
    actor,
    session_generation,
    form
):
    """
    Update the authenticated user's personal information.

    Account identifiers, roles, permissions and authentication
    settings are deliberately excluded from this operation.
    """

    # Reject invalid or unexpected form instances.
    if (
        not isinstance(form, ProfileDetailsForm)
        or not form.is_valid()
    ):
        raise ValidationError(
            "Valid profile information is required."
        )

    # Coordinate profile changes with administrative account
    # lifecycle operations through the existing shared lock.
    with account_identity_transaction():

        account = _get_current_account(
            actor=actor,
            session_generation=session_generation,
        )

        profile = account.profile

        # Update only explicitly permitted User fields.
        account.first_name = form.cleaned_data["first_name"]
        account.last_name = form.cleaned_data["last_name"]

        account.save(
            update_fields=[
                "first_name",
                "last_name",
            ]
        )

        # Restrict profile persistence to personal information
        # and the associated modification timestamp.
        profile.bio = form.cleaned_data["bio"]

        profile.save(
            update_fields=[
                "bio",
                "updated_at",
            ]
        )

    return account

def _delete_unreferenced_avatar(storage, filename):
    """
    Remove an obsolete TaskFlow-generated avatar only
    when no profile still references the stored file.

    Preserve legacy and unrelated media files.
    """

    if not filename:
        return

    # Restrict automatic deletion to generated avatar paths.
    if not re.fullmatch(
        r"profiles/avatars/[0-9a-f]{32}"
        r"(?:_[A-Za-z0-9]{7})?\.png",
        filename,
    ):
        return

    try:
        # Never delete a file referenced by another profile.
        if UserProfile.objects.filter(
            avatar=filename
        ).exists():
            return

        storage.delete(filename)

    except Exception:
        # Cleanup failure must not invalidate an already
        # committed profile update or hide the original error.
        logger.exception(
            "Unable to clean up obsolete profile picture."
        )


def update_profile_avatar(
    *,
    actor,
    session_generation,
    form
):
    """
    Replace the authenticated user's profile picture.

    Preserve the previous image until the database
    transaction has committed successfully.
    """

    if (
        not isinstance(form, AvatarUploadForm)
        or not form.is_valid()
    ):
        raise ValidationError(
            "A valid profile picture is required."
        )

    normalized_image = form.cleaned_data["avatar"]

    storage = None
    new_filename = None

    try:
        # Establish the outermost application transaction.
        with account_identity_transaction(durable=True):

            account = _get_current_account(
                actor=actor,
                session_generation=session_generation,
            )

            profile = account.profile

            storage = profile.avatar.storage
            old_filename = profile.avatar.name

            normalized_image.seek(0)

            # Store the normalized image without immediately
            # saving the entire UserProfile model.
            profile.avatar.save(
                normalized_image.name,
                normalized_image,
                save=False,
            )

            new_filename = profile.avatar.name

            # Never overwrite security-sensitive profile fields.
            profile.save(
                update_fields=[
                    "avatar",
                    "updated_at",
                ]
            )

            # Delete the previous image only after the new
            # database reference has committed successfully.
            if (
                old_filename
                and old_filename != new_filename
            ):
                transaction.on_commit(
                    lambda: _delete_unreferenced_avatar(
                        storage,
                        old_filename,
                    ),
                    robust=True,
                )

    except Exception:
        # Database rollback does not automatically remove
        # files already written to media storage.
        if storage is not None and new_filename:
            _delete_unreferenced_avatar(
                storage,
                new_filename,
            )

        raise

    return account


def remove_profile_avatar(
    *,
    actor,
    session_generation
):
    """
    Remove the authenticated user's profile picture.

    Restore the default initials-based avatar without
    changing any other account or profile information.
    """

    with account_identity_transaction(durable=True):

        account = _get_current_account(
            actor=actor,
            session_generation=session_generation,
        )

        profile = account.profile

        old_filename = profile.avatar.name
        storage = profile.avatar.storage

        # Removing an already absent picture is harmless.
        if not old_filename:
            return account

        # Clear the database reference first.
        profile.avatar = ""

        profile.save(
            update_fields=[
                "avatar",
                "updated_at",
            ]
        )

        # Remove the obsolete file after successful commit.
        transaction.on_commit(
            lambda: _delete_unreferenced_avatar(
                storage,
                old_filename,
            ),
            robust=True,
        )

    return account