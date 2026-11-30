
"""
Protected business analytics views for TaskFlow.

Expose aggregate catalogue statistics exclusively
to authorized application administrators.

Reuse validated reporting filters and the shared
database aggregation service.
"""

import logging

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from django.shortcuts import render
from core.models import UserProfile
from core.permissions import role_required

from .analytics_forms import AnalyticsFilterForm
from .analytics_services import get_analytics_data


logger = logging.getLogger(__name__)


def _get_filter_errors(form):
    """
    Return controlled validation messages for the client.

    Avoid reflecting arbitrary invalid category input
    directly into the JSON response.
    """

    errors = {}

    for field_name, field_errors in (
        form.errors.as_data().items()
    ):

        messages = []

        for error in field_errors:

            if error.code == "invalid_choice":

                messages.append(
                    "Select a valid catalogue category."
                )

            else:

                messages.extend(error.messages)

        errors[field_name] = messages

    return errors


@never_cache
@role_required(UserProfile.Role.ADMIN)
@require_safe
def analytics_data(request):
    """
    Return administrator-only business analytics as JSON.

    Accept GET and HEAD requests with optional reporting
    dates and catalogue category filters.

    Never accept account identifiers or authorization
    information from request parameters.
    """

    # Apply an explicit active-account check in addition
    # to the existing application-role authorization.
    if not request.user.is_active:

        return JsonResponse(
            {
                "error": (
                    "An active administrator "
                    "account is required."
                ),
            },
            status=403,
        )

    try:

        # Validate all supported reporting filters.
        form = AnalyticsFilterForm(
            data=request.GET
        )

        if not form.is_valid():

            return JsonResponse(
                {
                    "error": (
                        "Invalid reporting filters."
                    ),

                    "errors": _get_filter_errors(
                        form
                    ),
                },
                status=400,
            )

        # Pass only validated filter values to the
        # shared database aggregation service.
        data = get_analytics_data(
            start_date=form.cleaned_data[
                "start_date"
            ],

            end_date=form.cleaned_data[
                "end_date"
            ],

            category=form.cleaned_data[
                "category"
            ],
        )

    except ValidationError:

        # A category may have been removed between
        # form validation and analytics calculation.
        return JsonResponse(
            {
                "error": (
                    "The reporting filters are no longer "
                    "valid. Please refresh and try again."
                ),
            },
            status=400,
        )

    except DatabaseError:

        # Record technical details server-side only.
        # Do not expose SQL statements or tracebacks
        # to the browser.
        logger.exception(
            "Unable to generate business analytics."
        )

        return JsonResponse(
            {
                "error": (
                    "Analytics are temporarily unavailable. "
                    "Please try again."
                ),
            },
            status=503,
        )

    # Return genuine aggregate database statistics.
    # The never_cache decorator prevents browsers and
    # intermediary caches from retaining the response.
    return JsonResponse(data)

@never_cache
@role_required(UserProfile.Role.ADMIN)
@require_safe
def analytics_dashboard(request):
    """
    Display the administrator business analytics dashboard.

    Provide server-rendered statistics and validated filters
    so the dashboard remains usable without JavaScript.

    JavaScript progressively enhances the interface through
    the existing protected analytics JSON endpoint.
    """

    if not request.user.is_active:

        raise PermissionDenied(
            "An active administrator account is required."
        )

    form = None
    report = None
    filter_errors = {}
    error_message = ""
    response_status = 200
    category_label = "All categories"

    try:

        form = AnalyticsFilterForm(
            data=request.GET
        )

        if form.is_valid():

            # Reuse the same aggregation service as
            # the administrator JSON endpoint.
            report = get_analytics_data(
                **form.cleaned_data
            )

            # Display the effective reporting dates,
            # including defaults applied during validation.
            form = AnalyticsFilterForm(
                initial=form.cleaned_data
            )

                        # Reuse the readable category label supplied by
            # the reporting form, including hierarchy context.
            category_choices = dict(
                form.fields["category"].choices
            )

            selected_category = report["filters"]["category"]

            category_label = category_choices.get(
                selected_category,
                selected_category or "All categories",
            )

        else:

            filter_errors = _get_filter_errors(form)

            # Associate reporting controls with the shared
            # validation messages, including cross-field errors.
            for field in form.fields.values():

                field.widget.attrs["aria-describedby"] = (
                    "analytics-filter-errors"
                )

            error_message = (
                "Review the reporting filters "
                "and try again."
            )

            response_status = 400

    except ValidationError:

        error_message = (
            "The reporting filters are no longer valid. "
            "Please refresh and try again."
        )

        report = None
        response_status = 400

    except DatabaseError:

        logger.exception(
            "Unable to render business analytics."
        )

        error_message = (
            "Analytics are temporarily unavailable. "
            "Please try again."
        )

        report = None
        response_status = 503

    context = {
        "page_title": "Business Analytics",
        "form": form,
        "report": report,
        "filter_errors": filter_errors,
        "error_message": error_message,
        "category_label": category_label,
    }

    return render(
        request,
        "catalog/management/analytics.html",
        context,
        status=response_status,
    )