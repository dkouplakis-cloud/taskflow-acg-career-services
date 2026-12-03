"""
Regression tests for local academic card payments.
"""

from datetime import date

from django.test import SimpleTestCase

from .checkout_service import CheckoutError
from .payment_simulation import evaluate_test_card


class PaymentSimulationTests(SimpleTestCase):

    def evaluate(self, **overrides):

        data = {
            "cardholder_name": "TEST CUSTOMER",
            "card_number": "4242424242424242",
            "expiry_date": "12/29",
            "security_code": "123",
            "today": date(2026, 12, 3),
        }

        data.update(overrides)

        return evaluate_test_card(**data)

    def test_approved_demonstration_card(self):
        self.assertEqual(
            self.evaluate(),
            "approved",
        )

    def test_accepts_formatted_demonstration_card(self):
        self.assertEqual(
            self.evaluate(
                card_number="4242 4242 4242 4242",
            ),
            "approved",
        )

    def test_declined_demonstration_card(self):
        self.assertEqual(
            self.evaluate(
                card_number="4000 0000 0000 0002",
            ),
            "declined",
        )

    def test_rejects_unrecognized_card_numbers(self):

        for number in (
            "0000000000000000",
            "9999999999999999",
            "4242424242424241",
        ):

            with self.subTest(number=number):

                with self.assertRaises(CheckoutError):
                    self.evaluate(card_number=number)

    def test_rejects_malformed_card_numbers(self):

        for number in (
            "",
            "4242",
            "4242-4242-4242-4242",
            "4242  4242 4242 4242",
            "1 OR 1=1",
            "9" * 10000,
            "????????????????",
        ):

            with self.subTest(number=number[:30]):

                with self.assertRaises(CheckoutError):
                    self.evaluate(card_number=number)

    def test_rejects_non_string_payment_fields(self):

        for field in (
            "cardholder_name",
            "card_number",
            "expiry_date",
            "security_code",
        ):

            for value in (None, True, 123, [], {}):

                with self.subTest(field=field, value=value):

                    with self.assertRaises(CheckoutError):
                        self.evaluate(**{field: value})

    def test_rejects_non_demonstration_cardholder(self):

        for name in (
            "",
            "OTHER CUSTOMER",
            "A" * 10000,
            "<script>alert(1)</script>",
        ):

            with self.subTest(name=name[:30]):

                with self.assertRaises(CheckoutError):
                    self.evaluate(cardholder_name=name)

    def test_normalizes_demonstration_cardholder(self):
        self.assertEqual(
            self.evaluate(
                cardholder_name=" test customer ",
            ),
            "approved",
        )

    def test_rejects_invalid_expiry_formats(self):

        for expiry in (
            "",
            "00/29",
            "13/29",
            "1/29",
            "12/2029",
            "1299",
            "A" * 10000,
        ):

            with self.subTest(expiry=expiry[:30]):

                with self.assertRaises(CheckoutError):
                    self.evaluate(expiry_date=expiry)

    def test_rejects_expired_card(self):

        for expiry in ("11/26", "12/25", "01/00"):

            with self.subTest(expiry=expiry):

                with self.assertRaisesMessage(
                    CheckoutError,
                    "expired",
                ):
                    self.evaluate(expiry_date=expiry)

    def test_current_expiry_month_remains_valid(self):
        self.assertEqual(
            self.evaluate(expiry_date="12/26"),
            "approved",
        )

    def test_rejects_invalid_security_codes(self):

        for code in (
            "",
            "12",
            "1234",
            "999",
            "abc",
            "1" * 10000,
        ):

            with self.subTest(code=code[:30]):

                with self.assertRaises(CheckoutError):
                    self.evaluate(security_code=code)

    def test_error_does_not_disclose_submitted_number(self):

        submitted_number = "9999999999999999"

        with self.assertRaises(CheckoutError) as error:

            self.evaluate(
                card_number=submitted_number,
            )

        self.assertNotIn(
            submitted_number,
            str(error.exception),
        )
