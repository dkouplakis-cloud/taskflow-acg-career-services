
"""
Validated reporting filters for TaskFlow business analytics.

The HTML dashboard and JSON endpoint share these validation
rules to ensure consistent and bounded reporting requests.
"""

from datetime import timedelta

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Category


# Default reporting period, including the current day.
DEFAULT_REPORTING_DAYS = 30

# Limit reporting requests to a maximum of 366 calendar days.
MAX_REPORTING_DAYS = 366


class AnalyticsFilterForm(forms.Form):
    """
    Validate the date range and catalogue category used
    by the administrator business analytics dashboard.
    """

    start_date = forms.DateField(
        required=False,
        label="Start date",
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(
            format="%Y-%m-%d",
            attrs={
                "type": "date",
            },
        ),
    )

    end_date = forms.DateField(
        required=False,
        label="End date",
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(
            format="%Y-%m-%d",
            attrs={
                "type": "date",
            },
        ),
    )

    category = forms.ChoiceField(
        required=False,
        label="Category",
        choices=(),
    )

    def __init__(self, *args, **kwargs):
        """
        Load current catalogue categories and establish
        the default reporting period.
        """

        super().__init__(*args, **kwargs)

        self.today = timezone.localdate()

        default_start = self.today - timedelta(
            days=DEFAULT_REPORTING_DAYS - 1
        )

        self.initial.setdefault(
            "start_date",
            default_start,
        )

        self.initial.setdefault(
            "end_date",
            self.today,
        )

        # Administrators may analyse historical activity
        # associated with inactive catalogue categories.
        categories = (
            Category.objects
            .select_related("parent")
            .order_by("name", "pk")
        )

        category_choices = [
            ("", "All categories"),
        ]

        for category in categories:

            if category.parent_id is not None:

                label = (
                    f"{category.parent.name} / "
                    f"{category.name}"
                )

            else:
                label = category.name

            if not category.is_active:
                label = f"{label} (Inactive)"

            category_choices.append(
                (category.slug, label)
            )

        self.fields["category"].choices = (
            category_choices
        )

    def clean(self):
        """
        Reject ambiguous, invalid, future or excessively
        large reporting date ranges.
        """

        cleaned_data = super().clean()

        # Reject repeated filter parameters rather than
        # silently accepting an ambiguous final value.
        if hasattr(self.data, "getlist"):

            for field_name in (
                "start_date",
                "end_date",
                "category",
            ):

                if len(
                    self.data.getlist(field_name)
                ) > 1:

                    self.add_error(
                        field_name,
                        "Provide only one value "
                        "for this filter.",
                    )

        # Individual field validation has already failed.
        if (
            "start_date" not in cleaned_data
            or "end_date" not in cleaned_data
        ):
            return cleaned_data

        start_date = cleaned_data["start_date"]
        end_date = cleaned_data["end_date"]

        # An empty date range uses the default period.
        if start_date is None and end_date is None:

            start_date = self.today - timedelta(
                days=DEFAULT_REPORTING_DAYS - 1
            )

            end_date = self.today

        elif start_date is None or end_date is None:

            raise ValidationError(
                "Provide both a start date and an end date."
            )

        # Analytics reports contain historical and
        # current activity, not future projections.
        if (
            start_date > self.today
            or end_date > self.today
        ):

            raise ValidationError(
                "Reporting dates cannot be in the future."
            )

        if start_date > end_date:

            raise ValidationError(
                "The start date must not be "
                "after the end date."
            )

        # Include both boundary dates in the period.
        reporting_days = (
            end_date - start_date
        ).days + 1

        if reporting_days > MAX_REPORTING_DAYS:

            raise ValidationError(
                f"Select a reporting period of no more "
                f"than {MAX_REPORTING_DAYS} days."
            )

        cleaned_data["start_date"] = start_date
        cleaned_data["end_date"] = end_date

        return cleaned_data