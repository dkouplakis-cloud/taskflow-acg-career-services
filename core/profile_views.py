
"""
Self-service profile views for TaskFlow.

Provide authenticated users with access to their own
personal information and profile picture management.
"""

import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_safe,
    require_http_methods,
)
from catalog.cart_http import cart_state_http_errors
from .dashboard_services import get_dashboard_data
from .account_identity import AccountIdentityBusyError
from .models import UserProfile
from .profile_forms import (
    ProfileDetailsForm,
    AvatarUploadForm,
)
from .profile_services import (
    update_profile_details,
    update_profile_avatar,
    remove_profile_avatar,
)
from .session_security import SESSION_GENERATION_KEY


logger = logging.getLogger(__name__)


def _get_authenticated_profile(request):
    """
    Retrieve the current user's profile using fresh
    account and session authorization information.
    """

    generation = request.session.get(
        SESSION_GENERATION_KEY
    )

    if (
        not request.user.is_authenticated
        or type(generation) is not int
        or generation < 1
    ):
        raise PermissionDenied(
            "A valid authenticated session is required."
        )

    profile = (
        UserProfile.objects
        .select_related("user")
        .filter(
            user_id=request.user.pk,
            user__is_active=True,
            session_generation=generation,
        )
        .first()
    )

    if profile is None:
        raise PermissionDenied(
            "Your account or session is no longer valid."
        )

    return profile


@never_cache
@login_required
@require_safe
def profile_detail(request):
    """
    Display the authenticated user's personal profile.

    No account identifier is accepted from the URL
    or submitted request parameters.
    """

    profile = _get_authenticated_profile(request)

    return render(
        request,
        "profiles/profile_detail.html",
        {
            "account": profile.user,
            "profile": profile,
            "page_title": "My Profile",
        }
    )


@never_cache
@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def profile_edit(request):
    """
    Allow users to manage their own personal information
    and profile picture through independent operations.
    """

    profile = _get_authenticated_profile(request)
    account = profile.user

    # Initialize the personal information form using
    # the current database values.
    details_form = ProfileDetailsForm(
        initial={
            "first_name": account.first_name,
            "last_name": account.last_name,
            "bio": profile.bio,
        }
    )

    avatar_form = AvatarUploadForm()

    if request.method == "POST":

        action = request.POST.get("action")

        # Select only explicitly supported operations.
        if action == "details":

            details_form = ProfileDetailsForm(
                data=request.POST
            )

            submitted_form = details_form
            operation = update_profile_details
            success_message = (
                "Your personal information has been updated."
            )

        elif action == "upload_avatar":

            avatar_form = AvatarUploadForm(
                data=request.POST,
                files=request.FILES,
            )

            submitted_form = avatar_form
            operation = update_profile_avatar
            success_message = (
                "Your profile picture has been updated."
            )

        elif action == "remove_avatar":

            submitted_form = None
            operation = remove_profile_avatar
            success_message = (
                "Your profile picture has been removed."
            )

        else:

            return HttpResponseBadRequest(
                "Unsupported profile operation."
            )

        # Invalid submissions retain their form errors
        # and are rendered without changing the database.
        if (
            submitted_form is None
            or submitted_form.is_valid()
        ):

            # Authorization information comes exclusively
            # from the authenticated server-side session.
            arguments = {
                "actor": request.user,
                "session_generation": request.session.get(
                    SESSION_GENERATION_KEY
                ),
            }

            if submitted_form is not None:
                arguments["form"] = submitted_form

            try:

                operation(**arguments)

            except AccountIdentityBusyError:

                error_message = (
                    "Profile management is temporarily busy. "
                    "Please try again in a moment."
                )

            except (IntegrityError, OSError):

                # Record operational failures without exposing
                # internal database or storage information.
                logger.exception(
                    "Unable to complete profile operation."
                )

                error_message = (
                    "Your profile could not be updated. "
                    "Please try again."
                )

            else:

                messages.success(
                    request,
                    success_message
                )

                # Post/Redirect/Get prevents accidental
                # duplicate submissions after refreshing.
                return redirect("profile:edit")

            # Display controlled operation failures while
            # preserving valid personal information inputs.
            if submitted_form is not None:

                submitted_form.add_error(
                    None,
                    error_message
                )

            else:

                messages.error(
                    request,
                    error_message
                )

    return render(
        request,
        "profiles/profile_edit.html",
        {
            "account": account,
            "profile": profile,
            "details_form": details_form,
            "avatar_form": avatar_form,
            "page_title": "Edit Profile",
        }
    )

@never_cache
@login_required
@require_safe
@cart_state_http_errors
def personal_dashboard(request):
    """
    Display the authenticated user's personalized
    career services dashboard.

    All activity and statistics are restricted to
    the current authenticated account.
    """

    # Verify the account and session authorization state.
    profile = _get_authenticated_profile(request)

    context = {
        "account": profile.user,
        "profile": profile,
        "page_title": "My Dashboard",
    }

    # Retrieve real statistics and recent activity
    # through the tested dashboard data service.
    context.update(
        get_dashboard_data(request)
    )

    return render(
        request,
        "profiles/dashboard.html",
        context
    )