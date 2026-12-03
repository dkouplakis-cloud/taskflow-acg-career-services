"""
Regression tests for checkout form validation and tampering.
"""

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from django.http import QueryDict
from django.test import SimpleTestCase

from .checkout_forms import CheckoutForm


class CheckoutFormTests(SimpleTestCase):

    def setUp(self):
        self.reference = str(uuid4())

    def make_quote(
        self,
        *,
        price="15.00",
        delivery="online",
    ):
        price = Decimal(price)

        return {
            "lines": [{
                "item": SimpleNamespace(
                    pk=42,
                    name="CV Review",
                    price=price,
                ),
                "quantity": 2,
                "subtotal": price * 2,
                "delivery_method": delivery,
            }],
            "total_amount": price * 2,
            "total_quantity": 2,
            "delivery_method": delivery,
        }

    def make_data(self, **overrides):
        data = {
            "checkout_reference": self.reference,
            "payment_method": "cash",
            "cardholder_name": "",
            "card_number": "",
            "expiry_date": "",
            "security_code": "",
            "delivery_42": "online",
        }

        data.update(overrides)

        return data

    def demo_card(self):
        return {
            "cardholder_name": "TEST CUSTOMER",
            "card_number": "4242424242424242",
            "expiry_date": "12/99",
            "security_code": "123",
        }

    def test_valid_cash_checkout(self):
        form = CheckoutForm(
            self.make_data(),
            quote=self.make_quote(),
        )

        self.assertTrue(form.is_valid(), form.errors)

        self.assertEqual(
            form.cleaned_data["payment_method"],
            "cash",
        )

        self.assertEqual(
            form.cleaned_data["delivery_methods"],
            {"42": "online"},
        )

    def test_valid_approved_card_checkout(self):
        form = CheckoutForm(
            self.make_data(
                payment_method="card",
                **self.demo_card(),
            ),
            quote=self.make_quote(),
        )

        self.assertTrue(form.is_valid(), form.errors)

        self.assertEqual(
            form.cleaned_data["card_scenario"],
            "approved",
        )

        for field in self.demo_card():
            self.assertNotIn(field, form.cleaned_data)

    def test_declined_card_produces_validation_error(self):

        credentials = self.demo_card()
        credentials["card_number"] = "4000000000000002"

        form = CheckoutForm(
            self.make_data(
                payment_method="card",
                **credentials,
            ),
            quote=self.make_quote(),
        )

        self.assertFalse(form.is_valid())

        self.assertIn(
            "declined",
            str(form.non_field_errors()),
        )

    def test_rejects_card_details_with_cash(self):
        form = CheckoutForm(
            self.make_data(**self.demo_card()),
            quote=self.make_quote(),
        )

        self.assertFalse(form.is_valid())
        self.assertIn("payment_method", form.errors)

    def test_free_order_only_accepts_not_required(self):
        quote = self.make_quote(price="0.00")

        for method in ("cash", "card", "not_required"):

            with self.subTest(method=method):

                form = CheckoutForm(
                    self.make_data(payment_method=method),
                    quote=quote,
                )

                self.assertEqual(
                    form.is_valid(),
                    method == "not_required",
                )

    def test_hybrid_delivery_accepts_compatible_choices(self):
        quote = self.make_quote(delivery="hybrid")

        for method in ("online", "in_person", "hybrid"):

            with self.subTest(method=method):

                form = CheckoutForm(
                    self.make_data(delivery_42=method),
                    quote=quote,
                )

                self.assertTrue(
                    form.is_valid(),
                    form.errors,
                )

    def test_rejects_incompatible_delivery(self):
        for method in (
            "in_person",
            "mixed",
            "completed",
            "not_recorded",
        ):

            with self.subTest(method=method):

                form = CheckoutForm(
                    self.make_data(delivery_42=method),
                    quote=self.make_quote(),
                )

                self.assertFalse(form.is_valid())
                self.assertIn("delivery_42", form.errors)

    def test_rejects_missing_delivery_selection(self):
        data = self.make_data()
        del data["delivery_42"]

        form = CheckoutForm(
            data,
            quote=self.make_quote(),
        )

        self.assertFalse(form.is_valid())
        self.assertIn("delivery_42", form.errors)

    def test_rejects_unexpected_and_privileged_fields(self):
        for field in (
            "total_amount",
            "unit_price",
            "user_id",
            "payment_status",
            "delivery_status",
            "status",
            "delivery_999999",
            "card_scenario",
            "cvv",
        ):

            with self.subTest(field=field):

                data = self.make_data()
                data[field] = "test"

                form = CheckoutForm(
                    data,
                    quote=self.make_quote(),
                )

                self.assertFalse(form.is_valid())

                self.assertIn(
                    "Unexpected checkout information",
                    str(form.non_field_errors()),
                )

    def test_rejects_duplicate_http_parameters(self):
        for field in (
            "checkout_reference",
            "payment_method",
            "card_number",
            "delivery_42",
        ):

            with self.subTest(field=field):

                data = QueryDict(mutable=True)
                data.update(self.make_data())

                data.setlist(
                    field,
                    [data[field], data[field]],
                )

                form = CheckoutForm(
                    data,
                    quote=self.make_quote(),
                )

                self.assertFalse(form.is_valid())

                self.assertIn(
                    "Duplicate checkout information",
                    str(form.non_field_errors()),
                )

    def test_rejects_malformed_checkout_references(self):
        references = (
            "",
            "invalid",
            "1 OR 1=1",
            "9" * 10000,
            self.reference.upper(),
            self.reference + "\n",
        )

        for reference in references:

            with self.subTest(reference=reference[:50]):

                form = CheckoutForm(
                    self.make_data(
                        checkout_reference=reference
                    ),
                    quote=self.make_quote(),
                )

                self.assertFalse(form.is_valid())

                self.assertIn(
                    "checkout_reference",
                    form.errors,
                )

    def test_unbound_form_has_authoritative_choices(self):
        form = CheckoutForm(
            quote=self.make_quote(),
            checkout_reference=self.reference,
        )

        self.assertFalse(form.is_bound)

        self.assertEqual(
            form.initial["checkout_reference"],
            self.reference,
        )

        self.assertEqual(
            form.initial["delivery_42"],
            "online",
        )

        self.assertEqual(
            [field.name for field in form.delivery_fields],
            ["delivery_42"],
        )

        self.assertEqual(
            [
                value
                for value, label
                in form.fields["payment_method"].choices
            ],
            ["cash", "card"],
        )


    def test_card_payment_requires_all_credentials(self):

        for field in self.demo_card():

            with self.subTest(field=field):

                credentials = self.demo_card()
                credentials[field] = ""

                form = CheckoutForm(
                    self.make_data(
                        payment_method="card",
                        **credentials,
                    ),
                    quote=self.make_quote(),
                )

                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)

    def test_rejects_invalid_demonstration_credentials(self):

        invalid_values = (
            ("cardholder_name", "OTHER CUSTOMER"),
            ("card_number", "9999999999999999"),
            ("expiry_date", "01/00"),
            ("security_code", "999"),
        )

        for field, value in invalid_values:

            with self.subTest(field=field):

                credentials = self.demo_card()
                credentials[field] = value

                form = CheckoutForm(
                    self.make_data(
                        payment_method="card",
                        **credentials,
                    ),
                    quote=self.make_quote(),
                )

                self.assertFalse(form.is_valid())

                for name in self.demo_card():
                    self.assertNotIn(
                        name,
                        form.cleaned_data,
                    )

    def test_card_credentials_are_not_redisplayed(self):

        credentials = {
            "cardholder_name": "UNSUPPORTED NAME",
            "card_number": "9999 9999 9999 9999",
            "expiry_date": "11/28",
            "security_code": "987",
        }

        form = CheckoutForm(
            self.make_data(
                payment_method="card",
                **credentials,
            ),
            quote=self.make_quote(),
        )

        self.assertFalse(form.is_valid())

        for field, value in credentials.items():

            self.assertNotIn(
                value,
                str(form[field]),
            )

            self.assertNotIn(
                value,
                form.errors.as_text(),
            )

    def test_free_order_rejects_card_credentials(self):

        form = CheckoutForm(
            self.make_data(
                payment_method="not_required",
                **self.demo_card(),
            ),
            quote=self.make_quote(price="0.00"),
        )

        self.assertFalse(form.is_valid())

        self.assertIn(
            "payment_method",
            form.errors,
        )
