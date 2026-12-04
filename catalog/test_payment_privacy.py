"""
Privacy regression tests for simulated checkout.

All payment values are synthetic demonstration data.
No real payment credentials are used.
"""

import re

from decimal import Decimal
from html.parser import HTMLParser

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.views.debug import SafeExceptionReporterFilter

from .checkout_forms import CARD_FIELD_NAMES
from .models import (
    CartState,
    CatalogItem,
    Category,
    Order,
    OrderItem,
)


class PaymentInputParser(HTMLParser):

    def __init__(self):
        super().__init__()
        self.values = {}

    def handle_starttag(self, tag, attrs):

        if tag != "input":
            return

        attributes = dict(attrs)
        name = attributes.get("name")

        if name in CARD_FIELD_NAMES:
            self.values[name] = (
                attributes.get("value", "")
            )


class PaymentPrivacyTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.customer = get_user_model().objects.create_user(
            username="payment_privacy_customer",
        )

        cls.category = Category.objects.create(
            name="Payment Privacy Services",
            slug="payment-privacy-services",
            is_active=True,
        )

        cls.item = CatalogItem.objects.create(
            name="Payment Privacy Test Service",
            slug="payment-privacy-test-service",
            category=cls.category,
            price=Decimal("15.00"),
            delivery_format="in_person",
            is_active=True,
            is_available=True,
        )

    def setUp(self):

        self.client = Client(
            enforce_csrf_checks=True,
        )

        self.client.force_login(self.customer)

        self.session_key = (
            self.client.session.session_key
        )

        CartState.objects.create(
            session_id=self.session_key,
            user=self.customer,
            cart={str(self.item.pk): 1},
            checkout_attempt={},
            revision=0,
        )

        self.checkout_url = reverse("catalog:checkout")
        self.submit_url = reverse("catalog:place_order")

        self.checkout_response = self.client.get(
            self.checkout_url
        )

        self.assertEqual(
            self.checkout_response.status_code,
            200,
        )

        token = re.search(
            r'name="csrfmiddlewaretoken"\s+value="([^"]+)"',
            self.checkout_response.content.decode("utf-8"),
        )

        self.assertIsNotNone(token)

        self.payload = {
            "csrfmiddlewaretoken": token.group(1),
            "checkout_reference": str(
                self.checkout_response.context[
                    "form"
                ].initial["checkout_reference"]
            ),
            "payment_method": "card",
            "cardholder_name": "TEST CUSTOMER",
            "card_number": "4242 4242 4242 4242",
            "expiry_date": "11/98",
            "security_code": "123",
            f"delivery_{self.item.pk}": "in_person",
        }

    def state_snapshot(self):

        return CartState.objects.filter(
            session_id=self.session_key,
            user=self.customer,
        ).values().get()

    def assert_private_response(self, response):

        directives = {
            value.strip().lower()
            for value in response.headers.get(
                "Cache-Control", ""
            ).split(",")
        }

        for required in (
            "private",
            "no-store",
            "no-cache",
            "max-age=0",
        ):
            self.assertIn(required, directives)

    def assert_blank_payment_inputs(self, response):

        parser = PaymentInputParser()

        parser.feed(
            response.content.decode("utf-8")
        )

        self.assertEqual(
            set(parser.values),
            set(CARD_FIELD_NAMES),
        )

        self.assertTrue(
            all(
                value == ""
                for value in parser.values.values()
            ),
            "Payment fields must never echo submitted values.",
        )

    def assert_no_persisted_credentials(self, payload):

        # Inspect the known payment persistence destinations.
        records = []

        for model in (
            Order,
            OrderItem,
            CartState,
            LogEntry,
        ):
            records.extend(model.objects.values())

        # Inspect decoded session payloads, not just their
        # opaque signed representations.
        for session in Session.objects.all():
            records.append(session.get_decoded())

        markers = {
            payload["cardholder_name"],
            payload["card_number"],
            payload["card_number"].replace(" ", ""),
            payload["expiry_date"],
        }

        sensitive_names = set(CARD_FIELD_NAMES)

        def inspect_value(value):

            if isinstance(value, dict):

                self.assertFalse(
                    sensitive_names.intersection(value),
                    "Sensitive field found in persisted data.",
                )

                for child in value.values():
                    inspect_value(child)

            elif isinstance(value, (list, tuple)):

                for child in value:
                    inspect_value(child)

            elif isinstance(value, str):

                for marker in markers:

                    if marker:
                        self.assertFalse(
                            marker in value,
                            "Payment marker found in persisted data.",
                        )

                # The short security code cannot reliably
                # be identified through substring matching.
                self.assertNotEqual(
                    value,
                    payload["security_code"],
                )

        inspect_value(records)

    def test_successful_payment_does_not_persist_credentials(self):

        response = self.client.post(
            self.submit_url,
            data=self.payload,
        )

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        order = Order.objects.get()

        self.assertRedirects(
            response,
            reverse(
                "catalog:order_confirmation",
                kwargs={"order_id": order.pk},
            ),
            fetch_redirect_response=False,
        )

        self.assertEqual(
            order.payment_status,
            Order.PaymentStatus.PAID,
        )

        self.assertEqual(
            order.total_amount,
            Decimal("15.00"),
        )

        state = self.state_snapshot()

        self.assertEqual(state["cart"], {})
        self.assertEqual(state["checkout_attempt"], {})

        self.assert_no_persisted_credentials(
            self.payload
        )

    def test_rejected_payment_never_echoes_or_persists_credentials(self):

        payload = self.payload.copy()

        payload.update({
            "cardholder_name": "TF-PRIVATE-NAME-TEST",
            "card_number": "9999 8888 7777 6666",
            "expiry_date": "99/98",
            "security_code": "987",
        })

        original_state = self.state_snapshot()

        response = self.client.post(
            self.submit_url,
            data=payload,
        )

        self.assertEqual(response.status_code, 400)

        self.assert_blank_payment_inputs(response)
        self.assert_private_response(response)

        for name in (
            "cardholder_name",
            "card_number",
            "expiry_date",
        ):
            self.assertNotContains(
                response,
                payload[name],
                status_code=400,
            )

        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(OrderItem.objects.count(), 0)

        self.assertEqual(
            self.state_snapshot(),
            original_state,
        )

        self.assert_no_persisted_credentials(payload)

    def test_declined_payment_preserves_cart_without_credentials(self):

        payload = self.payload.copy()

        payload["card_number"] = (
            "4000 0000 0000 0002"
        )

        original_state = self.state_snapshot()

        response = self.client.post(
            self.submit_url,
            data=payload,
        )

        self.assertEqual(response.status_code, 400)

        self.assert_blank_payment_inputs(response)
        self.assert_private_response(response)

        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(OrderItem.objects.count(), 0)

        self.assertEqual(
            self.state_snapshot(),
            original_state,
        )

        self.assert_no_persisted_credentials(payload)

    def test_checkout_and_order_responses_prevent_caching(self):

        self.assert_private_response(
            self.checkout_response
        )

        response = self.client.post(
            self.submit_url,
            data=self.payload,
        )

        self.assertEqual(response.status_code, 302)
        self.assert_private_response(response)

        order = Order.objects.get()

        for url in (
            reverse(
                "catalog:order_confirmation",
                kwargs={"order_id": order.pk},
            ),
            reverse("catalog:order_history"),
        ):

            response = self.client.get(url)

            self.assertEqual(response.status_code, 200)
            self.assert_private_response(response)

    @override_settings(DEBUG=False)
    def test_production_exception_filter_redacts_payment_post(self):

        payload = self.payload.copy()

        payload["cardholder_name"] = (
            "TF-REDACTION-TEST"
        )

        response = self.client.post(
            self.submit_url,
            data=payload,
        )

        self.assertEqual(response.status_code, 400)

        request = response.wsgi_request

        reporter_filter = SafeExceptionReporterFilter()

        self.assertTrue(
            reporter_filter.is_active(request)
        )

        filtered = reporter_filter.get_post_parameters(
            request
        )

        for name in CARD_FIELD_NAMES:

            self.assertEqual(
                filtered[name],
                reporter_filter.cleansed_substitute,
            )

        self.assertEqual(
            filtered["checkout_reference"],
            reporter_filter.cleansed_substitute,
        )

        self.assertEqual(Order.objects.count(), 0)
        self.assert_no_persisted_credentials(payload)
