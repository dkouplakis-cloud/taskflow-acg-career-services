"""
Regression tests for administrator order management forms.
"""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import QueryDict
from django.test import SimpleTestCase

from .models import Order
from .order_lifecycle import (
    ACTION_LABELS,
    CONFIRM_ORDER,
)
from .order_management_forms import (
    OrderManagementActionForm,
    OrderManagementFilterForm,
)


class OrderManagementFormTests(SimpleTestCase):

    VERSION = "2026-12-03T09:00:00.123456+00:00"

    def action_data(self, **overrides):

        data = {
            "action": CONFIRM_ORDER,
            "expected_version": self.VERSION,
        }

        data.update(overrides)

        return data

    def test_default_filters_are_valid(self):

        form = OrderManagementFilterForm({})

        self.assertTrue(
            form.is_valid(),
            form.errors,
        )

        self.assertEqual(form.cleaned_data["q"], "")
        self.assertEqual(form.cleaned_data["status"], "")
        self.assertIsNone(form.cleaned_data["page"])

    def test_search_and_combined_status_filters(self):

        form = OrderManagementFilterForm({
            "q": "  Test Customer  ",
            "status": Order.OrderStatus.CONFIRMED,
            "payment_status": Order.PaymentStatus.PAID,
            "delivery_status": Order.DeliveryStatus.SCHEDULED,
            "page": "2",
        })

        self.assertTrue(
            form.is_valid(),
            form.errors,
        )

        self.assertEqual(
            form.cleaned_data["q"],
            "Test Customer",
        )

        self.assertEqual(form.cleaned_data["page"], 2)

        self.assertEqual(
            form.cleaned_data["status"],
            Order.OrderStatus.CONFIRMED,
        )

        self.assertEqual(
            form.cleaned_data["payment_status"],
            Order.PaymentStatus.PAID,
        )

        self.assertEqual(
            form.cleaned_data["delivery_status"],
            Order.DeliveryStatus.SCHEDULED,
        )

    def test_oversized_search_is_rejected(self):

        form = OrderManagementFilterForm({
            "q": "x" * 10000,
        })

        self.assertFalse(form.is_valid())
        self.assertIn("q", form.errors)

    def test_invalid_status_filters_are_rejected(self):

        for field in (
            "status",
            "payment_status",
            "delivery_status",
        ):

            with self.subTest(field=field):

                form = OrderManagementFilterForm({
                    field: "invalid_status",
                })

                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)

    def test_invalid_page_numbers_are_rejected(self):

        for value in (
            "0",
            "-1",
            "1000001",
            "invalid",
            "1.5",
        ):

            with self.subTest(value=value):

                form = OrderManagementFilterForm({
                    "page": value,
                })

                self.assertFalse(form.is_valid())
                self.assertIn("page", form.errors)

    def test_duplicate_and_unknown_filters_rejected(self):

        for query in (
            "status=placed&status=cancelled",
            "q=first&q=second",
            "page=1&page=2",
            "user_id=123",
            "sort=unexpected",
        ):

            with self.subTest(query=query):

                form = OrderManagementFilterForm(
                    QueryDict(query)
                )

                self.assertFalse(form.is_valid())
                self.assertTrue(
                    form.non_field_errors()
                )

    def test_supported_actions_are_valid(self):

        for action in ACTION_LABELS:

            with self.subTest(action=action):

                form = OrderManagementActionForm(
                    self.action_data(
                        action=action,
                        csrfmiddlewaretoken="test-token",
                    )
                )

                self.assertTrue(
                    form.is_valid(),
                    form.errors,
                )

                self.assertEqual(
                    form.cleaned_data["action"],
                    action,
                )

                self.assertEqual(
                    form.cleaned_data["expected_version"],
                    self.VERSION,
                )

    def test_unsupported_actions_are_rejected(self):

        for action in (
            "",
            "force_paid",
            "change_price",
            "change_customer",
            "delete_order",
            "x" * 10000,
        ):

            with self.subTest(action=action):

                form = OrderManagementActionForm(
                    self.action_data(action=action)
                )

                self.assertFalse(form.is_valid())
                self.assertIn("action", form.errors)

    def test_malformed_versions_are_rejected(self):

        for version in (
            "",
            "invalid",
            "2026-12-03",
            "2026-99-99T09:00:00+00:00",
            "2026-12-03 09:00:00+00:00",
            " 2026-12-03T09:00:00+00:00",
            "x" * 10000,
        ):

            with self.subTest(version=version):

                form = OrderManagementActionForm(
                    self.action_data(
                        expected_version=version
                    )
                )

                self.assertFalse(form.is_valid())

                self.assertIn(
                    "expected_version",
                    form.errors,
                )

    def test_duplicate_action_parameters_rejected(self):

        for field in (
            "action",
            "expected_version",
            "csrfmiddlewaretoken",
        ):

            with self.subTest(field=field):

                data = QueryDict("", mutable=True)

                data.update(self.action_data())

                data.setlist(
                    field,
                    ["first", "second"],
                )

                form = OrderManagementActionForm(data)

                self.assertFalse(form.is_valid())
                self.assertTrue(
                    form.non_field_errors()
                )

    def test_unexpected_mutation_fields_rejected(self):

        for field in (
            "order_id",
            "user_id",
            "total_amount",
            "payment_method",
            "payment_status",
            "delivery_status",
            "checkout_reference",
            "is_superuser",
        ):

            with self.subTest(field=field):

                form = OrderManagementActionForm(
                    self.action_data(
                        **{field: "tampered"}
                    )
                )

                self.assertFalse(form.is_valid())
                self.assertTrue(
                    form.non_field_errors()
                )

    def test_unexpected_file_upload_rejected(self):

        form = OrderManagementActionForm(
            data=self.action_data(),
            files={
                "attachment": SimpleUploadedFile(
                    "test.txt",
                    b"Unexpected attachment",
                ),
            },
        )

        self.assertFalse(form.is_valid())

        self.assertTrue(
            form.non_field_errors()
        )
