"""
Regression tests for checkout attempt references and quote integrity.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.test import SimpleTestCase

from .checkout_attempt import (
    CHECKOUT_ATTEMPT_SESSION_KEY,
    CHECKOUT_ATTEMPT_TTL_SECONDS,
    get_quote_fingerprint,
    invalidate_checkout_attempt,
    issue_checkout_attempt,
    validate_attempt_quote,
    validate_checkout_attempt,
)
from .checkout_service import CheckoutError


class CheckoutAttemptTests(SimpleTestCase):

    def make_request(self, user_id=1):
        return SimpleNamespace(
            user=SimpleNamespace(
                pk=user_id,
                is_authenticated=True,
                is_active=True,
            ),
            session={},
        )

    def make_quote(
        self,
        *,
        price="15.00",
        quantity=2,
        delivery="online",
        name="CV Review",
    ):
        price = Decimal(price)

        item = SimpleNamespace(
            pk=42,
            name=name,
            price=price,
        )

        return {
            "lines": [{
                "item": item,
                "quantity": quantity,
                "subtotal": price * quantity,
                "delivery_method": delivery,
            }],
            "total_amount": price * quantity,
            "total_quantity": quantity,
            "delivery_method": delivery,
        }

    def test_reference_is_server_generated_uuid_v4(self):
        request = self.make_request()

        attempt = issue_checkout_attempt(
            request,
            self.make_quote(),
        )

        self.assertEqual(attempt.reference.version, 4)

        self.assertEqual(
            request.session[
                CHECKOUT_ATTEMPT_SESSION_KEY
            ]["reference"],
            str(attempt.reference),
        )

        self.assertEqual(attempt.user_id, "1")

        self.assertEqual(
            len(attempt.quote_fingerprint),
            64,
        )

    def test_identical_quotes_have_identical_fingerprints(self):
        self.assertEqual(
            get_quote_fingerprint(self.make_quote()),
            get_quote_fingerprint(self.make_quote()),
        )

    def test_price_change_alters_fingerprint(self):
        self.assertNotEqual(
            get_quote_fingerprint(self.make_quote()),
            get_quote_fingerprint(
                self.make_quote(price="20.00")
            ),
        )

    def test_equal_totals_do_not_hide_changed_line_details(self):
        first = self.make_quote(
            price="15.00",
            quantity=2,
        )

        second = self.make_quote(
            price="10.00",
            quantity=3,
        )

        self.assertEqual(
            first["total_amount"],
            second["total_amount"],
        )

        self.assertNotEqual(
            get_quote_fingerprint(first),
            get_quote_fingerprint(second),
        )

    def test_delivery_change_alters_fingerprint(self):
        self.assertNotEqual(
            get_quote_fingerprint(self.make_quote()),
            get_quote_fingerprint(
                self.make_quote(delivery="in_person")
            ),
        )

    def test_service_name_change_alters_fingerprint(self):
        self.assertNotEqual(
            get_quote_fingerprint(self.make_quote()),
            get_quote_fingerprint(
                self.make_quote(name="Updated Service")
            ),
        )

    def test_unchanged_quote_reuses_valid_reference(self):
        request = self.make_request()

        first = issue_checkout_attempt(
            request,
            self.make_quote(),
        )

        second = issue_checkout_attempt(
            request,
            self.make_quote(),
        )

        self.assertEqual(first, second)

    def test_changed_quote_generates_new_reference(self):
        request = self.make_request()

        first = issue_checkout_attempt(
            request,
            self.make_quote(),
        )

        second = issue_checkout_attempt(
            request,
            self.make_quote(quantity=3),
        )

        self.assertNotEqual(
            first.reference,
            second.reference,
        )

        with self.assertRaises(CheckoutError):
            validate_checkout_attempt(
                request,
                str(first.reference),
            )

    def test_accepts_current_reference(self):
        request = self.make_request()

        attempt = issue_checkout_attempt(
            request,
            self.make_quote(),
        )

        self.assertEqual(
            validate_checkout_attempt(
                request,
                str(attempt.reference),
            ),
            attempt,
        )

    def test_rejects_malformed_or_unknown_references(self):
        request = self.make_request()

        issue_checkout_attempt(
            request,
            self.make_quote(),
        )

        references = (
            None,
            "",
            True,
            123,
            "invalid",
            "9" * 10000,
            str(uuid4()),
        )

        for reference in references:
            with self.subTest(
                reference=repr(reference)[:80]
            ):
                with self.assertRaises(CheckoutError):
                    validate_checkout_attempt(
                        request,
                        reference,
                    )

    def test_rejects_expired_reference(self):
        request = self.make_request()

        with patch(
            "catalog.checkout_attempt.time",
            return_value=1000,
        ):
            attempt = issue_checkout_attempt(
                request,
                self.make_quote(),
            )

        with patch(
            "catalog.checkout_attempt.time",
            return_value=(
                1000 + CHECKOUT_ATTEMPT_TTL_SECONDS
            ),
        ):
            with self.assertRaises(CheckoutError):
                validate_checkout_attempt(
                    request,
                    str(attempt.reference),
                )

    def test_expired_attempt_is_replaced(self):
        request = self.make_request()

        with patch(
            "catalog.checkout_attempt.time",
            return_value=1000,
        ):
            first = issue_checkout_attempt(
                request,
                self.make_quote(),
            )

        with patch(
            "catalog.checkout_attempt.time",
            return_value=(
                1000 + CHECKOUT_ATTEMPT_TTL_SECONDS
            ),
        ):
            second = issue_checkout_attempt(
                request,
                self.make_quote(),
            )

        self.assertNotEqual(
            first.reference,
            second.reference,
        )

    def test_rejects_reference_from_another_session(self):
        first_request = self.make_request()
        second_request = self.make_request()

        attempt = issue_checkout_attempt(
            first_request,
            self.make_quote(),
        )

        with self.assertRaises(CheckoutError):
            validate_checkout_attempt(
                second_request,
                str(attempt.reference),
            )

    def test_rejects_reference_after_user_change(self):
        request = self.make_request(user_id=1)

        attempt = issue_checkout_attempt(
            request,
            self.make_quote(),
        )

        request.user.pk = 2

        with self.assertRaises(CheckoutError):
            validate_checkout_attempt(
                request,
                str(attempt.reference),
            )

    def test_rejects_changed_authoritative_quote(self):
        request = self.make_request()

        attempt = issue_checkout_attempt(
            request,
            self.make_quote(),
        )

        validate_attempt_quote(
            attempt,
            self.make_quote(),
        )

        with self.assertRaises(CheckoutError):
            validate_attempt_quote(
                attempt,
                self.make_quote(price="25.00"),
            )

    def test_invalidated_reference_is_rejected(self):
        request = self.make_request()

        attempt = issue_checkout_attempt(
            request,
            self.make_quote(),
        )

        invalidate_checkout_attempt(request)

        self.assertNotIn(
            CHECKOUT_ATTEMPT_SESSION_KEY,
            request.session,
        )

        with self.assertRaises(CheckoutError):
            validate_checkout_attempt(
                request,
                str(attempt.reference),
            )
