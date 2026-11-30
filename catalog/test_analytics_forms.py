
"""
Regression tests for TaskFlow business analytics filters.

Verify reporting date boundaries, category selection,
default values and malformed request parameters.
"""

from datetime import date, timedelta
from unittest.mock import patch

from django.http import QueryDict
from django.test import TestCase

from .analytics_forms import (
    AnalyticsFilterForm,
    DEFAULT_REPORTING_DAYS,
    MAX_REPORTING_DAYS,
)
from .models import Category


class AnalyticsFilterFormTests(TestCase):
    """
    Verify that analytics filters consistently accept
    valid requests and reject invalid reporting input.
    """

    TODAY = date(2026, 11, 30)

    @classmethod
    def setUpTestData(cls):
        """
        Create isolated catalogue categories for testing.

        These records exist only in the Django test database.
        """

        cls.parent_category = Category.objects.create(
            name="Career Workshops",
            slug="career-workshops",
            is_active=True,
        )

        cls.child_category = Category.objects.create(
            name="Application Preparation",
            slug="application-preparation",
            parent=cls.parent_category,
            is_active=True,
        )

        cls.inactive_category = Category.objects.create(
            name="Archived Services",
            slug="archived-services",
            is_active=False,
        )

    def make_form(self, data=None):
        """
        Construct a form using a deterministic current date.

        This prevents tests from failing as time passes.
        """

        with patch(
            "catalog.analytics_forms.timezone.localdate",
            return_value=self.TODAY,
        ):
            return AnalyticsFilterForm(data=data)

    # ======================================================
    # DEFAULT REPORTING PERIOD
    # ======================================================

    def test_default_reporting_period(self):

        form = self.make_form({})

        self.assertTrue(form.is_valid(), form.errors)

        expected_start = self.TODAY - timedelta(
            days=DEFAULT_REPORTING_DAYS - 1
        )

        self.assertEqual(
            form.cleaned_data["start_date"],
            expected_start,
        )

        self.assertEqual(
            form.cleaned_data["end_date"],
            self.TODAY,
        )

        self.assertEqual(
            form.cleaned_data["category"],
            "",
        )

    def test_unbound_form_initial_dates(self):

        form = self.make_form()

        self.assertFalse(form.is_bound)

        self.assertEqual(
            form.initial["start_date"],
            date(2026, 11, 1),
        )

        self.assertEqual(
            form.initial["end_date"],
            self.TODAY,
        )

    def test_explicit_empty_dates_use_defaults(self):

        form = self.make_form({
            "start_date": "",
            "end_date": "",
        })

        self.assertTrue(form.is_valid(), form.errors)

        self.assertEqual(
            form.cleaned_data["start_date"],
            date(2026, 11, 1),
        )

        self.assertEqual(
            form.cleaned_data["end_date"],
            self.TODAY,
        )

    # ======================================================
    # VALID REPORTING DATE RANGES
    # ======================================================

    def test_valid_custom_date_range(self):

        form = self.make_form({
            "start_date": "2026-10-01",
            "end_date": "2026-10-31",
        })

        self.assertTrue(form.is_valid(), form.errors)

        self.assertEqual(
            form.cleaned_data["start_date"],
            date(2026, 10, 1),
        )

        self.assertEqual(
            form.cleaned_data["end_date"],
            date(2026, 10, 31),
        )

    def test_single_day_reporting_period(self):

        form = self.make_form({
            "start_date": "2026-11-30",
            "end_date": "2026-11-30",
        })

        self.assertTrue(form.is_valid(), form.errors)

    def test_maximum_reporting_period_is_inclusive(self):

        start_date = self.TODAY - timedelta(
            days=MAX_REPORTING_DAYS - 1
        )

        form = self.make_form({
            "start_date": start_date.isoformat(),
            "end_date": self.TODAY.isoformat(),
        })

        self.assertTrue(form.is_valid(), form.errors)

    def test_valid_leap_day(self):

        form = self.make_form({
            "start_date": "2024-02-29",
            "end_date": "2024-02-29",
        })

        self.assertTrue(form.is_valid(), form.errors)

    # ======================================================
    # INVALID REPORTING DATE RANGES
    # ======================================================

    def test_reporting_period_exceeding_limit(self):

        start_date = self.TODAY - timedelta(
            days=MAX_REPORTING_DAYS
        )

        form = self.make_form({
            "start_date": start_date.isoformat(),
            "end_date": self.TODAY.isoformat(),
        })

        self.assertFalse(form.is_valid())
        self.assertTrue(form.non_field_errors())

    def test_start_date_without_end_date(self):

        form = self.make_form({
            "start_date": "2026-11-01",
        })

        self.assertFalse(form.is_valid())
        self.assertTrue(form.non_field_errors())

    def test_end_date_without_start_date(self):

        form = self.make_form({
            "end_date": "2026-11-30",
        })

        self.assertFalse(form.is_valid())
        self.assertTrue(form.non_field_errors())

    def test_reversed_date_range(self):

        form = self.make_form({
            "start_date": "2026-11-30",
            "end_date": "2026-11-01",
        })

        self.assertFalse(form.is_valid())
        self.assertTrue(form.non_field_errors())

    def test_future_end_date(self):

        form = self.make_form({
            "start_date": "2026-11-01",
            "end_date": "2026-12-01",
        })

        self.assertFalse(form.is_valid())
        self.assertTrue(form.non_field_errors())

    def test_entirely_future_reporting_period(self):

        form = self.make_form({
            "start_date": "2026-12-01",
            "end_date": "2026-12-05",
        })

        self.assertFalse(form.is_valid())
        self.assertTrue(form.non_field_errors())

    def test_invalid_calendar_date(self):

        form = self.make_form({
            "start_date": "2026-02-30",
            "end_date": "2026-03-01",
        })

        self.assertFalse(form.is_valid())
        self.assertIn("start_date", form.errors)

    def test_invalid_date_format(self):

        form = self.make_form({
            "start_date": "01/11/2026",
            "end_date": "2026-11-30",
        })

        self.assertFalse(form.is_valid())
        self.assertIn("start_date", form.errors)

    def test_extremely_long_date_input(self):

        form = self.make_form({
            "start_date": "9" * 20000,
            "end_date": "2026-11-30",
        })

        self.assertFalse(form.is_valid())
        self.assertIn("start_date", form.errors)

    # ======================================================
    # CATEGORY VALIDATION
    # ======================================================

    def test_all_categories_option(self):

        form = self.make_form({
            "category": "",
        })

        self.assertTrue(form.is_valid(), form.errors)

        self.assertEqual(
            form.cleaned_data["category"],
            "",
        )

    def test_valid_parent_category(self):

        form = self.make_form({
            "category": self.parent_category.slug,
        })

        self.assertTrue(form.is_valid(), form.errors)

        self.assertEqual(
            form.cleaned_data["category"],
            self.parent_category.slug,
        )

    def test_valid_subcategory(self):

        form = self.make_form({
            "category": self.child_category.slug,
        })

        self.assertTrue(form.is_valid(), form.errors)

        self.assertEqual(
            form.cleaned_data["category"],
            self.child_category.slug,
        )

    def test_inactive_category_for_historical_reporting(self):

        form = self.make_form({
            "category": self.inactive_category.slug,
        })

        self.assertTrue(form.is_valid(), form.errors)

        self.assertEqual(
            form.cleaned_data["category"],
            self.inactive_category.slug,
        )

    def test_category_choice_labels(self):

        form = self.make_form()

        choices = dict(
            form.fields["category"].choices
        )

        self.assertEqual(
            choices,
            {
                "": "All categories",
                "career-workshops": "Career Workshops",
                "application-preparation": (
                    "Career Workshops / "
                    "Application Preparation"
                ),
                "archived-services": (
                    "Archived Services (Inactive)"
                ),
            },
        )

    def test_unknown_category_is_rejected(self):

        form = self.make_form({
            "category": "nonexistent-category",
        })

        self.assertFalse(form.is_valid())
        self.assertIn("category", form.errors)

    def test_malicious_category_input_is_rejected(self):

        form = self.make_form({
            "category": "' OR 1=1 --",
        })

        self.assertFalse(form.is_valid())
        self.assertIn("category", form.errors)

    def test_extremely_long_category_input(self):

        form = self.make_form({
            "category": "x" * 20000,
        })

        self.assertFalse(form.is_valid())
        self.assertIn("category", form.errors)

    # ======================================================
    # DUPLICATE REQUEST PARAMETERS
    # ======================================================

    def test_duplicate_start_date_parameters(self):

        data = QueryDict(mutable=True)

        data.setlist(
            "start_date",
            ["2026-11-01", "2026-11-02"],
        )

        data["end_date"] = "2026-11-30"

        form = self.make_form(data)

        self.assertFalse(form.is_valid())
        self.assertIn("start_date", form.errors)

    def test_duplicate_end_date_parameters(self):

        data = QueryDict(mutable=True)

        data["start_date"] = "2026-11-01"

        data.setlist(
            "end_date",
            ["2026-11-29", "2026-11-30"],
        )

        form = self.make_form(data)

        self.assertFalse(form.is_valid())
        self.assertIn("end_date", form.errors)

    def test_duplicate_category_parameters(self):

        data = QueryDict(mutable=True)

        data.setlist(
            "category",
            [
                self.parent_category.slug,
                self.child_category.slug,
            ],
        )

        form = self.make_form(data)

        self.assertFalse(form.is_valid())
        self.assertIn("category", form.errors)

    def test_identical_duplicate_parameters_are_rejected(self):

        data = QueryDict(mutable=True)

        data.setlist(
            "category",
            [
                self.parent_category.slug,
                self.parent_category.slug,
            ],
        )

        form = self.make_form(data)

        self.assertFalse(form.is_valid())
        self.assertIn("category", form.errors)