
"""
Custom authentication views for TaskFlow.

Provide role-aware login redirection while
preserving Django's built-in authentication
and safe redirect handling.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.hashers import make_password
from django.contrib.auth.views import LoginView
from django.db import IntegrityError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from .account_identity import (
    AccountIdentityBusyError,
    account_identity_transaction,
)
from .forms import StudentRegistrationForm
from .models import StudentRegistrationRequest, UserProfile
from .permissions import can_access_workspace
from django.http import HttpResponseBadRequest
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.debug import sensitive_variables


class TaskFlowLoginView(LoginView):
    """
    Redirect authenticated users to their appropriate
    TaskFlow portal according to their authorized access.

    Preserve Django's built-in authentication and
    safe handling of the 'next' redirect parameter.
    """

    def get_default_redirect_url(self):
        """
        Administrators access the administration dashboard.

        Authorized workspace members retain their
        existing internal workspace destination.

        All other users access their personalized
        career services dashboard.
        """

        user = self.request.user

        # Administrators retain their management destination.
        is_administrator = UserProfile.objects.filter(
            user=user,
            role=UserProfile.Role.ADMIN
        ).exists()

        if is_administrator:
            return reverse("catalog_management:dashboard")

        # Users without internal workspace authorization
        # access their personalized career services portal.
        if not can_access_workspace(user):
            return reverse("profile:dashboard")

        # Preserve the existing destination for explicitly
        # authorized workspace personnel.
        return super().get_default_redirect_url()

@sensitive_post_parameters()
@never_cache
@login_not_required
@require_http_methods(["GET", "POST"])
@sensitive_variables()
def student_register(request):
    """
    Accept student registration applications.

    A student account is not created until the
    Career Services Administrator approves it.

    Coordinate identifier validation and persistence
    with other account identity management operations.
    """

    # Authenticated users cannot submit new applications.
    if request.user.is_authenticated:
        return redirect("catalog:list")

    if request.method == "POST":

        # Registration accepts ordinary HTML form data.
        if request.content_type not in (
            "application/x-www-form-urlencoded",
            "multipart/form-data",
        ):
            return HttpResponseBadRequest(
                "Unsupported registration submission."
            )

        # File uploads are not part of student registration.
        if request.FILES:
            return HttpResponseBadRequest(
                "File uploads are not accepted during registration."
            )

        # Reject ambiguous parameter values rather than
        # silently selecting one of several submitted values.
        if any(
            len(values) != 1
            for _, values in request.POST.lists()
        ):
            return HttpResponseBadRequest(
                "Ambiguous registration submission."
            )

        form = StudentRegistrationForm(request.POST)

        application_created = False

        try:

            # Acquire the shared synchronization lock
            # before performing registration validation.
            with account_identity_transaction():

                if form.is_valid():

                    # Store only the hashed password.
                    StudentRegistrationRequest.objects.create(
                        username=form.cleaned_data["username"],
                        first_name=form.cleaned_data["first_name"],
                        last_name=form.cleaned_data["last_name"],
                        email=form.cleaned_data["email"],
                        password_hash=make_password(
                            form.cleaned_data["password1"]
                        ),
                        status=StudentRegistrationRequest.Status.PENDING,
                    )

                    application_created = True

        except AccountIdentityBusyError:

            # Temporary database contention must not
            # produce an unhandled registration error.
            messages.error(
                request,
                "Student registration is temporarily unavailable. "
                "Please try again in a moment."
            )

            return redirect("student_register")

        except IntegrityError:

            # Handle database uniqueness conflicts
            # without exposing internal database details.
            form.add_error(
                None,
                "This registration request could not be "
                "submitted because the username or email "
                "may already be registered or reserved "
                "by a pending application. Please review "
                "your details and try again."
            )

        else:

            # Display success only after the protected
            # transaction completes successfully.
            if application_created:

                messages.success(
                    request,
                    "Your registration request has been submitted "
                    "for administrator approval. You will be able "
                    "to sign in only after your account is approved."
                )

                # Applicants remain unauthenticated until approval.
                return redirect("student_register")

    else:

        form = StudentRegistrationForm()

    return render(
        request,
        "registration/student_register.html",
        {"form": form}
    )