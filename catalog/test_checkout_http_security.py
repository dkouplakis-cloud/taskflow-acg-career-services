"""
HTTP-level checkout payment security regression tests.

All hostile inputs are evaluated exclusively against
Django's isolated test database.
"""

from decimal import Decimal
import re

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .cart import CART_SESSION_KEY
from .models import (
    CartState,
    Category,
    CatalogItem,
    Order,
    OrderItem,
)


class CheckoutHTTPSecurityTests(TestCase):

    def setUp(self):

        self.user = get_user_model().objects.create_user(
            username="checkout_security_student",
        )

        self.category = Category.objects.create(
            name="Checkout Security",
            slug="checkout-security",
        )

        self.item = CatalogItem.objects.create(
            name="Checkout Security Service",
            slug="checkout-security-service",
            category=self.category,
            price=Decimal("15.00"),
            delivery_format="in_person",
            is_active=True,
            is_available=True,
        )

        self.client = Client(
            enforce_csrf_checks=True,
        )

        self.client.force_login(self.user)

        self.cart = {
            str(self.item.pk): 1,
        }

        session = self.client.session
        session[CART_SESSION_KEY] = self.cart.copy()
        session.save()

        self.checkout_url = reverse("catalog:checkout")
        self.submit_url = reverse("catalog:place_order")

        response = self.client.get(self.checkout_url)

        self.assertEqual(response.status_code, 200)

        self.reference = response.context[
            "form"
        ].initial["checkout_reference"]

        token = re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"',
            response.content.decode("utf-8"),
        )

        self.assertIsNotNone(token)

        self.csrf_token = token.group(1)

        self.initial_cart_state = self.cart_state_snapshot()

        self.initial_user_count = (
            get_user_model().objects.count()
        )

    def get_cart_state(self):

        return CartState.objects.get(
            session_id=self.client.session.session_key,
            user=self.user,
        )

    def cart_state_snapshot(self):

        return CartState.objects.filter(
            pk=self.get_cart_state().pk,
        ).values().get()

    def payment_data(self, **overrides):

        data = {
            "csrfmiddlewaretoken": self.csrf_token,
            "checkout_reference": self.reference,
            "payment_method": "card",
            "cardholder_name": "TEST CUSTOMER",
            "card_number": "4242 4242 4242 4242",
            "expiry_date": "12/99",
            "security_code": "123",
            f"delivery_{self.item.pk}": "in_person",
        }

        data.update(overrides)

        return data

    def assert_checkout_unchanged(self):

        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(OrderItem.objects.count(), 0)

        self.assertEqual(
            self.get_cart_state().cart,
            self.cart,
        )

        self.assertEqual(
            self.cart_state_snapshot(),
            self.initial_cart_state,
        )

        self.assertEqual(
            get_user_model().objects.count(),
            self.initial_user_count,
        )

        self.item.refresh_from_db()

        self.assertEqual(
            self.item.price,
            Decimal("15.00"),
        )

        self.assertTrue(self.item.is_active)
        self.assertTrue(self.item.is_available)

    def test_missing_csrf_token_rejected(self):

        data = self.payment_data()
        data.pop("csrfmiddlewaretoken")

        response = self.client.post(
            self.submit_url,
            data=data,
        )

        self.assertEqual(response.status_code, 403)

        self.assert_checkout_unchanged()

    def test_invalid_csrf_token_rejected(self):

        response = self.client.post(
            self.submit_url,
            data=self.payment_data(
                csrfmiddlewaretoken="invalid-token",
            ),
        )

        self.assertEqual(response.status_code, 403)

        self.assert_checkout_unchanged()

    def test_cross_origin_submission_rejected(self):

        response = self.client.post(
            self.submit_url,
            data=self.payment_data(),
            HTTP_ORIGIN="https://untrusted.example",
        )

        self.assertEqual(response.status_code, 403)

        self.assert_checkout_unchanged()

    def test_sql_injection_payloads_rejected(self):

        payloads = (
            ("cardholder_name", "' OR '1'='1"),
            ("card_number", "1' OR 1=1 --"),
            ("expiry_date", "1'--"),
            ("security_code", "'1'"),
            ("payment_method", "' OR 1=1 --"),
            (
                f"delivery_{self.item.pk}",
                "' OR 1=1 --",
            ),
        )

        for field, payload in payloads:

            with self.subTest(field=field):

                response = self.client.post(
                    self.submit_url,
                    data=self.payment_data(
                        **{field: payload}
                    ),
                )

                self.assertEqual(
                    response.status_code,
                    400,
                )

                self.assert_checkout_unchanged()

    def test_sql_injection_in_reference_rejected(self):

        response = self.client.post(
            self.submit_url,
            data=self.payment_data(
                checkout_reference="' OR 1=1 --",
            ),
        )

        self.assertRedirects(
            response,
            reverse("catalog:cart"),
            fetch_redirect_response=False,
        )

        self.assert_checkout_unchanged()

    def test_oversized_payment_inputs_rejected(self):

        for field in (
            "cardholder_name",
            "card_number",
            "expiry_date",
            "security_code",
        ):

            with self.subTest(field=field):

                response = self.client.post(
                    self.submit_url,
                    data=self.payment_data(
                        **{field: "9" * 10000}
                    ),
                )

                self.assertEqual(
                    response.status_code,
                    400,
                )

                self.assert_checkout_unchanged()

    def test_client_cannot_force_payment_acceptance(self):

        response = self.client.post(
            self.submit_url,
            data=self.payment_data(
                card_number="4000 0000 0000 0002",
                card_scenario="approved",
                payment_status="paid",
            ),
        )

        self.assertEqual(response.status_code, 400)

        self.assert_checkout_unchanged()

    def test_client_cannot_override_order_total(self):

        response = self.client.post(
            self.submit_url,
            data=self.payment_data(
                total_amount="0.00",
            ),
        )

        self.assertEqual(response.status_code, 400)

        self.assert_checkout_unchanged()

    def test_declined_payment_creates_no_order(self):

        response = self.client.post(
            self.submit_url,
            data=self.payment_data(
                card_number="4000 0000 0000 0002",
            ),
        )

        self.assertContains(
            response,
            "The simulated card payment was declined.",
            status_code=400,
        )

        self.assert_checkout_unchanged()

    def test_invalid_credentials_not_redisplayed(self):

        marker = "UNSUPPORTED TEST CUSTOMER"

        response = self.client.post(
            self.submit_url,
            data=self.payment_data(
                cardholder_name=marker,
            ),
        )

        self.assertNotContains(
            response,
            marker,
            status_code=400,
        )

        self.assertNotIn(
            marker,
            str(dict(self.client.session)),
        )

        self.assert_checkout_unchanged()

    def test_valid_csrf_and_card_payment_accepted(self):

        response = self.client.post(
            self.submit_url,
            data=self.payment_data(),
        )

        self.assertEqual(response.status_code, 302)

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        order = Order.objects.get()

        self.assertEqual(order.user, self.user)

        self.assertEqual(
            order.total_amount,
            Decimal("15.00"),
        )

        self.assertEqual(
            order.payment_method,
            Order.PaymentMethod.CARD,
        )

        self.assertEqual(
            order.payment_status,
            Order.PaymentStatus.PAID,
        )

        state = self.get_cart_state()

        self.assertEqual(state.cart, {})
        self.assertEqual(state.checkout_attempt, {})

        self.assertEqual(
            state.revision,
            self.initial_cart_state["revision"] + 1,
        )
